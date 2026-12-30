import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from alken.chain.signing import ReplayKey
from alken.markets import Archive, normalized
from alken.protocol import canonical
from alken.rounds import for_market, intervals
from alken_api import CustomerService, access
from alken_api.archive import prepare_pending, settle_pending

from deploy.testnet import customer_performance
from deploy.testnet.customer_performance import report, summarize
from deploy.testnet.verify_delivery import main, miner_issue, registry_reader, verify
from server.tests.ranking_helpers import qualified


class VerifyDelivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "registry #1.sqlite"
        self.archive = Archive(self.db.with_name("markets.sqlite"))
        self.r = for_market("2026-12-20", "ieso", "day-ahead")
        self.now = self.r.commit_at - timedelta(seconds=30)
        self.service = CustomerService(self.db, clock=lambda: self.now)
        self.asset = self.service.register_asset(
            "private-owner",
            {
                "name": "Confidential battery",
                "market": "ieso",
                "location": "Ontario Zonal Price",
                "template": "storage",
                "asset": {
                    "power_mw": 2,
                    "energy_mwh": 2,
                    "round_trip_efficiency": "0.87",
                    "wear_cost_per_mwh": 4,
                },
            },
        )["id"]
        self.inputs = {"state_basis": "expected", "start_energy_mwh": 1}
        self.args = ("private-owner", self.asset, str(self.r.day), self.r.mechanism)
        self.job = self.service.put_inputs(*self.args, self.inputs)["job"]

    def prices(self, day, offset=0):
        ticks = intervals(day, "ieso", self.r.mechanism)
        points = [(t, i * 3 + offset) for i, t in enumerate(ticks)]
        rows = normalized("ieso", self.r.mechanism, day, "Ontario Zonal Price", "price", points)
        key = self.archive.put(canonical(rows))
        with closing(sqlite3.connect(self.archive.path)) as db, db:
            db.execute(
                "INSERT INTO observations(series,observed,digest,sources) VALUES(?,?,?,?)",
                (
                    f"ieso/day-ahead/Ontario Zonal Price/price/{day}",
                    (self.now - timedelta(seconds=1)).isoformat(),
                    key,
                    "[]",
                ),
            )

    def deliver(self):
        self.prices(self.r.day - timedelta(days=1))
        prepare_pending(self.service, self.archive)
        self.now = self.r.reveal_at
        self.service.advance()

    def settle(self):
        self.now = self.r.checkpoint("storage")
        self.prices(self.r.day)
        settle_pending(self.service, self.archive)

    def cli(self, status, code):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["--db", str(self.db), "--job", self.job]), code)
        for private in (
            self.job,
            self.asset,
            "private-owner",
            "Confidential battery",
            "net_mw",
            "profit",
        ):
            self.assertNotIn(private, out.getvalue())
        report = json.loads(out.getvalue())
        self.assertEqual(report["status"], status)
        return report

    def test_baseline_delivery_replays_pinned_revision_without_writes(self):
        self.cli("pending", 1)
        self.deliver()
        delivery = self.cli("delivered", 1)
        self.assertEqual(delivery["source"], "baseline")
        self.assertEqual(miner_issue(delivery, self.now), "baseline fallback")
        self.settle()
        self.now += timedelta(minutes=1)
        self.prices(self.r.day, 100)
        before = self.db.read_bytes(), self.archive.path.read_bytes()
        report = self.cli("settled", 0)
        self.assertEqual(report["plan_fingerprint"], delivery["plan_fingerprint"])
        self.assertTrue(report["replay_verified"])
        self.assertEqual(miner_issue(report, self.now), "baseline fallback")
        self.assertEqual(report["intervals"], 24)
        self.assertNotIn("modeled", report)
        values = verify(self.db, self.job, economics=True)["modeled"]
        self.assertEqual(values["currency"], "CAD")
        self.assertEqual(Decimal(values["change"]), 0)
        self.assertEqual(values["baseline"], values["delivered"])
        self.assertEqual(before, (self.db.read_bytes(), self.archive.path.read_bytes()))

    def test_never_report_unsettled_values_or_a_corrupt_comparison(self):
        self.deliver()
        self.assertNotIn("modeled", verify(self.db, self.job, economics=True))
        self.settle()
        with self.service.store.connection(write=True) as db:
            db.execute(
                """UPDATE jobs SET result=json_set(result, '$.comparison_status.baseline',
                   'ready', '$.baseline', json_object('profit', 123)) WHERE id=?""",
                (self.job,),
            )
        report = verify(self.db, self.job, economics=True)
        self.assertEqual(report["status"], "mismatch")
        self.assertNotIn("modeled", report)

    def test_private_planner_submission(self):
        planner = ReplayKey().ss58_address
        inputs = {**self.inputs, "authorized_planners": [planner]}
        revision = self.service.put_inputs(*self.args, inputs)["input_revision"]
        self.service.publish_ranking(
            "day-ahead",
            "ieso",
            "storage",
            [qualified(planner, self.service.now())],
            reference="window",
        )
        self.service.set_available(planner, True)
        self.now = self.r.commit_at
        self.service.submit_private(planner, self.job, revision, {"net_mw": ["0.000"] * 24})
        before = verify(self.db, self.job)
        self.assertTrue(before["assigned"] and before["submitted"])
        self.assertIsNone(miner_issue(before, self.now))
        self.now = self.r.reveal_at
        self.service.advance()
        delivered = self.cli("delivered", 1)
        self.assertIsNone(miner_issue(delivered, self.now))
        self.assertEqual(miner_issue(delivered, self.r.checkpoint("storage")), "settlement overdue")
        self.settle()
        report = self.cli("settled", 0)
        self.assertEqual(report["source"], "miner")
        self.assertIsNone(miner_issue(report, self.now))
        self.assertNotIn(planner, str(report))
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE jobs SET ranking='[]'")
        self.assertEqual(self.cli("mismatch", 2)["reason"], "frozen ranking")
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE jobs SET assigned='other'")
        self.assertEqual(self.cli("mismatch", 2)["reason"], "planner authorization")

    def automatic(self):
        first, second = [ReplayKey().ss58_address for _ in range(2)]
        rows = [
            qualified(first, self.service.now(), sum_daily_per_mw="200"),
            qualified(second, self.service.now()),
        ]
        self.service.publish_ranking("day-ahead", "ieso", "storage", rows, reference="original")
        for key in (first, second):
            self.service.set_available(key, True)
        access.configure(
            self.service, self.args[0], self.asset, self.args[3], {"planners": [second, first]}
        )
        saved = self.service.put_inputs(
            *self.args, {**self.inputs, "planner_selection": "automatic"}
        )
        self.prices(self.r.day - timedelta(days=1))
        prepare_pending(self.service, self.archive)
        return first, second, saved["input_revision"]

    def scope(self):
        return {
            "owner": self.args[0],
            "assets": [{"asset": self.asset, "mechanism": self.args[3]}],
            "start": self.args[2],
            "end": self.args[2],
        }

    def cohort(self, previous=None):
        return report(self.db, self.archive.path, self.scope(), self.now, previous)

    def test_audit_retries_transient_reads_and_keeps_real_unavailability(self):
        self.now = self.r.reveal_at
        self.service.advance()
        with (
            patch("deploy.testnet.customer_performance.sleep") as wait,
            patch("deploy.testnet.verify_delivery.registry_reader") as reader,
        ):
            reader.side_effect = [sqlite3.OperationalError("busy"), registry_reader(self.db)]
            result = self.cohort()
        self.assertEqual(result["statuses"], {"unavailable": 1})
        self.assertEqual(reader.call_count, 2)
        wait.assert_called_once()

    def test_cutoff_survives_a_failed_report_and_missing_previous_file(self):
        self.automatic()
        self.now = self.r.commit_at
        self.service.advance()
        scope = self.scope()

        def read(db, job, *args, **kwargs):
            if job == "unreadable":
                raise sqlite3.OperationalError("busy")
            return verify(db, job, *args, **kwargs)

        with closing(sqlite3.connect(":memory:")) as ledger:
            with (
                patch("deploy.testnet.customer_performance.sleep"),
                patch(
                    "deploy.testnet.customer_performance.jobs",
                    return_value=[("unreadable", {}), (self.job, {})],
                ),
                patch("deploy.testnet.customer_performance.verify", side_effect=read),
                self.assertRaises(sqlite3.OperationalError),
            ):
                report(self.db, self.archive.path, scope, self.now, ledger=ledger)
            later = self.now + timedelta(days=2)
            saved = report(self.db, self.archive.path, scope, later, ledger=ledger)
            self.assertEqual(saved["jobs"][0]["cutoff_replay"], "recorded")
            other = dict(scope, end=str(self.r.day + timedelta(days=1)))
            detached = report(self.db, self.archive.path, other, later, ledger=ledger)
            self.assertEqual(detached["jobs"][0]["cutoff_replay"], "expired")

    def test_import_verified_cutoff_only_for_matching_decision(self):
        self.automatic()
        self.now = self.r.commit_at
        self.service.advance()
        previous = self.cohort()
        self.now += timedelta(days=2)
        with closing(sqlite3.connect(":memory:")) as ledger:
            report(self.db, self.archive.path, self.scope(), self.now, previous, ledger=ledger)
            saved = report(self.db, self.archive.path, self.scope(), self.now, ledger=ledger)
            self.assertEqual(saved["jobs"][0]["cutoff_replay"], "recorded")
            with self.service.store.connection(write=True) as db:
                db.execute("UPDATE jobs SET selection=json_set(selection,'$.reference','changed')")
            updated = report(self.db, self.archive.path, self.scope(), self.now, ledger=ledger)
            self.assertEqual(updated["jobs"][0]["cutoff_replay"], "expired")

    def test_audit_keeps_previous_output_when_archive_cannot_be_read(self):
        self.deliver()
        self.settle()
        scope = self.db.with_name("scope.json")
        scope.write_text(json.dumps(self.scope()))
        output = self.db.with_name("results.json")
        previous = json.dumps(self.cohort())
        output.write_text(previous)
        archive = self.db.with_name("missing.sqlite")
        args = [
            "--db",
            str(self.db),
            "--archive",
            str(archive),
            "--scope",
            str(scope),
            "--output",
            str(output),
        ]
        with (
            patch("deploy.testnet.customer_performance.sleep") as wait,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(customer_performance.main(args), 2)
            self.assertEqual(wait.call_count, 2)
            self.assertFalse(archive.exists())
            archive.touch()
            self.assertEqual(customer_performance.main(args), 2)
            self.assertEqual(wait.call_count, 4)
        self.assertEqual(output.read_text(), previous)

    def test_automatic_replays_the_cutoff_and_preserves_the_decision_after_expiry(self):
        first, second, revision = self.automatic()
        self.now = self.r.commit_at
        self.service.set_available(first, False)
        access.configure(
            self.service, self.args[0], self.asset, self.args[3], {"planners": [second]}
        )
        self.service.submit_private(first, self.job, revision, {"net_mw": ["0.000"] * 24})
        self.now = self.r.reveal_at
        self.service.advance()
        observed = self.cohort()
        row = observed["jobs"][0]
        self.assertEqual(row["cutoff_replay"], "verified")
        self.assertEqual((row["approval_count"], row["candidate_count"]), (2, 2))
        self.assertEqual(observed["modeled_miner_results"], [])
        self.settle()
        self.assertEqual(self.cohort()["modeled_miner_results"], [])
        settle_pending(self.service, self.archive, comparisons=True)
        self.now += timedelta(days=2)
        expired = self.cohort()
        self.assertEqual(expired["jobs"][0]["cutoff_replay"], "expired")
        self.assertEqual(expired["modeled_miner_results"], [])
        final = self.cohort(observed)
        result = final["jobs"][0]
        self.assertEqual(result["cutoff_replay"], "recorded")
        self.assertGreater(result["modeled"]["changed_intervals"], 0)
        self.assertFalse(result["modeled"]["same_plan"])
        summary = final["modeled_miner_results"][0]
        self.assertEqual((summary["selection"], summary["multiple_candidates"]), ("automatic", 1))
        self.assertEqual(summary["losses"], 1)
        for private in [self.asset, first, second, self.args[0], self.job]:
            self.assertNotIn(private, json.dumps(final))
        with self.service.store.connection(write=True) as db:
            db.execute("UPDATE jobs SET selection=json_set(selection,'$.reference','changed')")
        self.assertEqual(self.cohort(final)["modeled_miner_results"], [])

    def test_wrong_automatic_order_fails_even_when_the_first_miner_is_allowed(self):
        self.automatic()
        self.now = self.r.commit_at
        self.service.advance()
        with self.service.store.connection(write=True) as db:
            db.execute("UPDATE jobs SET ranking=json_remove(ranking,'$[1]')")
        self.assertEqual(self.cohort()["jobs"][0]["reason"], "cutoff ranking")

    def test_same_cutoff_reservations_only_count_against_later_jobs(self):
        first, second, _ = self.automatic()
        spec = self.service.asset(self.args[0], self.asset)
        other = self.service.register_asset(
            self.args[0], {k: spec[k] for k in ("market", "location", "template", "asset")}
        )["id"]
        access.configure(
            self.service, self.args[0], other, self.args[3], {"planners": [first, second]}
        )
        other_job = self.service.put_inputs(
            self.args[0], other, *self.args[2:], {**self.inputs, "planner_selection": "automatic"}
        )["job"]
        self.now = self.r.commit_at
        self.service.advance()
        for job, count in ((self.job, 2), (other_job, 1)):
            item = verify(self.db, job, observed_at=self.service.now())
            self.assertEqual(item["cutoff_replay"], "verified")
            self.assertEqual(item["candidate_count"], count)
            self.assertTrue(item["assigned"])

    def test_automatic_fallback_never_counts_as_a_miner_tie(self):
        self.automatic()
        self.now = self.r.commit_at
        self.service.advance()
        self.now = self.r.reveal_at
        self.service.advance()
        self.settle()
        result = self.cohort()
        self.assertEqual(result["baseline_deliveries"], 1)
        row = result["jobs"][0]
        self.assertEqual(row["fallback_reason"], "no timely valid proposal")
        self.assertTrue(row["modeled"]["same_plan"])
        self.assertEqual(row["modeled"]["changed_intervals"], 0)
        self.assertEqual(result["modeled_miner_results"], [])

    def test_economics_split_currency_and_selection_and_discard_pending(self):
        def case(currency, delta, mode="automatic", status="ready"):
            return dict(
                status="settled",
                replay_verified=True,
                selection=mode,
                source="miner",
                cutoff_replay="verified",
                modeled=dict(
                    currency=currency, change=delta, same_plan=False, baseline_status=status
                ),
            )

        changes = summarize(
            [
                case("CAD", "0"),
                case("CAD", "15"),
                case("CAD", "2", "explicit"),
                case("USD", "-5"),
                case("USD", "10", status="pending"),
                case("GBP", None),
            ]
        )
        self.assertEqual(
            [(r["selection"], r["currency"], r["change"]) for r in changes],
            [("automatic", "CAD", "15"), ("automatic", "USD", "-5"), ("explicit", "CAD", "2")],
        )
        self.assertEqual((changes[0]["wins"], changes[0]["ties"]), (1, 1))

    def test_delivery_check_respects_cutoffs(self):
        pending = verify(self.db, self.job)
        self.assertIsNone(miner_issue(pending, self.now))
        self.assertEqual(miner_issue(pending, self.r.commit_at), "no planner assigned")
        self.assertEqual(miner_issue(pending, self.r.reveal_at), "delivery overdue")

    def test_unavailable_and_missing_files(self):
        self.now = self.r.reveal_at
        self.service.advance()
        self.cli("unavailable", 2)
        missing = self.db.with_name("unavailable.sqlite")
        self.assertEqual(verify(missing, self.job)["status"], "unavailable")
        self.assertFalse(missing.exists())

    def test_only_requested_private_job_and_its_archived_observation_are_accepted(self):
        self.deliver()
        self.settle()
        self.assertEqual(verify(self.db, self.job + "other")["status"], "unavailable")
        missing = self.db.with_name("missing.sqlite")
        self.assertEqual(verify(self.db, self.job, missing)["status"], "unavailable")
        self.assertFalse(missing.exists())
        with closing(sqlite3.connect(self.archive.path)) as db, db:
            db.execute("UPDATE observations SET observed='unverified'")
        self.assertEqual(self.cli("mismatch", 2)["reason"], "archive observation")

    def test_idle_wal_reader_leaves_directory_and_database_unchanged(self):
        original = self.db.read_bytes()
        files = set(self.db.parent.iterdir())
        with registry_reader(self.db) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 1)
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM jobs")
        self.assertEqual(original, self.db.read_bytes())
        self.assertEqual(files, set(self.db.parent.iterdir()))

    def test_active_wal_reader_sees_committed_writes(self):
        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute("UPDATE jobs SET revision='updated'")
            writer.commit()
            with registry_reader(self.db) as db:
                self.assertEqual(db.execute("SELECT revision FROM jobs").fetchone()[0], "updated")

    def test_changed_inputs_delivery_or_settlement_are_rejected(self):
        self.deliver()
        self.settle()
        with self.service.store.connection() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (self.job,)).fetchone()
        for field, path in (
            ("inputs", "start_energy_mwh"),
            ("delivery", "net_mw[0]"),
            ("result", "plan_id"),
            ("result", "result.profit"),
            ("result", "source_revision"),
        ):
            with self.subTest(path=path):
                with self.service.store.connection(write=True) as db:
                    db.execute(
                        f"UPDATE jobs SET {field}=json_set(?, ?, 'changed') WHERE id=?",
                        (row[field], "$." + path, self.job),
                    )
                self.cli("mismatch", 2)
                with self.service.store.connection(write=True) as db:
                    db.execute(f"UPDATE jobs SET {field}=? WHERE id=?", (row[field], self.job))
        with closing(sqlite3.connect(self.archive.path)) as db, db:
            db.execute("UPDATE content SET body=x'00'")
        self.cli("mismatch", 2)

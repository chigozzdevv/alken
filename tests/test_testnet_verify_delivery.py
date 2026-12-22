import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from alken.chain.signing import ReplayKey
from alken.markets import Archive, normalized
from alken.protocol import canonical
from alken.rounds import for_market, intervals
from alken_api import CustomerService
from alken_api.archive import prepare_pending, settle_pending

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

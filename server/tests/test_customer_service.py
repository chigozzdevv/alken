import asyncio
import hashlib
import hmac
import io
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from alken.chain.evidence import Event, Pending, RoundContext, Store, verify_receipt_batches
from alken.chain.replay import certify_fixture_round
from alken.chain.signing import ReplayKey, sign, verify
from alken.evaluation import Journal
from alken.markets import Archive, normalized
from alken.protocol import canonical
from alken.rounds import for_market, intervals
from alken.scenarios import verify_public_assets
from alken.scoring import BenchmarkUnavailable
from alken_api import APIError, CustomerService
from alken_api.archive import prepare_pending
from alken_api.http import application
from alken_api.operator import run_connected
from alken_api.validation import PUBLIC_CONSENT
from alken_api.webhooks import send_next
from ranking_helpers import qualified

DAY = "2026-12-23"
DA = "day-ahead"
RT = "real-time"
SPEC = {
    "market": "caiso",
    "template": "storage",
    "location": "TH_NP15_GEN-APND",
    "asset": {
        "power_mw": 20,
        "energy_mwh": 40,
        "round_trip_efficiency": "0.86",
        "wear_cost_per_mwh": 4,
    },
}
INPUT = {"state_basis": "expected", "start_energy_mwh": 20}


class CustomerServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.r = for_market(DAY, "caiso", DA)
        self.now = self.r.seed_at - timedelta(hours=2)
        self.owner = ReplayKey()
        self.planner = ReplayKey().ss58_address
        signer = (self.owner.ss58_address, lambda msg: bytes.fromhex(sign(self.owner, msg)))
        self.options = {
            "clock": lambda: self.now,
            "signer": signer,
            "webhook_urls": {"ada": ["https://customer.example/energy"]},
        }
        self.path = Path(self.tmp.name) / "customers.sqlite"
        self.s = CustomerService(self.path, **self.options)
        self.ast = self.s.register_asset("ada", SPEC)["id"]
        self.app = application(self.s)
        self.token = self.s.issue_key("customer", "ada")

    def req(self, method, path, body=None, token=None):
        data = json.dumps(body).encode() if body is not None else b""
        env = {
            "PATH_INFO": path,
            "REQUEST_METHOD": method,
            "HTTP_AUTHORIZATION": "Bearer " + (token or self.token),
            "CONTENT_TYPE": "application/json",
            "CONTENT_LENGTH": str(len(data)),
            "wsgi.input": io.BytesIO(data),
        }
        status = []
        out = b"".join(self.app(env, lambda code, headers: status.append(int(code[:3]))))
        return status[0], json.loads(out)

    def test_private_flow_projection_authorization_and_replay(self):
        url = f"/v1/assets/{self.ast}"
        other = self.s.issue_key("customer", "other")
        self.assertEqual(self.req("GET", url, token=other)[0], 404)
        inputs = {**INPUT, "authorized_planners": [self.planner]}
        status, job = self.req("PUT", f"{url}/inputs/{DAY}/{DA}", inputs)
        self.assertEqual(status, 200)
        # A separate job for the same day and market has a later deadline.
        self.s.put_inputs("ada", self.ast, DAY, RT, INPUT)
        self.now = self.r.seed_at
        self.assertEqual(self.s.public_assets(self.r.id)["scenarios"], [])
        self.now = self.r.commit_at - timedelta(minutes=1)
        self.s.publish_ranking(
            DA,
            "caiso",
            "storage",
            [qualified(self.planner, self.s.now())],
            reference="verified-public-score-window",
        )
        planner_token = self.s.issue_key("planner", self.planner)
        self.req("PUT", "/v1/planner/availability", {"available": True}, planner_token)
        hook = self.s.subscribe("ada", "https://customer.example/energy")
        self.now = self.r.commit_at + timedelta(seconds=5)
        status, jobs = self.req("GET", "/v1/planner/jobs", token=planner_token)
        self.assertEqual(status, 200)
        self.assertEqual(len(jobs), 1)
        self.assertNotIn("owner", jobs[0])
        self.assertEqual(self.s.private_jobs(ReplayKey().ss58_address), [])
        proposal = {"net_mw": ["-20.000", "-20.000"] + ["0.000"] * 22}
        status, _ = self.req(
            "PUT",
            f"/v1/planner/jobs/{job['job']}/proposal",
            {"input_revision": job["input_revision"], "proposal": proposal},
            planner_token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            self.req("PUT", f"{url}/inputs/{DAY}/{DA}", {**inputs, "start_energy_mwh": 19})[0], 409
        )
        self.now = self.r.reveal_at
        with ThreadPoolExecutor(max_workers=4) as pool:
            deliveries = list(
                pool.map(lambda _: self.s.schedule("ada", self.ast, DAY, DA), range(4))
            )
        d = deliveries[0]
        self.assertEqual(d["net_mw"][:3], ["-20.000", "-1.566", "0.000"])
        self.assertEqual({x["plan_id"] for x in deliveries}, {d["plan_id"]})
        self.assertEqual(self.s.schedule("ada", self.ast, DAY, RT)["status"], "pending")
        self.assertEqual(self.s.result("ada", self.ast, DAY, DA)["status"], "pending")
        self.assertEqual(len(self.s.events("ada")), 1)
        self.assertEqual(self.s.events("other"), [])
        posts = []
        self.assertTrue(
            send_next(self.s, lambda url, body, headers: posts.append((body, headers)) or True)
        )
        self.assertFalse(send_next(self.s, lambda *args: False))
        body, headers = posts[0]
        self.assertEqual(json.loads(body)["plan_id"], d["plan_id"])
        self.assertEqual(
            headers["X-Alken-Signature"],
            hmac.new(
                hook["signing_secret"].encode(),
                headers["X-Alken-Timestamp"].encode() + b"." + body,
                hashlib.sha256,
            ).hexdigest(),
        )
        self.now = self.r.checkpoint("storage")
        self.s = CustomerService(self.path, **self.options)
        result = self.s.settle_plan(self.ast, DAY, DA, [20] * 24, reference="market-edition-7")
        self.assertTrue(result["simulated"])
        self.assertEqual(result["result"]["actions"]["net_mw"], d["net_mw"])
        self.assertEqual(result["plan_id"], d["plan_id"])
        self.assertEqual(self.s.result("ada", self.ast, DAY, DA), result)
        with self.assertRaises(APIError):
            self.s.settle_plan(self.ast, DAY, DA, [21] * 24, reference="market-edition-8")

    def test_fixed_energy_planner_delivery_and_settlement(self):
        spec = SPEC | {
            "template": "consumer",
            "asset": {
                "profile": "data-center",
                "min_mw": 1,
                "max_mw": 2,
                "min_energy_mwh": 30,
                "ramp_mw_per_hour": 1,
                "value_per_mwh": 1000,
            },
        }
        asset = self.s.register_asset("ada", spec)["id"]
        inputs = {
            "state_basis": "expected",
            "start_load_mw": 2,
            "target_energy_mwh": 36,
            "authorized_planners": [self.planner],
        }
        job = self.s.put_inputs("ada", asset, DAY, DA, inputs)
        self.s.prepare_baseline(
            asset,
            DAY,
            DA,
            [50] * 12 + [10] * 12,
            source_day="2026-12-21",
            published_at=self.now,
            reference="historic",
        )
        self.now = self.r.commit_at - timedelta(minutes=1)
        self.s.publish_ranking(
            DA, "caiso", "consumer", [qualified(self.planner, self.s.now())], reference="rank"
        )
        key = self.s.issue_key("planner", self.planner)
        self.s.set_available(self.planner, True)
        self.now = self.r.commit_at + timedelta(seconds=5)
        (assignment,) = self.s.private_jobs(self.planner)
        self.assertEqual(assignment["scenario"]["target_energy_mwh"], 36)
        path = f"/v1/planner/jobs/{job['job']}/proposal"
        for values, expected in [(["2.000"] * 24, 422), (["2.000"] * 12 + ["1.000"] * 12, 200)]:
            body = {"input_revision": job["input_revision"], "proposal": {"load_mw": values}}
            self.assertEqual(self.req("PUT", path, body, key)[0], expected)
        self.now = self.r.reveal_at
        delivery = self.s.schedule("ada", asset, DAY, DA)
        self.assertEqual(delivery["source"], "miner")
        self.now = self.r.checkpoint("consumer")
        report = self.s.settle_plan(asset, DAY, DA, [5] * 12 + [40] * 12, reference="actual")
        for name in ("result", "baseline", "hindsight"):
            self.assertEqual(sum(map(Decimal, report[name]["actions"]["load_mw"])), 36)
        self.assertEqual(
            Decimal(report["result"]["profit"]) - Decimal(report["baseline"]["profit"]), 420
        )

    def test_fallback_idempotent_missing_state_and_two_products(self):
        self.s.put_inputs("ada", self.ast, DAY, DA, INPUT)
        self.s.prepare_baseline(
            self.ast,
            DAY,
            DA,
            [20] * 24,
            source_day="2026-12-21",
            published_at=self.now - timedelta(minutes=2),
            reference="historic-7",
        )
        self.now = self.r.reveal_at
        d = self.s.schedule("ada", self.ast, DAY, DA)
        self.assertEqual(d["source"], "baseline")
        self.assertEqual(d["net_mw"], ["0.000"] * 24)
        self.now = for_market(DAY, "caiso", RT).commit_at
        self.assertEqual(self.s.schedule("ada", self.ast, DAY, RT)["status"], "unavailable")
        self.assertEqual(self.s.schedule("ada", self.ast, DAY, DA)["plan_id"], d["plan_id"])

    def test_archive_fallback_uses_last_complete_observed_day_and_frozen_edition(self):
        self.s.put_inputs("ada", self.ast, DAY, DA, INPUT)
        archive = Archive(Path(self.tmp.name) / "market.sqlite")
        source_day = "2026-12-20"

        def retain(value, when, day):
            rows = normalized(
                "caiso",
                DA,
                day,
                "TH_NP15_GEN-APND",
                "price",
                [(t, value) for t in intervals(day, "caiso", DA)],
            )
            revision = archive.put(canonical(rows))
            with closing(sqlite3.connect(archive.path)) as db, db:
                db.execute(
                    "INSERT INTO observations(series,observed,digest,sources) VALUES(?,?,?,?)",
                    (
                        f"caiso/day-ahead/TH_NP15_GEN-APND/price/{day}",
                        when.isoformat(),
                        revision,
                        "[]",
                    ),
                )

        retain(8, self.now - timedelta(minutes=2), source_day)
        retain(50, self.r.commit_at, source_day)
        retain(90, self.r.commit_at + timedelta(microseconds=1), "2026-12-21")
        self.now = self.r.commit_at + timedelta(minutes=2)
        prepare_pending(self.s, archive)
        with self.s.store.connection() as db:
            old = db.execute(
                "SELECT baseline_day,baseline_ref,baseline_published FROM jobs"
            ).fetchone()
        self.assertEqual(old["baseline_day"], source_day)
        self.assertLess(old["baseline_published"], self.r.commit_at.timestamp())
        self.now = self.r.reveal_at
        plan = self.s.schedule("ada", self.ast, DAY, DA)
        self.assertEqual(plan["source"], "baseline")
        self.assertEqual(plan["submission_ref"], old["baseline_ref"])

    def test_certified_window_clears_previous_pair_when_no_longer_eligible(self):
        self.s.publish_ranking(
            DA,
            "caiso",
            "storage",
            [{"hotkey": self.planner, "score": "0.5", "eligible": True}],
            reference="prior",
        )
        journal = Journal(Path(self.tmp.name) / "scores.sqlite")

        def publish():
            return self.s.publish_window(
                journal,
                {self.planner: self.now - timedelta(days=60)},
                as_of=DAY,
                mechanism=DA,
                owner=self.owner.ss58_address,
                genesis="a" * 64,
                netuid=1,
            )

        first = publish()
        self.assertEqual(first["eligible_pairs"], 0)
        self.assertEqual(publish(), first)
        current = next(
            r for r in self.s.leaderboard() if r["market"] == "caiso" and r["template"] == "storage"
        )
        self.assertEqual(current["scores"], [])
        self.assertEqual(current["reference"], first["reference"])
        evidence = self.s.window_evidence(first["reference"])
        self.assertEqual(
            (evidence["certificates"], evidence["through_day"], evidence["owner_hotkey"]),
            ({}, DAY, self.owner.ss58_address),
        )

    def test_publish_window_command_withholds_unverified_journal(self):
        # A newly registered subnet has no completed checkpoints in this
        # historical window. An extra local group must withhold publication.
        journal = Journal(Path(self.tmp.name) / "historical.sqlite")
        genesis = "a" * 64
        day = (self.now.date() - timedelta(days=1)).isoformat()
        graph = SimpleNamespace(owner_hotkey=self.owner.ss58_address, network_registered_at=1)
        client = SimpleNamespace(
            finalized_block=AsyncMock(return_value=1),
            timestamp=AsyncMock(return_value=self.now),
            subnets=SimpleNamespace(metagraph=AsyncMock(return_value=graph)),
            _substrate=SimpleNamespace(block_hash=AsyncMock(return_value="0x" + genesis)),
        )
        chain = SimpleNamespace(
            client=client,
            context=AsyncMock(return_value=SimpleNamespace(genesis=genesis, netuid=1)),
            registrations=AsyncMock(return_value=(graph, {})),
        )
        args = SimpleNamespace(
            command="publish-window",
            round=self.r.id,
            state=Path(self.tmp.name) / "state.sqlite",
            journal=journal.path,
            as_of=day,
            netuid=1,
        )
        result = asyncio.run(run_connected(self.s, args, chain))
        self.assertEqual(result["eligible_pairs"], 0)
        with closing(sqlite3.connect(journal.path)) as db, db:
            db.execute(
                "INSERT INTO groups VALUES(?,?,?,?,?)",
                (genesis + "/1/extra", DA, day, "unanchored", "[]"),
            )
        with self.assertRaises(Pending):
            asyncio.run(run_connected(self.s, args, chain))
        self.assertTrue(
            all(row["reference"] == result["reference"] for row in self.s.leaderboard())
        )

    def test_public_round_proof_and_certificate_required(self):
        self.check_public_delivery(False)

    def test_individual_public_certificate_delivers_same_schedule(self):
        self.check_public_delivery(True)

    def check_public_delivery(self, individual):
        with self.assertRaises(ValueError):
            self.s.put_inputs("ada", self.ast, DAY, DA, {**INPUT, "visibility": "public"})
        self.s.put_inputs(
            "ada", self.ast, DAY, DA, {**INPUT, "visibility": "public", "consent": PUBLIC_CONSENT}
        )
        self.now = self.r.seed_at
        envelope = self.s.public_assets(self.r.id)
        scenarios = verify_public_assets(
            self.r, envelope, self.owner.ss58_address, lambda a, b, c: verify(a, b, c.hex())
        )
        self.assertEqual(len(scenarios), 1)
        self.assertNotIn(self.ast, json.dumps(envelope))
        props = {"scenario": scenarios[0]["id"], "net_mw": ["-20.000", "-20.000"] + ["0.000"] * 22}
        prices = [
            {
                "price": "20",
                "minutes": 60,
                "market": "caiso",
                "location": "TH_NP15_GEN-APND",
                "currency": "USD",
                "product": "da",
                "interval_start": t.isoformat(),
            }
            for t in intervals(DAY, "caiso", DA)
        ]
        directory = Path(self.tmp.name) / "evidence"
        fixture = certify_fixture_round(
            scenarios,
            {"alice": [props]},
            individual=individual,
            commit_at=self.r.commit_at,
            checkpoint_at=self.r.checkpoint("storage"),
            sources={
                "prices": prices,
                "baseline_prices": [
                    dict(row, interval_start=t.isoformat())
                    for row, t in zip(prices, intervals("2026-12-20", "caiso", DA), strict=True)
                ],
            },
            directory=directory,
        )
        tx = fixture["transcript"]
        ctx = RoundContext(**tx["context"])
        events = [Event(**event) for event in tx["events"]]
        store = Store(directory / "validator-0.sqlite")
        miner = fixture["miner_keys"]["alice"]
        self.now = self.r.commit_at - timedelta(minutes=1)
        self.s.publish_ranking(
            DA,
            "caiso",
            "storage",
            [qualified(miner, self.s.now(), "0.75")],
            reference="previous-window",
        )
        self.now = self.r.commit_at + timedelta(minutes=1)
        # Only the network reader is substituted. The operator command uses the
        # finalized events, stored reveals and real quorum signatures from the fixture.
        client = SimpleNamespace(
            finalized_block=AsyncMock(return_value=2), timestamp=AsyncMock(return_value=self.now)
        )
        chain = SimpleNamespace(
            client=client,
            context=AsyncMock(return_value=ctx),
            commitments=AsyncMock(return_value=[e for e in events if e.kind == "commit"]),
            block_at_or_after=AsyncMock(return_value=2),
            events=AsyncMock(return_value=[e for e in events if e.kind == "receipt"]),
        )
        args = SimpleNamespace(
            command="observe-public", round=self.r.id, state=store.path, netuid=1, follow=False
        )
        self.assertEqual(asyncio.run(run_connected(self.s, args, chain))["new_candidates"], 1)
        self.now = self.r.reveal_at
        d = self.s.schedule("ada", self.ast, DAY, DA)
        self.assertEqual(d["net_mw"][1], "-1.566")
        self.now = self.r.checkpoint("storage") + timedelta(minutes=1)
        with self.assertRaises(ValueError):
            self.s.settle_plan(self.ast, DAY, DA, [20] * 24, reference="arbitrary")
        settlement = (
            self.ast,
            DAY,
            DA,
            ctx,
            events,
            store,
            fixture["manifest"],
            tx["checkpoint_height"],
        )
        if individual:
            with self.assertRaises(ValueError):
                self.s.settle_public(
                    *settlement[:6],
                    dict(fixture["manifest"], key=[*fixture["manifest"]["key"][:-1], "other"]),
                    settlement[-1],
                )
            with self.assertRaises(Pending):
                self.s.settle_public(
                    *settlement[:6],
                    dict(fixture["manifest"], result_digest="00" * 32),
                    settlement[-1],
                )

        def delayed(*args, **kwargs):
            # The normal API may read the immutable issued-plan cashflow while
            # this independent optimization is still running.
            read = self.s.result("ada", self.ast, DAY, DA)
            self.assertEqual(read["plan_id"], d["plan_id"])
            self.assertIsNotNone(read["result"]["profit"])
            raise BenchmarkUnavailable("time limit")

        with (
            patch("alken_api.workflows.settlement.baseline", side_effect=delayed),
            patch("alken_api.workflows.settlement.best", side_effect=delayed),
        ):
            pending = self.s.settle_public(*settlement)
        self.assertEqual(
            pending["comparison_status"], {"baseline": "pending", "hindsight": "pending"}
        )
        self.s = CustomerService(self.path, **self.options)
        with patch("alken_api.workflows.settlement.baseline", side_effect=delayed):
            partial = self.s.settle_public(*settlement)
        self.assertEqual(
            partial["comparison_status"], {"baseline": "pending", "hindsight": "ready"}
        )
        with patch(
            "alken_api.workflows.settlement.best",
            side_effect=AssertionError("unexpected re-optimization"),
        ):
            result = self.s.settle_public(*settlement, solver_seconds=120)
        self.assertEqual(result["comparison_status"], {"baseline": "ready", "hindsight": "ready"})
        self.assertEqual(result["result"], pending["result"])
        self.assertEqual(result["hindsight"], partial["hindsight"])
        self.assertEqual(result["plan_id"], pending["plan_id"])
        self.assertEqual(result["result"]["actions"]["net_mw"], d["net_mw"])
        self.assertIsNotNone(result["baseline"])
        self.assertEqual(d["public_submission"]["hotkey"], miner)
        self.assertEqual(d["public_submission"]["block_extrinsics"], [[2, 0]])
        self.assertEqual(self.s.ingest_public(ctx, events, store, self.r.id)["new_candidates"], 0)
        self.assertEqual(self.s.schedule("ada", self.ast, DAY, DA), d)
        # Cancellation preserves the already public disclosure and immutable plan.
        self.s.stop_asset("ada", self.ast)
        self.assertEqual(self.s.public_assets(self.r.id), envelope)

    def test_gb_partial_position_preserves_imbalance_only_on_comparison_retry(self):
        r = for_market(DAY, "gb", RT)
        ast = self.s.register_asset("ada", dict(SPEC, market="gb", location="GB"))["id"]
        prices = [20] * 48
        self.s.put_inputs("ada", ast, DAY, RT, {**INPUT, "contracted_mwh": [1] * 48})
        self.s.prepare_baseline(
            ast, DAY, RT, prices, source_day="2026-12-20", published_at=self.now, reference="past"
        )
        self.now = r.checkpoint("storage")
        with patch(
            "alken_api.workflows.settlement.best", side_effect=BenchmarkUnavailable("time limit")
        ):
            partial = self.s.settle_plan(ast, DAY, RT, prices, reference="edition")
        self.assertEqual(
            partial["comparison_status"], {"baseline": "ready", "hindsight": "pending"}
        )
        self.assertIsNone(partial["result"]["profit"])
        self.assertEqual(partial["result"]["settlement_basis"], "imbalance-component-only")
        with self.assertRaises(APIError):
            self.s.settle_plan(ast, DAY, RT, [40] * 48, reference="different")
        replay = self.s.settle_plan(ast, DAY, RT, prices, reference="edition")
        self.assertEqual(replay["result"], partial["result"])
        self.assertIsNone(replay["hindsight"]["profit"])
        self.assertEqual(replay["comparison_status"]["hindsight"], "ready")

    def test_late_payload_after_downtime_cannot_be_backdated_to_anchor(self):
        public_inputs = {**INPUT, "visibility": "public", "consent": PUBLIC_CONSENT}
        self.s.put_inputs("ada", self.ast, DAY, DA, {**public_inputs, "start_energy_mwh": 17})
        self.s.put_inputs("ada", self.ast, DAY, DA, public_inputs)
        with self.assertRaises(APIError):
            self.s.public_assets(self.r.id)
        # The signing process stops before T-24. Its last authorized public
        # input revision is already durably signed but remains embargoed.
        self.now = self.r.seed_at
        restarted = CustomerService(self.path, clock=lambda: self.now)
        envelope = restarted.public_assets(self.r.id)
        scenarios = verify_public_assets(
            self.r, envelope, self.owner.ss58_address, lambda a, b, c: verify(a, b, c.hex())
        )
        self.assertEqual(scenarios[0]["asset"]["start_energy_mwh"], 20)
        proposal = {"scenario": scenarios[0]["id"], "net_mw": ["9.000"] + ["0.000"] * 23}
        directory = Path(self.tmp.name) / "late-proof"
        fixture = certify_fixture_round(
            scenarios,
            {"planner": [proposal]},
            commit_at=self.r.commit_at,
            checkpoint_at=self.r.checkpoint("storage"),
            sources={"fixture-price": []},
            directory=directory,
        )
        tx = fixture["transcript"]
        ctx = RoundContext(**tx["context"])
        events = [Event(**e) for e in tx["events"]]
        miner = fixture["miner_keys"]["planner"]
        self.now = self.r.commit_at - timedelta(minutes=1)
        restarted.publish_ranking(
            DA,
            "caiso",
            "storage",
            [qualified(miner, restarted.now(), 1)],
            reference="prior-ranking",
        )
        restarted.prepare_baseline(
            self.ast,
            DAY,
            DA,
            [20] * 24,
            source_day="2026-12-20",
            published_at=self.now,
            reference="historical",
        )
        self.now = self.r.reveal_at - timedelta(seconds=1)
        missing = Store(Path(self.tmp.name) / "no-local-payload.sqlite")
        report = restarted.ingest_public(ctx, events, missing, self.r.id)
        self.assertEqual(report, {"missing_batches": [[2, 0]], "new_candidates": 0})
        # No delivery worker ran during the outage. The validator recovers a
        # genuine, timely proof during downtime, after customer delivery closed.
        self.now = self.r.reveal_at + timedelta(minutes=5)
        restarted = CustomerService(self.path, clock=lambda: self.now)
        recovered = Store(directory / "validator-0.sqlite")
        accepted, _ = verify_receipt_batches(ctx, events, recovered, round_id=self.r.id)
        self.assertIn(miner, accepted)
        with restarted.store.connection() as db:
            self.assertIsNone(db.execute("SELECT delivery FROM jobs").fetchone()[0])
        self.assertEqual(
            restarted.ingest_public(ctx, events, recovered, self.r.id)["new_candidates"], 0
        )
        delivered = restarted.schedule("ada", self.ast, DAY, DA)
        self.assertEqual(delivered["source"], "baseline")
        self.assertEqual(delivered["net_mw"], ["0.000"] * 24)
        self.assertEqual(restarted.public_assets(self.r.id), envelope)
        self.assertEqual(restarted.events("ada")[0]["plan_id"], delivered["plan_id"])

    def test_withdrawal_before_seed_invalidates_staged_signed_list(self):
        self.s.put_inputs(
            "ada", self.ast, DAY, DA, {**INPUT, "visibility": "public", "consent": PUBLIC_CONSENT}
        )
        offline = CustomerService(self.path, clock=lambda: self.now)
        offline.put_inputs("ada", self.ast, DAY, DA, INPUT)
        self.now = self.r.seed_at
        self.assertEqual(self.s.public_assets(self.r.id)["scenarios"], [])

    def test_pub_freeze_and_private_routes(self):
        self.s.put_inputs(
            "ada", self.ast, DAY, DA, {**INPUT, "visibility": "public", "consent": PUBLIC_CONSENT}
        )
        self.now = self.r.seed_at
        with self.assertRaises(APIError):
            self.s.put_inputs("ada", self.ast, DAY, DA, INPUT)
        self.assertEqual(self.req("POST", "/v1/leaderboard", {"scores": []})[0], 404)
        self.assertEqual(
            self.req("POST", "/v1/webhooks", {"url": "https://other.example/"})[0], 422
        )
        self.assertEqual(self.req("GET", f"/v1/assets/{self.ast}", token="bad-token")[0], 401)

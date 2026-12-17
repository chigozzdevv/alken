import json
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from wsgiref.simple_server import make_server

from alken.chain.signing import ReplayKey
from alken.markets import Archive, normalized
from alken.protocol import canonical
from alken.rounds import for_market, intervals
from alken_api import CustomerService, access
from alken_api.archive import prepare_pending, settle_pending
from alken_api.http import application
from miner.private import PrivateMiner
from ranking_helpers import qualified
from test_customer_service import DA, DAY, INPUT, SPEC


class PrivatePipeline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.r = for_market(DAY, "caiso", DA)
        self.now = self.r.commit_at - timedelta(seconds=65)
        self.service = CustomerService(self.dir / "api.sqlite", clock=lambda: self.now)
        self.market = Archive(self.dir / "archive.sqlite")
        self.planner = ReplayKey().ss58_address
        self.key = self.service.issue_key("planner", self.planner)
        self.asset = self.service.register_asset("org", SPEC)["id"]
        self.service.put_inputs(
            "org", self.asset, DAY, DA, {**INPUT, "authorized_planners": [self.planner]}
        )
        self.service.publish_ranking(
            DA,
            "caiso",
            "storage",
            [qualified(self.planner, self.service.now(), 1)],
            reference="window",
        )
        self.args = ("org", self.asset, DAY, DA)

    def record(self, day, offset=0):
        ticks = intervals(day, "caiso", DA)
        rows = normalized(
            "caiso",
            DA,
            day,
            SPEC["location"],
            "price",
            [(t, i + offset) for i, t in enumerate(ticks)],
        )
        revision = self.market.put(canonical(rows))
        import sqlite3
        from contextlib import closing

        with closing(sqlite3.connect(self.market.path)) as db, db:
            db.execute(
                "INSERT INTO observations(series,observed,digest,sources) VALUES(?,?,?,?)",
                (
                    f"caiso/{DA}/{SPEC['location']}/price/{day}",
                    (self.now - timedelta(seconds=1)).isoformat(),
                    revision,
                    json.dumps([]),
                ),
            )
        return revision

    def test_assigned_delivery_and_settlement_across_restart(self):
        self.service.put_inputs(
            "org", self.asset, DAY, DA, {**INPUT, "planner_selection": "automatic"}
        )
        self.record("2026-12-21")
        prepare_pending(self.service, self.market)
        with make_server("127.0.0.1", 0, application(self.service)) as server:
            url = f"http://127.0.0.1:{server.server_port}"
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                worker = PrivateMiner(url, self.key, self.market, clock=self.service.now)
                self.assertEqual(worker.once()["assigned"], 0)
                access.configure(self.service, "org", self.asset, DA, {"planners": [self.planner]})
                self.now = self.r.commit_at
                self.assertEqual(worker.once(), {"assigned": 1, "submitted": 1})
                self.assertEqual(worker.once()["assigned"], 0)
            finally:
                server.shutdown()
                thread.join()
        self.now = self.r.reveal_at
        plan = self.service.schedule(*self.args)
        self.assertEqual(plan["source"], "miner")
        self.assertEqual(plan["planner"], self.planner)
        self.assertEqual(plan["selection"]["reference"], "window")
        self.assertEqual(settle_pending(self.service, self.market)["checked"], 0)
        self.now = self.r.checkpoint("storage")
        self.assertEqual(settle_pending(self.service, self.market)["pending"], 1)
        original = self.record(DAY)
        settle_pending(self.service, self.market)
        first = self.service.result(*self.args)
        self.assertEqual(first["plan_id"], plan["plan_id"])
        self.assertEqual(first["comparison_status"]["hindsight"], "pending")
        self.now += timedelta(minutes=1)
        self.record(DAY, 500)
        restarted = CustomerService(self.service.store.path, clock=lambda: self.now)
        self.assertEqual(settle_pending(restarted, self.market, comparisons=True)["pending"], 0)
        result = restarted.result(*self.args)
        self.assertEqual(result["source_manifest"]["price"]["digest"], original)
        self.assertEqual(result["result"], first["result"])
        self.assertEqual(result["comparison_status"], {"baseline": "ready", "hindsight": "ready"})
        self.assertEqual(settle_pending(restarted, self.market)["checked"], 0)
        with self.service.store.connection() as db:
            for table in ("customer_lists", "candidates"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    def test_expired_lease_does_not_assign(self):
        self.service.set_available(self.planner, True, lease_seconds=30)
        self.now = self.r.commit_at
        self.assertEqual(self.service.private_jobs(self.planner), [])
        self.now = self.r.reveal_at
        self.assertEqual(self.service.schedule(*self.args)["status"], "unavailable")

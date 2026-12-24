import unittest
from contextlib import closing
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alken.markets import Archive
from alken.rounds import for_market, intervals
from alken.scenarios import derive
from alken.scoring.window import ScenarioResult
from alken.simulator import project

from deploy.testnet.comparison import LEAD_MINUTES, dispatch_report, replay


class DispatchComparison(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.archive = Archive(Path(folder.name) / "market.sqlite")
        r = for_market("2026-12-21", "caiso", "day-ahead")
        s = next(
            s for s in derive(r, "ab" * 32) if s["market"] == "caiso" and s["template"] == "storage"
        )
        self.checkpoint = r.checkpoint("storage")
        ticks = intervals(r.day, s["market"], r.mechanism)
        self.archive._record(
            s["market"],
            r.mechanism,
            r.day,
            s["location"],
            "price",
            [(t, 30) for t in ticks],
            [],
        )
        self.observe(self.checkpoint - timedelta(seconds=1))
        plan = project(s, {"net_mw": ["0.000"] * s["intervals"]})
        self.row = ScenarioResult(
            s,
            r.commit_at,
            Decimal(0),
            Decimal(1),
            dict.fromkeys(LEAD_MINUTES, Decimal(0)),
            dict.fromkeys(LEAD_MINUTES, plan),
        )
        self.status = {
            "participants": [
                {"role": "miner", "node": key, "hotkey": key, "uid": uid}
                for uid, key in enumerate(LEAD_MINUTES)
            ],
            "registrations": {key: {"at": r.seed_at.isoformat()} for key in LEAD_MINUTES},
        }

    def observe(self, at):
        with closing(self.archive.connect()) as db, db:
            db.execute("UPDATE observations SET observed=?", (at.isoformat(),))

    def test_rejects_unreproducible_profit_and_late_prices(self):
        keys = {"m2": "m2"}
        self.assertEqual(replay(self.row, keys, self.archive), {"m2": 0})
        self.row.profits["m2"] = Decimal(1)
        with self.assertRaisesRegex(ValueError, "did not reproduce"):
            replay(self.row, keys, self.archive)
        self.observe(self.checkpoint)
        with self.assertRaises(KeyError):
            replay(self.row, keys, self.archive)

    def test_forward_requires_every_miner_to_start_after_freeze_and_submit(self):
        cutoff = self.row.commit_time - timedelta(minutes=max(LEAD_MINUTES.values()))
        earlier = cutoff - timedelta(seconds=1)
        with patch("deploy.testnet.comparison.verified_records", return_value=[self.row]):
            past = dispatch_report(self.status, {}, {}, self.archive, cutoff)
            future = dispatch_report(self.status, {}, {}, self.archive, earlier)
            self.row.profits.pop("m7")
            missing = dispatch_report(self.status, {}, {}, self.archive, earlier)
        self.assertEqual(past["historical"]["cases"], 1)
        self.assertEqual(past["forward"]["cases"], 0)
        self.assertEqual(future["forward"]["cases"], 1)
        self.assertEqual(missing["forward"]["cases"], 0)
        self.assertEqual(missing["excluded"], {self.row.scenario["id"]: "missing submission"})

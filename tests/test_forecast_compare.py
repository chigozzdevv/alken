import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from alken.markets import Archive
from alken.rounds import get, intervals
from alken.scenarios import derive

from deploy.testnet.forecast_compare import activation, report
from tests.test_testnet_value import snapshot


class ForecastComparison(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.miner = Archive(Path(root.name) / "miner.sqlite")
        self.validator = Archive(Path(root.name) / "validator.sqlite")
        self.status = snapshot(datetime(2026, 12, 22, 1, tzinfo=UTC))
        self.status["height"] = max(s["height"] for s in self.status["roundSeeds"].values())
        self.r = get("2026-12-22/day-ahead-2")
        self.s = next(s for s in derive(self.r, "a" * 64) if s["id"] == f"{self.r.id}/caiso/04")
        case = next(c for c in self.status["evaluations"] if c["id"] == self.s["id"])
        mw = self.s["asset"]["max_mw"]
        self.full = 24 * mw * 23
        self.observed = {"3": str(23 * mw * 23)}
        case["result"] = {
            "certificate": "c" * 64,
            "baseline": str(self.full),
            "hindsight": str(self.full),
            "profits": self.observed,
        }
        self.status["scores"]["matched"] += 1
        self.status["scores"]["markets"]["caiso"] += 1
        cutoff = self.r.commit_at - timedelta(hours=1)
        for age in range(1, 8):
            values = [20 if age <= 3 else 40] * 24
            values[7] = 30 if age <= 3 else 70
            self.record(self.miner, age, values, cutoff - timedelta(minutes=1))
        self.record(self.validator, 0, [20] * 24, self.r.commit_at + timedelta(hours=10))

    def record(self, archive, age, values, at):
        day = self.r.day - timedelta(days=age)
        clock = intervals(day, "caiso", "day-ahead")
        archive._record(
            "caiso",
            "day-ahead",
            day,
            self.s["location"],
            "price",
            zip(clock, values, strict=True),
            [],
        )
        with closing(archive.connect()) as db, db:
            db.execute(
                "UPDATE observations SET observed=? WHERE id=(SELECT max(id) FROM observations)",
                (at.isoformat(),),
            )

    def compare(self, **kwargs):
        return report(self.status, self.miner, self.validator, **kwargs)

    def test_reproduces_original_before_counting_revised_load(self):
        cutoff = self.r.commit_at - timedelta(hours=1)
        self.record(self.miner, 1, [999] * 24, cutoff)
        self.record(self.miner, 0, [999] * 24, cutoff - timedelta(hours=1))
        self.record(self.validator, 0, [999] * 24, self.r.checkpoint("consumer"))
        data = self.compare(since=self.r.day, through=self.r.day)
        self.assertEqual(data["reproduced"], 1)
        self.assertEqual(data["counts"]["original"]["losses"], 1)
        self.assertEqual(data["counts"]["revised"]["ties"], 1)
        self.assertEqual(data["currencies"]["USD"]["improved"], 1)
        self.assertEqual(self.compare(through=self.r.day - timedelta(days=1))["matched_loads"], 0)

    def test_never_infers_the_deployment_date_from_realized_profit(self):
        self.observed["3"] = str(self.full)
        data = self.compare()
        self.assertEqual(data["excluded"], {"profit_mismatch": [self.s["id"]]})
        self.assertEqual(data["currencies"], {})
        self.assertEqual(self.compare(revised_from=self.r.day)["reproduced"], 1)
        at = activation(self.r.commit_at.isoformat())
        self.assertEqual(self.compare(revised_from=at)["reproduced"], 1)
        self.assertEqual(self.compare(revised_from=at + timedelta(seconds=1))["reproduced"], 0)
        with self.assertRaises(ValueError):
            activation("2026-12-23T01:30")

    def test_no_substitution_between_archives(self):
        self.assertEqual(report(self.status, self.validator, self.miner)["reproduced"], 0)
        with self.assertRaises(ValueError):
            self.compare(since=self.r.day + timedelta(days=1), through=self.r.day)

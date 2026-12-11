import tempfile
import unittest
from datetime import date
from pathlib import Path

from alken.chain.evidence import digest
from alken.rounds import get
from alken.scenarios import derive
from deploy.testnet.trial import campaign, compare_round, journal, schedule


class TestTrialCoverage(unittest.TestCase):
    def setUp(self):
        self.r = get("2026-12-23/day-ahead-1")
        self.scenarios = derive(self.r, bytes(32))
        self.scenario = self.scenarios[0]
        template = self.scenario["template"]
        genesis = "a" * 64
        key = [
            genesis,
            9,
            self.r.id,
            "nyiso",
            template,
            int(self.r.checkpoint(template).timestamp()),
        ]
        self.identity = f"{genesis}/9/{digest(key)}"

    def compare(self, left, right):
        return compare_round(self.r, self.scenarios, "a" * 64, 9, (left, right))

    def test_campaign_includes_all_rounds_and_checkpoints(self):
        rows = schedule(campaign(date(2026, 12, 23)))
        self.assertEqual(len(rows), 56)
        self.assertEqual(sum(r["synthetic_scenarios"] for r in rows), 1596)
        self.assertEqual(rows[0]["seed_utc"], "2026-12-21T08:00:00+00:00")
        self.assertEqual(rows[-1]["checkpoints_utc"]["producer"], "2027-01-07T08:00:00+00:00")

    def test_missing_void_and_unsubmitted_stay_in_denominator(self):
        ref = "b" * 64
        one = {
            "scenario": self.scenario,
            "commit_time": self.r.commit_at.isoformat(),
            "baseline": "0",
            "hindsight": "5",
            "profits": {"miner": "2"},
            "plans": {"miner": {"scenario": self.scenario["id"]}},
        }
        j = {self.identity: (ref, [one])}
        result = self.compare(j, j)
        self.assertEqual((result["expected"], result["matched_scores"]), (6, 1))
        self.assertEqual(self.compare(j, {})["matched_scores"], 0)
        empty = {self.identity: (ref, [])}
        self.assertEqual(self.compare(empty, empty)["matched_scores"], 0)
        no_plan = dict(one, profits={}, plans={})
        empty = {self.identity: (ref, [no_plan])}
        result = self.compare(empty, empty)
        self.assertEqual((result["matched_scores"], result["without_miner_scores"]), (0, 1))
        other = {self.identity: (ref, [dict(one, profits={"miner": "3"})])}
        self.assertIn("score mismatch", self.compare(j, other)["groups"].values())
        other = {self.identity: ("c" * 64, [one])}
        self.assertIn("certificate mismatch", self.compare(j, other)["groups"].values())
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.compare(j, {self.identity: (ref, [one, one])})
        incomplete = dict(one, profits={"miner": None})
        with self.assertRaisesRegex(ValueError, "matching plan"):
            self.compare(j, {self.identity: (ref, [incomplete])})

    def test_missing_journal_is_never_created(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.db"
            with self.assertRaises(FileNotFoundError):
                journal(path, self.r.day, self.r.day, "a" * 64, 9)
            self.assertFalse(path.exists())

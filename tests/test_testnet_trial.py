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
            "ieso",
            template,
            int(self.r.checkpoint(template).timestamp()),
        ]
        self.identity = f"{genesis}/9/{digest(key)}"
        self.single = f"{genesis}/9/{digest([*key, self.scenario['id']])}"

    def compare(self, left, right):
        return compare_round(self.r, self.scenarios, "a" * 64, 9, (left, right))

    def test_replay_preserves_enrollment_across_days(self):
        import json
        import sqlite3
        from contextlib import closing
        from datetime import timedelta
        from alken.competition import standings
        from alken.chain.replay import _fixture_key
        from alken.evaluation import Journal

        miners = [_fixture_key("miner", name).ss58_address for name in ("forecast", "clone")]
        first = self.r.day
        with tempfile.TemporaryDirectory() as root:
            for i in range(2):
                ledger = Journal(Path(root) / f"journal-{i}.sqlite")
                with closing(sqlite3.connect(ledger.path)) as db, db:
                    for offset in range(4):
                        day = first + timedelta(days=offset)
                        r = get(f"{day}/day-ahead-1")
                        for s in derive(r, bytes(32))[:3]:
                            result = {
                                "scenario": s,
                                "commit_time": r.commit_at.isoformat(),
                                "baseline": "0",
                                "hindsight": "20",
                                "profits": dict.fromkeys(miners, "10"),
                                "plans": dict.fromkeys(
                                    miners, {"scenario": s["id"], "net_mw": ["0.000"] * 24}
                                ),
                            }
                            ref = digest(s)
                            identity = f"{digest('archived-replay/1')}/1/{ref}"
                            db.execute(
                                "INSERT INTO groups VALUES (?,?,?,?,?)",
                                (identity, r.mechanism, day.isoformat(), ref, json.dumps([result])),
                            )
            result = standings(Path(root), first, first + timedelta(days=3))
            self.assertEqual(result["day-ahead"]["weights"], {"forecast": "0.5", "clone": "0.5"})
            self.assertEqual(result["real-time"]["weights"], {"owner": "1"})

    def test_campaign_includes_all_rounds_and_checkpoints(self):
        rows = schedule(campaign(date(2026, 12, 23)))
        self.assertEqual(len(rows), 56)
        self.assertEqual(sum(r["synthetic_scenarios"] for r in rows), 756)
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
        single = {self.single: (ref, [one])}
        self.assertEqual(self.compare(single, single)["matched_scores"], 1)
        self.assertEqual(self.compare(single, {})["matched_scores"], 0)
        with self.assertRaisesRegex(ValueError, "overlapping"):
            self.compare(j, single)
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

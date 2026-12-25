import json
import tempfile
import unittest
from copy import deepcopy
from datetime import date
from decimal import Decimal
from pathlib import Path

from alken.scenarios import derive
from alken.scoring import ScenarioResult
from alken_api.selection import POLICY

from deploy.testnet.dashboard import evaluations, observed_scores, standings
from deploy.testnet.insights import STRATEGIES, comparisons, unresolved
from deploy.testnet.trial import campaign
from deploy.testnet.verify_snapshot import verify


class PublicInsights(unittest.TestCase):
    def setUp(self):
        self.rounds = campaign(date(2026, 12, 16))
        r = self.rounds[0]
        self.now = r.checkpoint("storage")
        self.cutoff = int(r.commit_at.timestamp())
        self.people = [
            {"role": "miner", "uid": i, "node": node, "hotkey": node}
            for i, node in enumerate(STRATEGIES, 3)
        ]
        self.miners = {p["hotkey"]: p["uid"] for p in self.people}
        self.reg = {key: {"at": r.seed_at.isoformat()} for key in self.miners}
        self.row = ScenarioResult(
            derive(r, "a" * 64)[0],
            r.commit_at,
            Decimal(4),
            Decimal(12),
            {"m2": Decimal(7), "m6": Decimal(11)},
        )
        self.order = {
            "policy": POLICY,
            "checked": self.cutoff - 10,
            "order": ["m2"],
            "basis": {
                "m2": {
                    "days": 7,
                    "valid": 12,
                    "due": 12,
                    "adjusted": "2",
                    "sumDaily": "15",
                    "worst": "1",
                    "private_history": "secret",
                }
            },
        }
        self.key = r.id + "/ieso/storage"

    def compare(self, order):
        return comparisons([self.row], self.people, self.reg, {self.key: order})

    def test_selection_has_no_hindsight_and_only_discloses_public_metrics(self):
        output = self.compare(self.order)
        self.assertNotIn("secret", json.dumps(output))
        self.assertEqual(output["currencies"]["CAD"]["automatic"]["change"], "3.00")
        self.assertEqual(output["currencies"]["CAD"]["fixed"][4]["change"], "7.00")
        for invalid in [self.cutoff, self.cutoff + 1, self.cutoff - 3601]:
            self.assertIsNone(self.compare({**self.order, "checked": invalid}))
        stale = self.compare({**self.order, "checked": None})
        self.assertEqual(stale["currencies"]["CAD"]["automatic"]["change"], "0.00")
        self.assertEqual(stale["currencies"]["CAD"]["selected"], 0)
        self.assertIsNone(self.compare({**self.order, "order": ["m2", "m2"]}))

    def test_only_matching_void_certificates_are_definitive(self):
        proof = {"reason": "missing-data", "certificate": "c" * 64, "debug": "secret"}
        worker = {"voids": {"case": proof}}
        self.assertEqual(unresolved({"v1": worker, "v2": {}}, "case"), {"reason": "pending"})
        self.assertEqual(
            unresolved({"v1": worker, "v2": worker}, "case"),
            {"reason": "missing-data", "certificate": "c" * 64},
        )
        self.assertEqual(
            unresolved({n: {"pending": {"case": "quorum"}} for n in ("v1", "v2")}, "case"),
            {"reason": "quorum"},
        )

    def test_verifier_rejects_altered_decisions_and_weights(self):
        seeds = {
            r.seed_at.isoformat(): {"hash": "a" * 64, "height": 1}
            for r in self.rounds
            if r.seed_at <= self.now
        }
        with tempfile.TemporaryDirectory() as folder:
            cases = evaluations(
                self.rounds, seeds, self.now, {"v1": {}, "v2": {}}, Path(folder), self.miners
            )
        sid = self.row.scenario["id"]
        entry = next(c for c in cases if c["id"] == sid)
        entry.pop("reason")
        entry["result"] = {
            "baseline": "4",
            "hindsight": "12",
            "profits": {"3": "7", "4": "11"},
            "certificate": "b" * 64,
        }
        certified = {sid: "b" * 64}
        details = {}
        d = {
            "netuid": 713,
            "participants": self.people,
            "registrations": self.reg,
            "firstDay": str(self.rounds[0].day),
            "blockTime": int(self.now.timestamp()),
            "height": 2,
            "scores": observed_scores(self.rounds, certified, certified, self.now, set(certified)),
            "roundSeeds": seeds,
            "evaluations": cases,
            "comparison": self.compare(self.order),
            "leaderboard": standings(
                [self.row], self.miners, self.reg, self.now.date(), details=details
            ),
            "calculations": details,
        }
        snapshot = json.loads(json.dumps(d))
        self.assertEqual(verify(snapshot)["decisions"], 1)
        changed = deepcopy(snapshot)
        changed["comparison"]["decisions"][sid]["selected"] = 4
        with self.assertRaises(ValueError):
            verify(changed)
        snapshot["leaderboard"]["day-ahead"]["rows"][0]["weight"] = 1
        with self.assertRaises(ValueError):
            verify(snapshot)

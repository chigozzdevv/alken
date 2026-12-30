import unittest
from datetime import timedelta
from decimal import Decimal as D

from alken.rounds import for_market
from alken.scoring import ScenarioResult
from alken_api.private_history import _summary

from deploy.testnet.exposure import choose, evaluate, observations, priority


def scenario(day, slot=0, gain="5"):
    r = for_market(f"2026-12-{day}", "ieso", "day-ahead")
    s = {
        "day": str(r.day),
        "round": r.id,
        "market": "ieso",
        "template": "storage",
        "asset": {"power_mw": "1"},
        "id": f"{r.id}/ieso/{slot:02d}",
    }
    return ScenarioResult(s, r.commit_at, D(1), D(100), {"3": D(gain) + 1, "9": D(4)})


def decisions(rows, uids=(3,)):
    return {
        r.scenario["id"]: {
            "deadline": r.commit_time.timestamp(),
            "order": uids,
            "basis": {str(uid): {"days": 8, "sumDaily": "90", "worst": "10"} for uid in uids},
        }
        for r in rows
    }


class ExposureTest(unittest.TestCase):
    def test_missing_submission_does_not_change_the_choice(self):
        r = scenario(24)
        r.profits.pop("3")
        sid = r.scenario["id"]
        evidence = decisions([r], (3, 9))
        seen = {sid: r.commit_time.timestamp() + 100}
        picks = choose([r], evidence, seen, policy="current")
        self.assertEqual(picks[sid], "3")
        self.assertEqual(evaluate([r], picks)["change"], "0.00")
        self.assertEqual(evaluate([r], picks)["delivered"], 0)

    def test_same_deadline_reservations_and_alternative(self):
        a, b = scenario(24), scenario(24, 1)
        rows = [b, a]
        seen = {r.scenario["id"]: r.commit_time.timestamp() + 100 for r in rows}
        for policy in ("current", "graduated", "earned"):
            evidence = decisions(rows, (3, 9))
            picks = choose(rows, evidence, seen, policy=policy)
            self.assertEqual(list(picks.values()), ["3", "9"])
            fixed = choose(rows, evidence, seen, policy=policy, only="3")
            self.assertEqual(list(fixed.values()), ["3", None])

    def test_release_is_strict_and_adverse_days_suspend(self):
        rows = [scenario(24, gain="-1"), scenario(25, gain="-1"), scenario(26)]
        evidence = decisions(rows)
        seen = {r.scenario["id"]: r.commit_time.timestamp() + 100 for r in rows}
        picks = choose(rows, evidence, seen, policy="current")
        self.assertEqual(list(picks.values()), ["3", "3", None])
        seen[rows[0].scenario["id"]] = rows[1].commit_time.timestamp()
        picks = choose(rows, evidence, seen, policy="current")
        self.assertEqual(list(picks.values()), ["3", None, "3"])

    def test_only_prior_positive_evidence_earns_more_capacity(self):
        rows = [scenario(24), scenario(25), scenario(26)]
        seen = {r.scenario["id"]: r.commit_time.timestamp() + 100 for r in rows}
        seen[rows[1].scenario["id"]] = rows[2].commit_time.timestamp() + 1
        evidence = decisions(rows)
        for mode, expected in (("current", None), ("earned", "3")):
            self.assertEqual(
                choose(rows, evidence, seen, policy=mode)[rows[2].scenario["id"]], expected
            )
        rows[0].profits["3"] = D(1)
        self.assertIsNone(choose(rows, evidence, seen, policy="earned")[rows[2].scenario["id"]])

    def test_limit_and_worst_loss_are_both_enforced(self):
        basis = {"days": 7, "sumDaily": "20", "worst": "10"}
        history = {**_summary([], 100, True), "outstanding": 1}
        self.assertIsNone(priority(basis, history, "graduated", False))
        basis["sumDaily"] = "21"
        self.assertGreater(priority(basis, history, "graduated", False), 0)
        for update in ({"limit": 0}, {"adverse_days_last_three": 1}, {"outstanding": 3}):
            self.assertIsNone(priority(basis, {**history, **update}, "graduated", False))

    def test_archive_rejects_premature_and_changed_results(self):
        r = scenario(24)
        snapshot = r.commit_time + timedelta(days=2)
        case = {
            "id": r.scenario["id"],
            "seedBlock": 1,
            "result": {"profits": {"3": "6"}},
            "checkpoint": snapshot.isoformat(),
        }
        at = snapshot.timestamp()
        status = {
            "firstDay": "2026-12-16",
            "blockTime": at + 100,
            "updated": at + 200,
            "evaluations": [case],
        }
        prior = {**status, "blockTime": at, "updated": at + 5, "observedAt": at + 10}
        self.assertEqual(
            observations(status, [{**prior, "observedAt": at + 20}, prior]), {case["id"]: at + 10}
        )
        for update in (
            {"blockTime": at - 1},
            {"evaluations": [{**case, "result": {"profits": {"3": "7"}}}]},
        ):
            with self.assertRaises(ValueError):
                observations(status, [{**prior, **update}])

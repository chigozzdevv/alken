import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from alken.chain.evidence import digest
from alken.evaluation import _write_result
from alken.rounds import get
from alken.scoring import ScenarioResult

from deploy.testnet.dashboard import standings
from deploy.testnet.defences import duplicate_probe, report, stress
from deploy.testnet.runtime import NETUID, ROLES
from deploy.testnet.status import TESTNET_GENESIS
from deploy.testnet.value import matched, participants
from tests.test_testnet_value import snapshot


def exports():
    status = snapshot()
    for i, role in enumerate(ROLES, 1):
        if role == "forecast":
            continue
        status["participants"].append({"node": f"m{i}", "role": role, "uid": i + 1, "hotkey": role})
        status["registrations"][role] = status["registrations"]["a"]
    nodes, registered = participants(status)
    miners = {p["hotkey"]: p["uid"] for p in nodes.values()}
    keys = {str(uid): key for key, uid in miners.items()}
    genesis = TESTNET_GENESIS.removeprefix("0x")
    records, left = [], {}
    for r in matched(status, registered):
        s = r.scenario
        sid = s["id"]
        profits = {keys[uid]: profit for uid, profit in r.profits.items()}
        plans = {k: {"scenario": sid, "net_mw": ["0.000"] * s["intervals"]} for k in profits}
        records.append(replace(r, profits=profits, plans=plans))
        payload = _write_result(records[-1])
        checkpoint = get(s["round"]).checkpoint(s["template"])
        key = [
            genesis,
            NETUID,
            s["round"],
            s["market"],
            s["template"],
            int(checkpoint.timestamp()),
            sid,
        ]
        identity = f"{genesis}/{NETUID}/{digest(key)}"
        left[sid] = {
            **{k: payload[k] for k in ("profits", "plans", "baseline", "hindsight")},
            "digest": digest([identity, "b" * 64, payload]),
            "certificate": "b" * 64,
            "scenario": digest(s),
        }
    day = datetime.fromtimestamp(status["blockTime"], UTC).date()
    status["leaderboard"] = standings(records, miners, status["registrations"], day)
    return status, left, deepcopy(left)


def competition():
    first = date(2026, 12, 1)
    roles = {"forecast": "a", "clone": "b", "baseline": "c"}
    registered = dict.fromkeys(roles.values(), datetime(2026, 11, 1, tzinfo=UTC))
    rows = []
    for i in range(20):
        day = first + timedelta(days=i // 2)
        r = get(f"{day}/day-ahead-1")
        s = {
            "id": f"{r.id}/ieso/{i % 2}",
            "round": r.id,
            "market": "ieso",
            "product": "da",
            "source": "synthetic",
            "day": str(day),
            "template": "storage",
            "intervals": 1,
            "asset": {"power_mw": 1},
        }
        profit = Decimal(-15 if i == 0 else 8)
        profits = {"a": profit, "b": profit, "c": Decimal(6)}
        plans = {k: {"net_mw": ["1.000" if k == "c" else "0.000"]} for k in profits}
        rows.append(ScenarioResult(s, r.commit_at, Decimal(0), Decimal(10), profits, plans))
    return rows, roles, registered, day, r.mechanism


class Defences(unittest.TestCase):
    def test_require_agreement_on_records_digests_and_standings(self):
        status, left, right = exports()
        self.assertEqual(report(status, left, right)["matched"], 5)
        sid = next(iter(left))
        left[sid]["plans"]["a"]["net_mw"][0] = "1.000"
        for second in (right, deepcopy(left)):
            with self.assertRaisesRegex(ValueError, "Inconsistent public journal"):
                report(status, left, second)
        status["leaderboard"]["day-ahead"]["rows"][0]["weight"] = 1
        with self.assertRaisesRegex(ValueError, "standings"):
            report(status, right, deepcopy(right))

    def test_partial_clone_and_missed_round_are_replayed_without_mutating_the_journal(self):
        args = competition()
        previous = deepcopy(args)
        audit = stress(*args)
        self.assertEqual(args, previous)
        self.assertEqual(audit["forecast_and_clone"]["identical_plans"], 20)
        self.assertAlmostEqual(audit["forecast"]["weight"], 0.685**2 / (0.685**2 + 0.6**2) / 2)
        probes = audit["counterfactuals"]
        clone = probes["clone_using_baseline_every_third_round_when_available"]
        self.assertEqual((clone["identical_plans"], clone["units_after_cap"]), (14, 1))
        self.assertLess(clone["score"], audit["forecast"]["score"])
        self.assertEqual(clone["weight"], audit["forecast"]["weight"])
        failure = probes["forecast_missing_latest_round"]
        self.assertEqual((failure["valid"], failure["eligible"], failure["weight"]), (18, False, 0))
        skipped = probes["forecast_single_omissions_in_hindsight"]
        self.assertEqual(
            skipped, {"loss_exceeds_miss_penalty": 1, "improved_score": 1, "improved_weight": 1}
        )

    def test_exactly_one_percent_and_only_half_the_rounds_do_not_link(self):
        rows = competition()[0]
        for row in rows[:10]:
            row.plans["b"]["net_mw"] = ["0.020"]
        self.assertEqual(duplicate_probe(rows, "a", "b")["units_after_cap"], 2)
        rows[0].plans["b"]["net_mw"] = ["0.019"]
        self.assertEqual(duplicate_probe(rows, "a", "b")["units_after_cap"], 1)

import unittest
from copy import deepcopy
from datetime import UTC, datetime

from alken.rounds import as_day
from alken.scenarios import derive

from deploy.testnet.trial import campaign
from deploy.testnet.value import report


def snapshot():
    now = datetime(2026, 12, 17, tzinfo=UTC)
    rounds = campaign(as_day("2026-12-16"))
    seeds, cases = {}, []
    due = 0
    for r in rounds:
        if r.seed_at > now:
            continue
        seed = seeds.setdefault(r.seed_at.isoformat(), {"height": len(seeds) + 3, "hash": "a" * 64})
        for s in derive(r, seed["hash"]):
            checkpoint = r.checkpoint(s["template"])
            due += checkpoint <= now
            cases.append(
                {
                    **{k: s[k] for k in ("id", "currency", "asset", "template")},
                    "checkpoint": checkpoint.isoformat(),
                    "seedBlock": seed["height"],
                    "result": None,
                }
            )
    for index, profits in {
        0: {"3": "25"},
        1: {"3": "10"},
        6: {"3": "-100", "7": "21"},
        7: {"3": "11"},
        54: {"3": "6", "7": "10"},
    }.items():
        cases[index]["result"] = {
            "certificate": "b" * 64,
            "baseline": "10",
            "hindsight": "25",
            "profits": profits,
        }
    return {
        "netuid": 713,
        "firstDay": str(rounds[0].day),
        "blockTime": int(now.timestamp()),
        "height": 20,
        "participants": [
            {"node": "v1", "role": "validator", "hotkey": "v", "uid": 0},
            {"node": "m2", "role": "forecast", "hotkey": "a", "uid": 3, "permit": True},
            {"node": "m6", "role": "statistical", "hotkey": "b", "uid": 7},
            {"node": "m7", "role": "learned", "hotkey": "c", "uid": 8},
        ],
        "registrations": {
            "a": {"at": rounds[0].seed_at.isoformat()},
            "b": {"at": rounds[0].commit_at.isoformat()},
            "c": {"at": now.isoformat()},
        },
        "evaluations": cases,
        "roundSeeds": seeds,
        "scores": {"expected": 756, "due": due, "matched": 5, "markets": {"ieso": 3, "caiso": 2}},
    }


class BenchmarkEconomics(unittest.TestCase):
    def test_currency_totals_consistency_and_uncapped_downside(self):
        data = report(snapshot(), breakdown=True)
        self.assertEqual((data["matched"], data["due"]), (5, 32))
        self.assertEqual(set(data["miners"]), {"m2", "m6", "m7"})
        self.assertEqual(
            data["miners"]["m2"]["counts"],
            {"matched": 5, "submitted": 5, "paired": 5, "wins": 2, "ties": 1, "losses": 2},
        )
        rows = data["miners"]["m2"]["comparisons"]
        self.assertEqual(
            set(rows), {"CAD", "USD", "CAD/day-ahead/ieso/storage", "USD/day-ahead/caiso/storage"}
        )
        cad = rows["CAD"]
        self.assertEqual((cad["wins"], cad["ties"], cad["losses"]), (1, 1, 1))
        self.assertEqual((cad["positive_days"], cad["days"]), (1, 2))
        self.assertEqual((cad["change"], cad["change_without_best_day"]), ("11.00", "-4.00"))
        self.assertEqual(cad["median_change"], "0.00")
        usd = rows["USD"]
        self.assertEqual((usd["baseline"], usd["miner"]), ("20.00", "-89.00"))
        self.assertEqual((usd["change"], usd["worst_loss"]), ("-109.00", "110.00"))
        self.assertEqual(usd["median_change"], "-54.50")
        self.assertIsNone(usd["change_without_best_day"])

    def test_compare_only_shared_results_after_last_registration(self):
        status = snapshot()
        rows = report(status)["miners"]
        self.assertEqual(rows["m7"]["comparisons"], {})
        self.assertEqual(rows["m6"]["comparisons"]["CAD"]["matched"], 1)
        rows = report(status, ["m2", "m6"])["miners"]
        a, b = (r["comparisons"]["USD"] for r in rows.values())
        self.assertEqual((a["submitted"], b["submitted"]), (2, 1))
        self.assertEqual((a["paired"], b["paired"]), (1, 1))
        self.assertEqual((a["baseline"], b["baseline"]), ("10.00", "10.00"))
        self.assertEqual((a["change"], b["change"]), ("-110.00", "11.00"))
        status["evaluations"][6]["result"]["profits"].pop("7")
        row = report(status, ["m2", "m6"])["miners"]["m6"]["comparisons"]["USD"]
        self.assertEqual(row, {"matched": 2, "submitted": 0, "paired": 0})

    def test_reject_inconsistent_or_unmatched_evidence(self):
        status = snapshot()
        for mutate in (
            lambda s: s["evaluations"].append(s["evaluations"][0]),
            lambda s: s["participants"][2].update(hotkey="a"),
            lambda s: s["scores"].update(matched=4),
            lambda s: s["evaluations"][0].update(currency="USD"),
            lambda s: s["evaluations"][0]["result"].update(certificate=""),
            lambda s: s["evaluations"][0]["result"].update(profits={"3": "NaN"}),
            lambda s: s["evaluations"][0]["result"].update(profits={"3": "26"}),
            lambda s: s["evaluations"][0]["result"].update(profits={"7": "12"}),
            lambda s: s["evaluations"][0]["result"].update(profits={"0": "12"}),
            lambda s: s["evaluations"][-1].update(result=s["evaluations"][0]["result"]),
        ):
            modified = deepcopy(status)
            mutate(modified)
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                report(modified)
        for miners in (["v1"], ["m8"], ["m2", "m2"]):
            with self.subTest(miners=miners), self.assertRaises(ValueError):
                report(status, miners)

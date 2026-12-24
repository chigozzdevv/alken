import json
import tempfile
import unittest
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from alken.chain.signing import ReplayKey
from alken.rounds import as_day
from alken.scenarios import derive
from alken.scoring.performance import RANKING_RULE
from alken_api import CustomerService

from deploy.testnet.benchmark import archived_history
from deploy.testnet.benchmark import report as benchmark
from deploy.testnet.dashboard import archive
from deploy.testnet.trial import campaign
from deploy.testnet.value import report


def snapshot(now=None):
    now = now or datetime(2026, 12, 17, tzinfo=UTC)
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


def storage_history(day, hour=0):
    now = datetime(2026, 12, day, hour, tzinfo=UTC)
    data = snapshot(now)
    data.update(updated=int(now.timestamp()), height=day * 10 + hour)
    for p in data["participants"][1:]:
        old = p["hotkey"]
        p["hotkey"] = ReplayKey(fixture_seed=bytes([p["uid"]]) * 32).ss58_address
        data["registrations"][p["hotkey"]] = data["registrations"].pop(old)
        data["registrations"][p["hotkey"]]["at"] = "2026-12-14T01:00:00+00:00"
    count = 0
    for case in data["evaluations"]:
        case["result"] = None
        if (
            "/day-ahead-1/" in case["id"]
            and case["template"] == "storage"
            and datetime.fromisoformat(case["checkpoint"]) <= now
        ):
            count += 1
            case["result"] = {
                "certificate": "b" * 64,
                "baseline": "10",
                "hindsight": "25",
                "profits": {"3": "22", "7": "17"},
            }
    data["scores"].update(matched=count, markets={"ieso": count})
    return data


class ForwardBenchmark(unittest.TestCase):
    def test_registry_requires_a_fresh_check_strictly_before_commit(self):
        current = storage_history(23)
        cutoff = datetime(2026, 12, 22, 8, tzinfo=UTC)
        at = cutoff - timedelta(hours=2)
        group = "day-ahead", "ieso", "storage"
        entry = {
            "hotkey": current["participants"][1]["hotkey"],
            "eligible": True,
            "rule": RANKING_RULE,
            "score": "0.5",
            "metrics": dict(
                due=21,
                valid=21,
                valid_days=7,
                opportunities=21,
                gap="42",
                scale="100",
                net="21",
                missed_opportunity="0",
                last_day="2026-12-22",
                net_without_best_day="18",
                sum_daily_per_mw="7",
                without_best_day_per_mw="6",
                worst_loss_per_mw="0",
            ),
        }
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "registry.sqlite"
            service = CustomerService(path, clock=lambda: at)
            service.publish_ranking(*group, [entry], reference="first")
            miners = ["m2", "m6"]
            data = benchmark(current, miners, registry=path)["currencies"]["CAD"]
            self.assertEqual(data["no_prior_snapshot"], 24)
            at = cutoff - timedelta(seconds=1)
            service.publish_ranking(*group, [entry], reference="first")
            at = cutoff
            service.publish_ranking(*group, [], reference="next")
            original = path.read_bytes()
            data = benchmark(current, miners, registry=path)["currencies"]["CAD"]
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(data["no_prior_snapshot"], 21)
            self.assertEqual(data["multiple_qualified"], 0)
            self.assertEqual(data["with_qualifier"]["cases"], 3)
            self.assertEqual(data["balanced"]["selected"], {"m2": 3})
            self.assertEqual(data["with_qualifier"]["balanced_minus_fixed"]["m6"], "15.00")
            self.assertEqual(data["balanced_minus_fixed"]["m6"], "-132.00")
            with self.assertRaises(ValueError):
                benchmark(current, miners, [storage_history(22)], registry=path)

    def test_archive_only_adds_changed_evidence_and_uses_capture_time(self):
        earlier, current = storage_history(22, 7), storage_history(23)
        earlier["leaderboard"] = current["leaderboard"] = {"day-ahead": {}}
        commit = earlier["updated"] + 3600
        with tempfile.TemporaryDirectory() as folder, patch("time.time") as clock:
            root = Path(folder)
            clock.return_value = commit
            archive(root, earlier)
            clock.return_value += 60
            archive(root, {**earlier, "height": earlier["height"] + 1})
            clock.return_value = current["updated"]
            archive(root, current)
            self.assertEqual(len(list(root.rglob("*.json"))), 2)
            history = list(archived_history(root, current))
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["observedAt"], commit)
            cad = benchmark(current, ["m2", "m6"], history)["currencies"]["CAD"]
            self.assertEqual(cad["no_prior_snapshot"], 24)
            first = min(root.rglob("*.json"))
            first.write_text(json.dumps({**history[0], "observedAt": commit - 1}))
            with self.assertRaises(ValueError):
                list(archived_history(root, current))

    def test_archive_skips_incomplete_and_post_campaign_data_and_never_overwrites(self):
        earlier = storage_history(22)
        earlier["leaderboard"] = {"day-ahead": {}}
        with tempfile.TemporaryDirectory() as folder, patch("time.time") as clock:
            root = Path(folder)
            clock.return_value = earlier["updated"] + 14 * 86400
            archive(root, earlier)
            clock.return_value = earlier["updated"]
            archive(root, {**earlier, "registrations": {}})
            self.assertEqual(list(root.rglob("*.json")), [])
            archive(root, earlier)
            path = next(root.rglob("*.json"))
            contents = path.read_bytes()
            with self.assertRaises(ValueError):
                archive(root, {**earlier, "evaluations": []})
            self.assertEqual(path.read_bytes(), contents)

    def test_misses_stay_in_cohort_and_money_stays_in_currency(self):
        data = benchmark(snapshot(), ["m2", "m6"])
        self.assertEqual(data["cohort"], {"due": 26, "matched": 3})
        self.assertEqual(set(data["currencies"]), {"CAD", "USD"})
        usd = data["currencies"]["USD"]
        self.assertEqual(usd["best_fixed"], "m6")
        self.assertEqual(usd["fixed"]["m6"]["baseline_fallbacks"], 1)
        self.assertEqual(usd["fixed"]["m6"]["profit"], "31.00")
        self.assertEqual(usd["fixed"]["m2"]["worst_loss"], "110.00")
        self.assertEqual(usd["no_prior_snapshot"], 2)
        self.assertEqual(usd["balanced"]["selected"], {})
        self.assertEqual(usd["balanced_minus_best_fixed"], "-11.00")
        self.assertEqual(usd["best_standalone"], "m6")
        self.assertEqual(usd["balanced_minus_best_standalone"], "-11.00")
        case = snapshot()
        for item in case["evaluations"]:
            if result := item["result"]:
                for miner in result["profits"]:
                    result["profits"][miner] = "-500"
        usd = benchmark(case, ["m2", "m6"])["currencies"]["USD"]
        self.assertEqual(usd["best_standalone"], "baseline")
        self.assertEqual(usd["balanced_minus_best_standalone"], "0.00")

    def test_precommit_policy_ignores_target_outcome_and_fails_over_in_order(self):
        earlier = storage_history(22, 7)
        current = storage_history(23)
        targets = [
            c["result"]["profits"]
            for c in current["evaluations"]
            if c["result"] and c["id"].startswith("2026-12-23/")
        ]
        targets[0]["3"] = "-20"
        targets[1].pop("3")
        cad = benchmark(current, ["m2", "m6"], [earlier])["currencies"]["CAD"]
        self.assertEqual(cad["best_fixed"], "m2")
        self.assertEqual(cad["balanced"]["selected"], {"m2": 2, "m6": 1})
        self.assertEqual(cad["balanced"]["change"], "-11.00")
        self.assertEqual(cad["balanced_without_best_fixed"]["selected"], {"m6": 3})
        self.assertEqual(cad["balanced_without_best_fixed"]["change"], "21.00")
        self.assertEqual(cad["multiple_qualified"], 3)
        self.assertEqual(cad["with_qualifier"]["cases"], 3)
        earlier["updated"] += 3600
        cad = benchmark(current, ["m2", "m6"], [earlier])["currencies"]["CAD"]
        self.assertEqual(cad["no_prior_snapshot"], 24)

    def test_no_qualification_before_seven_days_or_across_campaigns(self):
        early, current = storage_history(21), storage_history(23)
        cad = benchmark(current, ["m2", "m6"], [early])["currencies"]["CAD"]
        self.assertEqual(cad["no_qualified_strategy"], 6)
        self.assertEqual(cad["balanced"]["baseline_fallbacks"], 24)
        early["participants"][1]["uid"] = 12
        with self.assertRaises(ValueError):
            benchmark(current, ["m2", "m6"], [early])

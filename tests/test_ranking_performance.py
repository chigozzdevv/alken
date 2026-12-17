import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

from alken.rounds import for_market
from alken.scoring import ScenarioResult, baseline, best, contribution, rank
from alken.scoring.performance import rated_mw
from alken.simulator import project, settle

GROUP = "caiso", "storage"
START = date(2026, 12, 1)


def result(offset, profits, *, gap=250, power=1, index=0):
    day = START + timedelta(days=offset)
    r = for_market(day, "caiso", "day-ahead")
    s = {
        "id": f"{r.id}/caiso/{index}",
        "round": r.id,
        "day": day.isoformat(),
        "template": "storage",
        "market": "caiso",
        "product": "da",
        "source": "synthetic",
        "asset": {"power_mw": power},
    }
    return ScenarioResult(s, r.commit_at, D(1000), D(1000 + gap), profits)


def window(records, **extra):
    registered = dict.fromkeys(("a", "b"), datetime(2026, 11, 1, tzinfo=UTC))
    return rank(
        records, {**registered, **extra}, as_of="2026-12-14", mechanism="day-ahead", owner="owner"
    )


class RankingPerformanceTests(unittest.TestCase):
    def test_zero_gap_miss_reduces_weight_at_the_reliability_threshold(self):
        records = [result(i, {"a": 1100, "b": 1100}) for i in range(10)]
        records.extend(result(i, {"a": 1000, "b": 1000}, gap=0, index=1) for i in range(9))
        records.append(result(9, {"b": 1000}, gap=0, index=1))
        ranked = window(records)
        self.assertEqual(ranked["scores"], {"a": D("0.4"), "b": D("0.4")})
        self.assertEqual(ranked["eligible"], {"a", "b"})
        self.assertEqual(ranked["reliability"]["a"], {"valid": 19, "due": 20, "factor": D(".95")})
        self.assertEqual(ranked["reliability"]["b"], {"valid": 20, "due": 20, "factor": 1})
        weights = ranked["weights"]
        self.assertEqual(weights["a"] * 20, weights["b"] * 19)
        self.assertEqual(weights["a"] + weights["b"], 1)

    def test_missing_an_unscored_market_can_remove_a_positive_score_from_rewards(self):
        records = [result(i, {"a": 1200}) for i in range(10)]
        missed = result(10, {}, gap=0)
        missed.scenario.update(market="miso", source="customer", id="customer-miso")
        ranked = window([*records, missed])
        self.assertEqual(ranked["scores"]["a"], D("0.8"))
        self.assertEqual(ranked["reliability"]["a"]["due"], 11)
        self.assertEqual(ranked["reliability"]["a"]["valid"], 10)
        self.assertNotIn(("miso", "storage"), ranked["pairs"]["a"])
        self.assertEqual(ranked["eligible"], set())
        self.assertEqual(ranked["weights"], {"a": 0, "b": 0, "owner": 1})

    def test_only_due_public_cases_in_the_current_mechanism_affect_reliability(self):
        records = [result(i, {"a": 1000}) for i in range(10)]
        private = result(10, {})
        private.scenario.update(source="private")
        rt = result(11, {})
        rt.scenario.update(product="rt")
        ranked = window(
            [result(-1, {}), *records, private, rt, result(14, {})],
            new=records[-1].commit_time,
            late=records[8].commit_time,
        )
        self.assertEqual(ranked["reliability"]["a"], {"valid": 10, "due": 10, "factor": 1})
        self.assertEqual(ranked["reliability"]["new"], {"valid": 0, "due": 0, "factor": None})
        self.assertEqual(ranked["reliability"]["late"], {"valid": 0, "due": 1, "factor": 0})
        self.assertEqual(ranked["reliability"]["b"], {"valid": 0, "due": 10, "factor": 0})
        self.assertEqual(ranked["eligible"], {"a"})
        self.assertEqual(ranked["weights"]["owner"], 1)

    def test_duplicate_group_shares_the_best_reliability_adjusted_weight(self):
        records = []
        for i in range(20):
            profits = {"a": 1100, "b": 1100, "other": 1100}
            if i == 19:
                profits = {"b": 1000, "other": 1000}
            r = result(i // 2, profits, gap=0 if i == 19 else 250, index=i % 2)
            r.scenario["intervals"] = 1
            plans = {k: {"net_mw": ["0.500" if k == "other" else "1.000"]} for k in profits}
            records.append(replace(r, plans=plans))
        ranked = window(records, other=datetime(2026, 11, 1, tzinfo=UTC))
        self.assertEqual(ranked["weights"], {"a": D(".25"), "b": D(".25"), "other": D(".5")})

    def test_repeating_factors_normalize_identically_across_registration_orders(self):
        profits = {"a": 1120, "b": 1140, "c": 1160}
        records = [result(i // 2, profits, gap=200, index=i % 2) for i in range(21)]
        records.append(result(10, {}, gap=0, index=1))

        def weights(keys):
            registrations = dict.fromkeys(keys, datetime(2026, 11, 1, tzinfo=UTC))
            return rank(
                records, registrations, as_of="2026-12-14", mechanism="day-ahead", owner="owner"
            )["weights"]

        self.assertEqual(weights(profits), weights(reversed(profits)))

    def test_tiny_positive_gaps_do_not_break_loss_accounting(self):
        records = [
            replace(result(i, {"a": -1}), baseline=D(0), hindsight=D("1e-50")) for i in range(10)
        ]
        ranked = window(records)
        self.assertEqual(ranked["scores"]["a"], D("-1e50"))
        self.assertEqual(ranked["weights"]["owner"], 1)

    def test_uncapped_cashflows_can_reverse_the_winner(self):
        self.assertEqual(contribution(700, 1000, 1250), -300)
        self.assertEqual(contribution(-4000, 1000, 1250), -5000)
        records = [result(i, {"a": 1200, "b": 1100}) for i in range(9)]
        records.append(result(9, {"a": -4000, "b": 1100}))
        ranked = window(records)
        self.assertEqual(ranked["scores"], {"a": D("-1.28"), "b": D("0.4")})
        self.assertEqual(ranked["weights"], {"a": 0, "b": 1})
        self.assertEqual(ranked["metrics"]["a"][GROUP]["net"], -3200)

    def test_actual_feasible_battery_plans_with_a_price_spike(self):
        records = []
        for i in range(10):
            original = result(i, {})
            s = original.scenario
            s.update(intervals=24, interval_minutes=60)
            s["asset"].update(
                energy_mwh="0.9",
                round_trip_efficiency="0.81",
                wear_cost_per_mwh=1,
                start_energy_mwh=0,
            )
            prices = [100 if i == 9 else 0, 0] + [10] * 22
            plans = {
                key: project(s, {"net_mw": actions + ["0.000"] * 21})
                for key, actions in {
                    "a": ["-1.000", "0.000", "0.810"],
                    "b": ["0.000", "-0.500", "0.405"],
                }.items()
            }
            low = settle(s, baseline(s, list(range(24, 0, -1))), prices)["profit"]
            high = settle(s, best(s, prices), prices)["profit"]
            profits = {key: settle(s, p, prices)["profit"] for key, p in plans.items()}
            records.append(ScenarioResult(s, original.commit_time, low, high, profits, plans))
        ranked = window(records)
        history = ranked["metrics"]["a"][GROUP]
        self.assertEqual(history["net"], D("-27.10"))
        self.assertEqual(history["worst_loss_per_mw"], D("92.71"))
        self.assertEqual(ranked["scores"], {"a": D("-0.371742"), "b": D("0.5")})
        self.assertEqual(ranked["weights"], {"a": 0, "b": 1})

    def test_zero_opportunity_losses_count_but_do_not_create_opportunities(self):
        records = [result(i, {"a": 1100}) for i in range(9)]
        records.append(result(9, {"a": 500}, gap=0))
        self.assertEqual(window(records)["pairs"]["a"], {})
        records.append(result(10, {}))
        ranked = window(records, late=records[8].commit_time)
        history = ranked["metrics"]["a"][GROUP]
        self.assertEqual((history["due"], history["valid"], history["valid_days"]), (11, 10, 10))
        self.assertEqual(history["net"], 400)
        self.assertEqual(history["missed_opportunity"], 250)
        self.assertEqual(ranked["pairs"]["a"][GROUP], D("0.06"))
        self.assertEqual(ranked["metrics"]["late"][GROUP]["due"], 2)
        self.assertEqual(ranked["metrics"]["b"][GROUP]["net"], 0)
        self.assertEqual(ranked["pairs"]["b"][GROUP], -1)

    def test_daily_per_mw_averages_do_not_overweight_a_busy_day(self):
        records = [
            result(0, {"a": 1200}, power=20),
            result(0, {"a": 900}, power=5, index=1),
            result(1, {"a": 1100}, power=10),
            result(2, {"a": 1020}, power=1),
        ]
        history = window(records)["metrics"]["a"][GROUP]
        self.assertEqual(history["sum_daily_per_mw"], 25)
        self.assertEqual(history["without_best_day_per_mw"], 5)
        self.assertEqual(history["net_without_best_day"], 120)
        self.assertEqual(history["worst_loss_per_mw"], 20)
        self.assertEqual(history["valid_days"], 3)
        self.assertEqual(history["last_day"], "2026-12-03")

    def test_rating_uses_each_asset_family(self):
        for template, field in (
            ("storage", "power_mw"),
            ("producer", "capacity_mw"),
            ("consumer", "max_mw"),
        ):
            self.assertEqual(rated_mw({"template": template, "asset": {field: "12.5"}}), D("12.5"))
            with self.assertRaises(ValueError):
                rated_mw({"template": template, "asset": {field: 0}})

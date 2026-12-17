"""Specification regressions for dispatch, settlement, optimality and incentives."""

import itertools
import unittest
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from time import monotonic

from alken.scoring import (
    ScenarioResult,
    baseline,
    best,
    contribution,
    map_intervals,
    rank,
    ranking_plan,
)
from alken.scoring.battery_dp import _earlier_storage, battery_benchmark
from alken.scoring.exact import _fixed_terminal_upper, certify
from alken.scoring.window import _duplicate_distance
from alken.simulator import available_generation, project, settle
from alken.simulator.model import asset_model


def scenario(template="storage", count=3, **changes):
    battery = {
        "power_mw": 20,
        "energy_mwh": 40,
        "round_trip_efficiency": "0.86",
        "wear_cost_per_mwh": 4,
        "start_energy_mwh": 20,
    }
    assets = {
        "storage": battery,
        "producer": {
            "battery": battery,
            "capacity_mw": 25,
            "connection_mw": 10,
            "grid_charging": False,
            "production_credit_per_mwh": 2,
            "plant": "solar",
            "generation_region": "test",
        },
        "consumer": {
            "min_mw": 0,
            "max_mw": 20,
            "ramp_mw_per_hour": 4,
            "value_per_mwh": 30,
            "min_energy_mwh": 5,
            "start_load_mw": 5,
            "profile": "factory",
        },
    }
    return dict(
        id="test",
        intervals=count,
        interval_minutes=60,
        template=template,
        market="ercot",
        source="synthetic",
        asset=assets[template],
        **changes,
    )


class DispatchTests(unittest.TestCase):
    def test_texas_storage_example(self):
        prices = [28, 24, 21, 18, 19, 21, 23, 24, 23, 22, 19, 14]
        prices += [8, 5, 9, 20, 40, 90, 140, 160, 85, 55, 40, 32]
        case = scenario(count=len(prices))
        case["asset"].update(start_energy_mwh=0, end_energy_mwh=0, wear_cost_per_mwh=5)
        plan = best(case, prices)
        actions = {hour: mw for hour, mw in enumerate(plan["net_mw"]) if D(mw)}
        self.assertEqual(
            actions,
            {
                3: "-0.018",
                7: "0.015",
                12: "-20.000",
                13: "-20.000",
                14: "-3.132",
                18: "17.094",
                19: "20.000",
            },
        )
        self.assertEqual(settle(case, plan, prices)["profit"], D("5119.463"))

    def test_repeated_price_exchange_preserves_canonical_schedule_and_capacity(self):
        # Enumerate all feasible allocations of identical-price charge ticks.
        # The cut may transfer a tick earlier only when the intervening battery
        # inventory has room. Fixed discharges can free room later in the day.
        for capacity, terminal in itertools.product(range(1, 5), range(3)):
            lower, upper = [-2, 1, -2, -2], [0, 1, 0, 0]
            feasible = []
            for q in itertools.product(*(range(x, y + 1) for x, y in zip(lower, upper))):
                states = [0]
                for action in q:
                    states.append(states[-1] - action)
                if min(states) >= 0 and max(states) <= capacity and states[-1] == terminal:
                    feasible.append((q, states))
            if not feasible:
                continue
            q, states = min(feasible)
            dom = (
                lower,
                upper,
                [0, 0, 0, 0, terminal],
                [0, min(2, capacity), capacity, capacity, terminal],
            )
            qlo, qhi, slo, shi = _earlier_storage(
                dom, [1, 2, 1, 1], 1, 1, capacity, monotonic() + 5
            )
            self.assertTrue(all(lo <= x <= hi for lo, x, hi in zip(qlo, q, qhi)))
            self.assertTrue(all(lo <= x <= hi for lo, x, hi in zip(slo, states, shi)))

    def test_flexible_load_matches_canonical_proof(self):
        for ramp, requirement in itertools.product((".0005", ".001", ".0025"), (0, ".004")):
            s = scenario("consumer", 5)
            s["asset"].update(
                max_mw=".004",
                min_mw=0,
                start_load_mw=".002",
                min_energy_mwh=requirement,
                ramp_mw_per_hour=ramp,
            )
            for prices in ([30] * 5, [0, 20, 30, 40, 60], [60, 5, 50, 5, 60], [-3, 50, 50, 30, -4]):
                plan = best(s, prices, lexicographic=True)
                profit = settle(s, plan, prices)["profit"]
                certify(s, asset_model(s), prices, None, D(60), plan, profit, True, monotonic() + 5)

    def test_integer_lattice_matches_independent_canonical_proof(self):
        # The verifier separately models each renewable share, including ties
        # from generation clipping, free production and hours with no sun.
        for template, grid, prices in (
            ("storage", True, [-7, 10, 3, -9, 1]),
            ("storage", True, [0] * 5),
            ("storage", True, [D("122.59999999999999"), D("122.59999999999999"), 3, 2, 5]),
            ("storage", True, [3, 0, 0, 4, 4]),
            ("producer", True, [-7, 10, 3, -9, 1]),
            ("producer", False, [0, 2, 3, 0, 1]),
        ):
            with self.subTest(template=template, grid=grid, prices=prices):
                s = scenario(template, len(prices))
                battery = s["asset"] if template == "storage" else s["asset"]["battery"]
                battery.update(
                    power_mw=".003",
                    energy_mwh=".006",
                    start_energy_mwh=".003",
                    round_trip_efficiency=".75",
                    wear_cost_per_mwh="0",
                )
                generation = None
                if template == "producer":
                    s["asset"].update(
                        connection_mw=".0032",
                        capacity_mw=".005",
                        production_credit_per_mwh=0,
                        grid_charging=grid,
                    )
                    generation = [D(v) for v in (".00412345", "0", ".002", ".005", ".00333")]
                asset = asset_model(s)
                deadline = monotonic() + 10
                plan, profit = battery_benchmark(s, asset, prices, generation, D(60), deadline)
                replay = settle(s, plan, prices, generation)["profit"]
                certify(s, asset, prices, generation, D(60), plan, replay, True, deadline)
                self.assertAlmostEqual(float(profit), float(replay), places=14)

    def test_full_day_battery_baseline_keeps_earliest_tied_actions(self):
        s = scenario("storage", 48)
        s["asset"].update(
            power_mw=".002",
            energy_mwh=".004",
            start_energy_mwh=".002",
            round_trip_efficiency=1,
            wear_cost_per_mwh=0,
        )
        plan = baseline(s, [0] * 48)
        self.assertEqual(plan["net_mw"], ["-0.002"] + ["0.000"] * 47)

    def test_delivery_is_exactly_what_is_replayed(self):
        s = scenario()
        proposal = {"net_mw": ["-20.000", "-20.000", "-20.000"]}
        plan = project(s, proposal)
        self.assertEqual(plan["net_mw"], ["-20.000", "-1.566", "0.000"])
        self.assertEqual(settle(s, plan, [5, 6, 7])["actions"]["net_mw"], plan["net_mw"])
        with self.assertRaises(ValueError):
            settle(s, proposal, [5, 6, 7])
        for bad in (["NaN", "0.000", "0.000"], ["0.00"] * 3, [0.0] * 3, ["1.000"]):
            with self.assertRaises(ValueError):
                project(s, {"net_mw": bad})

    def test_exact_certificate_rejects_suboptimal_and_noncanonical_proposals(self):
        case = scenario(count=2)
        idle = project(case, {"net_mw": ["0.000", "0.000"]})
        with self.assertRaisesRegex(ValueError, "superior"):
            certify(case, asset_model(case), [0, 100], None, D(60), idle, 0, False, monotonic() + 5)
        flat = scenario("consumer", count=2)
        flat["asset"].update(value_per_mwh=20, min_energy_mwh=0, min_mw=0, start_load_mw=0)
        tie = project(flat, {"load_mw": ["1.000", "0.000"]})
        with self.assertRaisesRegex(ValueError, "earlier"):
            certify(flat, asset_model(flat), [20, 20], None, D(60), tie, 0, True, monotonic() + 5)

    def test_integer_inventory_bound_matches_exhaustive_fixed_terminal_plans(self):
        case = scenario(count=4)
        case["asset"].update(
            power_mw="0.003",
            energy_mwh="0.006",
            wear_cost_per_mwh=1,
            start_energy_mwh="0.002",
            end_energy_mwh="0.002",
        )
        prices = [-2, 0, 6, 4]
        for efficiency in ("1", "0.25", "0.64"):
            case["asset"]["round_trip_efficiency"] = efficiency
            model = asset_model(case)
            bound = _fixed_terminal_upper(model, prices, D(60), monotonic() + 10)
            best_cash = 0
            for actions in itertools.product(range(-3, 4), repeat=4):
                state = model.start * model.scale
                cash = 0
                for action, price in zip(actions, prices, strict=True):
                    value = D(action) / 1000
                    low, high = model.bounds(state, D(60))
                    if not low <= value <= high:
                        break
                    cash += action * price - max(action, 0)
                    state = model.advance(state, value, D(60))
                else:
                    if state == model.start * model.scale:
                        best_cash = max(best_cash, cash)
            self.assertEqual(bound, best_cash)
            plan = best(case, prices)
            self.assertEqual(settle(case, plan, prices)["profit"], D(best_cash) / 1000)

    def test_producer_is_conditional_on_observed_output(self):
        s = scenario("producer")
        plan = project(
            s, {"output_share": ["1.000"] * 3, "battery_mw": ["-20.000", "20.000", "0.000"]}
        )
        gen = available_generation(s, [0, 100, 50], [100])
        result = settle(s, plan, [0, 5, 10], gen)
        self.assertEqual(result["actions"]["battery_mw"], ["0.000", "10.000", "0.000"])
        self.assertEqual(result["actions"]["generation_mw"], [0, 0, 10])
        self.assertEqual(result["actions"]["export_mw"], [0, 10, 10])
        self.assertEqual(result["production_credit"], 20)
        with self.assertRaises(ValueError):
            settle(s, plan, [0, 5, 10])

    def test_consumer_shortfall_and_ramp(self):
        s = scenario("consumer")
        plan = project(s, {"load_mw": ["0.000"] * 3})
        self.assertEqual(plan["load_mw"], ["1.000", "0.000", "0.000"])
        self.assertEqual(settle(s, plan, [0, 35, 10])["shortfall_cost"], 20)
        s["source"] = "private"
        with self.assertRaises(ValueError):
            project(s, {"load_mw": ["0.000"] * 3})

    def test_gb_residual_cashflow_and_unknown_position(self):
        s = scenario(count=1)
        s.update(market="gb", source="private", interval_minutes=30)
        plan = project(s, {"net_mw": ["10.000"]})
        zero = settle(s, plan, [80])
        self.assertEqual(zero["imbalance_cashflow"], 400)
        contracted = settle(s, plan, [80], contracted_mwh=[5], contract_prices=[50])
        self.assertEqual(contracted["imbalance_cashflow"], 0)
        self.assertEqual(contracted["energy_cashflow"], 250)
        partial = settle(s, plan, [80], contracted_mwh=[4])
        self.assertEqual(partial["imbalance_cashflow"], 80)
        self.assertIsNone(partial["profit"])

    def test_known_answers_agree_with_exhaustive_search(self):
        for template in ("storage", "consumer", "producer"):
            s = scenario(template, 2)
            if template == "consumer":
                s["asset"].update(
                    max_mw=".002",
                    min_mw=0,
                    start_load_mw=".001",
                    min_energy_mwh=".002",
                    ramp_mw_per_hour=".001",
                    value_per_mwh=4,
                )
                choices = [
                    {"load_mw": list(q)}
                    for q in itertools.product(["0.000", "0.001", "0.002"], repeat=2)
                ]
                generation = None
            else:
                b = s["asset"] if template == "storage" else s["asset"]["battery"]
                b.update(
                    power_mw=".001",
                    energy_mwh=".003",
                    start_energy_mwh=".001",
                    round_trip_efficiency=1,
                    wear_cost_per_mwh=".1",
                )
                signed = itertools.product(["-0.001", "0.000", "0.001"], repeat=2)
                if template == "storage":
                    choices = [{"net_mw": list(q)} for q in signed]
                    generation = None
                else:
                    s["asset"].update(
                        connection_mw=".001", capacity_mw=".002", production_credit_per_mwh=2
                    )
                    generation = [D(".002"), D(".002")]
                    choices = [
                        {"output_share": ["0.000", "1.000"], "battery_mw": list(q)} for q in signed
                    ]
                    # At both prices the retained optimum is a boundary/connection or enough
                    # to charge the battery. The half-share supplies exactly the connection.
                    choices = [
                        {"output_share": list(u), "battery_mw": a["battery_mw"]}
                        for a in choices
                        for u in itertools.product(["0.000", "0.500", "1.000"], repeat=2)
                    ]
            for prices in ([-8, 10], [4, 2], [-30, -20], [0, 0]):
                with self.subTest(template=template, prices=prices):
                    optimal = max(
                        settle(s, project(s, p), prices, generation)["profit"] for p in choices
                    )
                    actual = settle(s, best(s, prices, generation), prices, generation)["profit"]
                    self.assertEqual(optimal, actual)

    def test_lexicographic_baseline_and_dst(self):
        s = scenario("storage", 2)
        s["asset"].update(round_trip_efficiency=1, wear_cost_per_mwh=0)
        self.assertEqual(baseline(s, [0, 0])["net_mw"], ["-20.000", "0.000"])
        spring = map_intervals(
            "2026-03-08T06:00:00Z", "2026-03-09T05:00:00Z", 23, 24, 60, "America/Chicago"
        )
        fall = map_intervals(
            "2026-10-31T05:00:00Z", "2026-11-01T05:00:00Z", 24, 25, 60, "America/Chicago"
        )
        self.assertEqual(spring[:5], [0, 1, 2, 2, 3])
        self.assertEqual(fall[:5], [0, 1, 1, 2, 3])


class RewardTests(unittest.TestCase):
    def test_absence_vs_idle_and_zero_gap(self):
        self.assertEqual(contribution(0, -100, 50), 100)
        self.assertEqual(contribution(None, -100, 50), -150)
        self.assertEqual(contribution(-999, -100, 50), -899)
        self.assertEqual(contribution(None, 0, 0), 0)
        with self.assertRaises(ValueError):
            contribution(20, 0, 10)
        with self.assertRaises(ValueError):
            contribution(D("10.00000001"), 0, 10)

    def test_duplicate_producers_compare_physical_battery_and_retained_generation(self):
        case = scenario("producer", count=2)

        def policy(shares, requests):
            plan = project(case, {"output_share": shares, "battery_mw": requests})
            result = settle(case, plan, [0, 10], [0, 20])
            return ranking_plan(case, plan, result)

        neutral = ["0.000", "0.000"]
        plans = {
            "base": policy(["0.000", "0.500"], neutral),
            "equivalent": policy(["1.000", "1.000"], ["-20.000", "0.000"]),
            "curtailed": policy(["0.000", "0.000"], neutral),
            "charging": policy(["1.000", "0.500"], ["0.000", "-5.000"]),
        }
        # No solar at the first step; connection-limited generation in the
        # second. Both requests differ but the two plants ran identically.
        self.assertNotEqual(plans["base"]["output_share"], plans["equivalent"]["output_share"])
        r = ScenarioResult(case, datetime.now(UTC), 0, 100, {}, plans)
        self.assertEqual(_duplicate_distance(r, "base", "equivalent"), 0)
        self.assertEqual(_duplicate_distance(r, "base", "curtailed"), D("0.2"))
        self.assertEqual(_duplicate_distance(r, "base", "charging"), D("0.0625"))

    def test_registrations_products_duplicates_and_window(self):
        start = date(2026, 1, 1)
        reg = {
            key: datetime(2025, 12, 31, tzinfo=UTC) for key in ("a", "b", "late", "missing", "rt")
        }
        reg["late"] = datetime(2026, 1, 5, tzinfo=UTC)
        journal = []
        for i in range(12):
            day = (start + timedelta(days=i)).isoformat()
            for prod in ("da", "rt"):
                s = scenario(count=1, day=day, product=prod, round=f"{day}/{prod}")
                s["id"] = s["round"] + "/0"
                profits = {"a": 80, "b": 80, "late": 100} if prod == "da" else {"rt": 100}
                plans = {k: {"net_mw": ["1.000"]} for k in profits}
                journal.append(
                    ScenarioResult(
                        s, datetime.fromisoformat(day).replace(tzinfo=UTC), 0, 100, profits, plans
                    )
                )
        res = rank(journal, reg, as_of="2026-01-12", mechanism="day-ahead", owner="owner")
        self.assertEqual(res["scores"]["missing"], -1)
        self.assertEqual(
            res["weights"], {"a": D(".5"), "b": D(".5"), "late": 0, "missing": 0, "rt": 0}
        )
        self.assertEqual(res["eligible"], {"a", "b"})
        self.assertEqual(
            rank(journal, reg, as_of="2026-01-12", mechanism="real-time", owner="owner")["weights"][
                "rt"
            ],
            1,
        )
        res = rank(journal, reg, as_of="2026-02-01", mechanism="day-ahead", owner="owner")
        self.assertEqual(res["weights"]["owner"], 1)

import unittest
from decimal import Decimal as D
from itertools import product

import numpy as np
from alken.dispatch_risk import protect
from alken.scenarios import validate_customer_constraints
from alken.scoring import baseline, best
from alken.scoring.optimizer import private_candidate
from alken.simulator import project, settle
from alken.strategies.dispatch import schedule


def consumer(**changes):
    return {
        "id": "load",
        "template": "consumer",
        "source": "private",
        "market": "caiso",
        "intervals": 4,
        "interval_minutes": 60,
        "target_energy_mwh": 6,
        "asset": {
            "profile": "data-center",
            "min_mw": 1,
            "max_mw": 2,
            "start_load_mw": 2,
            "ramp_mw_per_hour": 1,
            "value_per_mwh": 1000,
            "min_energy_mwh": 5,
            **changes,
        },
    }


class FixedLoadTests(unittest.TestCase):
    def test_fixed_demand_shifts_energy_even_when_extra_usage_is_valuable(self):
        s = consumer()
        prices = [45, -5, -3, 50]
        ref = private_candidate(s, [20, 60, 50, 10])
        for plan in (private_candidate(s, prices), best(s, prices), baseline(s, prices)):
            self.assertEqual(plan["load_mw"], ["1.000", "2.000", "2.000", "1.000"])
            result = settle(s, plan, prices)
            before = settle(s, ref, prices)
            for field in ("profit", "energy_cashflow"):
                self.assertEqual(result[field] - before[field], 103)
        del s["target_energy_mwh"]
        for method in (best, private_candidate):
            self.assertEqual(method(s, prices)["load_mw"], ["2.000"] * 4)

    def test_check_projected_energy_at_proposal_and_settlement(self):
        s = consumer()
        for load in ("1.250", "1.501", "1.499", "2.000"):
            proposal = {"load_mw": [load] * 4}
            with self.subTest(load=load), self.assertRaisesRegex(ValueError, "exactly"):
                project(s, proposal)
            with self.assertRaisesRegex(ValueError, "exactly"):
                settle(s, proposal, [10] * 4)
        for source in ("customer", "synthetic"):
            with self.assertRaisesRegex(ValueError, "private"):
                best(dict(s, source=source), [1] * 4)

    def test_reachability_includes_first_interval_grid_and_total(self):
        s = consumer()
        for invalid in (0, -1, 4, "5.0001", 9, "NaN", True):
            with self.subTest(target=invalid), self.assertRaises(ValueError):
                validate_customer_constraints(dict(s, target_energy_mwh=invalid))
        with self.assertRaisesRegex(ValueError, "unreachable"):
            validate_customer_constraints(consumer(ramp_mw_per_hour="0.01"))
        frozen = consumer(start_load_mw="1.5005", ramp_mw_per_hour="0.0006")
        validate_customer_constraints(frozen)
        with self.assertRaisesRegex(ValueError, "unreachable"):
            validate_customer_constraints(dict(frozen, target_energy_mwh="6.001"))

    def test_integer_optimum_against_exhaustive_ramped_schedules(self):
        s = consumer(
            max_mw="1.003", start_load_mw="1.001", ramp_mw_per_hour="0.001", min_energy_mwh=4
        )
        prices = [6, 20, -6, 2]
        paths = [
            row
            for row in product(range(4), repeat=4)
            if all(abs(a - b) <= 1 for a, b in zip((1, *row[:-1]), row, strict=True))
        ]

        def cost(row):
            return sum(q * p for q, p in zip(row, prices, strict=True))

        for total in sorted({sum(path) for path in paths}):
            s["target_energy_mwh"] = str(4 + D(total) / 1000)
            valid = [row for row in paths if sum(row) == total]
            optimum = min(map(cost, valid))
            for method in (best, private_candidate):
                plan = method(s, prices)
                ticks = tuple(int(D(x) * 1000) - 1000 for x in plan["load_mw"])
                self.assertIn(ticks, valid)
                self.assertEqual(cost(ticks), optimum)

    def test_five_minute_planners_and_risk_controls_preserve_the_target(self):
        s = dict(
            consumer(min_energy_mwh=0), intervals=288, interval_minutes=5, target_energy_mwh=36
        )
        prices = np.array([80] * 144 + [-10] * 144)
        plan = schedule(s, prices, None)
        self.assertEqual(protect(s, plan, None), plan)
        self.assertEqual(sum(map(D, plan["load_mw"])), 36 * 12)
        self.assertLess(sum(map(D, plan["load_mw"][:144])), 18 * 12)

    def test_historical_prices_align_before_scheduling_a_shorter_day(self):
        s = dict(consumer(), start="2026-03-08T08:00:00Z", intervals=23, target_energy_mwh=32)
        plan = baseline(
            s,
            list(range(24)),
            historical_start="2026-03-07T08:00:00Z",
            timezone="America/Los_Angeles",
        )
        self.assertEqual(plan["load_mw"], ["2.000"] * 9 + ["1.000"] * 14)

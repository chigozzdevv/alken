"""Exact battery domain and sliding-window regressions."""

import unittest
from decimal import Decimal as D
from fractions import Fraction as F
from itertools import product
from random import Random
from time import monotonic

import numpy as np
from alken.scoring.battery_dp import (
    _UNREACHABLE,
    Period,
    _advance,
    _exchange_proof,
    _propagate,
    battery_benchmark,
)
from alken.scoring.producer_bounds import discharge_bound
from alken.scoring.storage_bounds import exchange_bounds, inventory_bounds
from alken.simulator.model import asset_model


class StorageBounds(unittest.TestCase):
    def test_two_way_exchange_proofs_match_exhaustive_physical_plans(self):
        rng = Random(1229)
        for storage in (True, False):
            for _ in range(140):
                a, b = rng.choice(((1, 2), (2, 3), (3, 4)))
                price = F(rng.choice((-5, 0, 1)))
                output = F(0) if storage else F(rng.choice((2, 3, 5)), 2)
                periods = []
                for i in range(4):
                    p = price if i < 2 else F(rng.randrange(-3, 4))
                    periods.append(Period(p, F(1), output, F(6), p + 6, True, (-2, 0, 2)))
                lo, hi = (
                    [-2, -2, -rng.randrange(3), -rng.randrange(3)],
                    [1, 2, rng.randrange(3), rng.randrange(3)],
                )
                lower = [0] + [-rng.randrange(8) for _ in periods]
                upper = [0] + [rng.randrange(8) for _ in periods]
                sale, purchase = F(rng.randrange(4)), F(-rng.randrange(4))
                feasible = []
                for plan in product(
                    *(range(start, end + 1) for start, end in zip(lo, hi, strict=True))
                ):
                    state = 0
                    for i, q in enumerate(plan, 1):
                        state -= q * (a if q < 0 else b)
                        if not lower[i] <= state <= upper[i]:
                            break
                    else:
                        value = sum(p.cash(q) for p, q in zip(periods, plan, strict=True))
                        value += min(sale * state, purchase * state)
                        feasible.append(
                            (-value, [(p.share(q), q) for p, q in zip(periods, plan, strict=True)])
                        )
                result = _exchange_proof(
                    periods, a, b, sale, purchase, (lo, hi, lower, upper), monotonic() + 3, storage
                )
                actions, shares, value = result
                self.assertEqual((-value, list(zip(shares, actions, strict=True))), min(feasible))

    def test_negative_prices_cannot_pay_for_simultaneous_charge_and_discharge(self):
        p = Period(F(-10), F(0), F(0), F(2), F(-10), True, (-2, 0, 2))
        box = ([-2] * 2, [1] * 2, [0] * 3, [0] * 3)
        result = _exchange_proof([p, p], 1, 2, F(0), F(0), box, monotonic() + 3, True)
        self.assertEqual(result, ([0, 0], [0, 0], F(0)))

    def test_high_precision_half_hour_prices_preserve_the_earliest_optimum(self):
        prices = list(
            map(
                D,
                (
                    "119.65893040665716 118.59999999999999 118.59999999999999 118.59999999999999 114.99300424602445 60 "
                    "118.59999999999999 118.65 164.96 116.43 115 118.7 "
                    "130 122 130 130 130 175.93 "
                    "168.18 155.68 145 145 111.57524006147518 112.95999999999999 "
                    "114.30956091853788 130 218.75 266 130.16999999999998 264.89999999999997 "
                    "182.5 170.37 155 120.09 123.28 119.5 "
                    "151.83000000000001 150.06999999999999 160 140 169 168 "
                    "169 169 119.5 175 197 197 "
                ).split(),
            )
        )
        scenario = {
            "id": "battery",
            "template": "storage",
            "intervals": 48,
            "interval_minutes": 30,
            "asset": {
                "power_mw": 1,
                "energy_mwh": 4,
                "round_trip_efficiency": 0.88,
                "wear_cost_per_mwh": 2.04,
                "start_energy_mwh": 2.0,
            },
        }
        plan, value = battery_benchmark(
            scenario, asset_model(scenario), prices, None, D(30), monotonic() + 10
        )
        self.assertEqual(value, F(95881709346745313, 250000000000000))
        expected = (
            "0 -1000 -400 0 -1000 -1000 0 0 1000 -1000 -1000 0 "
            "0 0 0 0 0 1000 1000 999 0 0 -1000 -1000 "
            "-1000 -408 1000 1000 -1000 1000 1000 1000 0 -1000 -1000 -1000 "
            "0 0 0 -1000 0 0 32 1000 -1000 1000 1000 1000 "
        )
        self.assertEqual(
            [int(D(x) * 1000) for x in plan["net_mw"]], list(map(int, expected.split()))
        )

    def test_full_day_of_equal_value_surplus_charging(self):
        a, b = 903, 1000
        period = Period(F(35), F(5), F(100), F(2000), F(53), True, (-2000, 0, 2000))
        domains = (
            [-2000] * 287 + [903],
            [0] * 287 + [903],
            [0] * 289,
            [0] + [1_000_000_000] * 288,
        )
        result = discharge_bound(
            [period] * 288, a, b, F(1), F(-1), domains, F(-18, a), monotonic() + 5
        )
        actions = [0] * 286 + [-1000, 903]
        self.assertEqual(
            result,
            (actions, [period.share(q) for q in actions], sum(period.cash(q) for q in actions)),
        )

    def test_producer_bounds_match_exhaustive_dispatch_and_tie_breaks(self):
        rng = Random(921)
        certified = 0
        for _ in range(320):
            a, b = rng.choice([(1, 1), (1, 2), (2, 3)])
            periods = []
            for _ in range(3):
                p, credit = F(rng.randint(-3, 4)), F(rng.randrange(4))
                output = F(rng.randrange(8), 1000)
                periods.append(Period(p, F(1), output, F(4), p + credit, True, (-2, -1, 0, 1, 2)))
            low, high = -rng.randrange(9), rng.randrange(9)
            domains = ([-2] * 3, [2] * 3, [0] + [low] * 3, [0] + [high] * 3)
            feasible = []
            for actions in product(range(-2, 3), repeat=3):
                state, value, order = 0, F(0), []
                for period, q in zip(periods, actions, strict=True):
                    state -= q * (a if q < 0 else b)
                    if not low <= state <= high:
                        break
                    value += period.cash(q)
                    order.append((period.share(q), q))
                else:
                    feasible.append((3 * abs(state) - value, order))
            expected = min(feasible)
            for rate in range(-2, 3):
                result = discharge_bound(
                    periods, a, b, F(3), F(-3), domains, F(rate), monotonic() + 5
                )
                if result is not None:
                    certified += 1
                    actions, shares, value = result
                    self.assertEqual((-value, list(zip(shares, actions, strict=True))), expected)
        self.assertGreater(certified, 30)

    def test_unreachable_producer_bound_requires_another_proof(self):
        p = Period(F(4), F(0), F(1), F(4), F(4), True, (-2, 0, 2))
        domains = ([-2], [2], [0, 0], [0, 0])
        self.assertIsNone(discharge_bound([p], 1, 1, F(3), F(-3), domains, F(1), monotonic() + 5))

    def test_exact_cuts_retain_first_optimum_on_small_grids(self):
        rng = Random(440)
        for _ in range(120):
            a, b = rng.choice([(1, 1), (1, 2), (2, 3), (3, 4)])
            low, high = -rng.randrange(10), rng.randrange(10)
            wear = rng.choice([0, 1])
            prices = [F(rng.choice([-8, -1, 0, 3, 5])) for _ in range(4)]
            sale = max(prices) / a
            purchase = min(min(prices) / b, sale)
            feasible = []
            for actions in product(range(-2, 3), repeat=len(prices)):
                states = [0]
                for q in actions:
                    states.append(states[-1] - q * (a if q < 0 else b))
                if low <= min(states) and max(states) <= high:
                    cash = sum(p * q - wear * max(0, q) for p, q in zip(prices, actions))
                    cash += min(sale * states[-1], purchase * states[-1])
                    feasible.append((cash, actions, states))
            profit, plan, path = min(feasible, key=lambda x: (-x[0], x[1]))
            periods = [Period(p, wear, 0, 2, p, True, (-2, 0, 2)) for p in prices]
            domains = _propagate(
                a,
                b,
                [rng.randint(-2, q) for q in plan],
                [rng.randint(q, 2) for q in plan],
                [0] + [low] * 4,
                [0] + [high] * 4,
            )
            inventory_bounds(
                periods, a, b, low, high, sale, purchase, domains, profit, monotonic() + 5
            )
            _propagate(a, b, *domains)
            exchange_bounds(periods, a, b, low, high, domains)
            qlo, qhi, slo, shi = domains
            self.assertTrue(all(lo <= q <= hi for lo, q, hi in zip(qlo, plan, qhi)))
            self.assertTrue(all(lo <= s <= hi for lo, s, hi in zip(slo, path, shi)))

    def test_padded_windows_match_exhaustive_transitions(self):
        rng = Random(73)
        for step, slope, dtype in product((1, 3, 11), (-7, 0, 2), (np.int64, object)):
            missing = -float("inf") if dtype is object else _UNREACHABLE
            if dtype is object:
                slope *= 10**25
            following = np.array([rng.randrange(80) for _ in range(91)], dtype=dtype)
            following[::3] = missing
            for left, right in ((-8, -2), (0, 5), (0, 13)):
                result = _advance([(left, right, step, slope, 5)], following, -23, 48, -39, 51)
                for index, state in enumerate(range(-23, 49)):
                    expected = max(
                        (
                            following[nxt + 39] + (q - left) * slope + 5
                            for q in range(left, right + 1)
                            if -39 <= (nxt := state - step * q) <= 51
                            and following[nxt + 39] != missing
                        ),
                        default=missing,
                    )
                    self.assertEqual(result[index], expected)

    def test_repeated_charging_prices_on_a_large_inventory(self):
        prices = [
            110,
            102,
            102,
            102,
            102,
            123,
            121,
            124,
            148,
            102,
            110,
            115,
            117,
            118,
            142,
            178,
            133,
            162,
            160,
            118,
            158,
            177,
            191,
            162,
        ]
        scenario = {
            "id": "battery",
            "template": "storage",
            "intervals": len(prices),
            "interval_minutes": 30,
            "asset": {
                "power_mw": 100,
                "energy_mwh": 100,
                "start_energy_mwh": 50,
                "round_trip_efficiency": "0.845",
                "wear_cost_per_mwh": "4.41",
            },
        }
        plan, value = battery_benchmark(
            scenario, asset_model(scenario), prices, None, D(30), monotonic() + 10
        )
        self.assertEqual(plan["net_mw"][1:5], ["-100.000", "-8.785", "0.000", "0.000"])
        self.assertEqual(value, F(1531799079, 270400))

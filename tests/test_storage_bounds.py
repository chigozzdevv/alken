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
    _propagate,
    battery_benchmark,
)
from alken.scoring.producer_bounds import discharge_bound
from alken.scoring.storage_bounds import exchange_bounds, inventory_bounds
from alken.simulator.model import asset_model


class StorageBounds(unittest.TestCase):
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
        for step, slope in product((1, 3, 11), (-7, 0, 2)):
            following = np.array([rng.randrange(80) for _ in range(91)], dtype=np.int64)
            following[::3] = _UNREACHABLE
            for left, right in ((-8, -2), (0, 5), (0, 13)):
                result = _advance([(left, right, step, slope, 5)], following, -23, 48, -39, 51)
                for index, state in enumerate(range(-23, 49)):
                    expected = max(
                        (
                            following[nxt + 39] + (q - left) * slope + 5
                            for q in range(left, right + 1)
                            if -39 <= (nxt := state - step * q) <= 51
                            and following[nxt + 39] != _UNREACHABLE
                        ),
                        default=_UNREACHABLE,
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

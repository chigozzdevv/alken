import sqlite3
import unittest
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from alken.dispatch_risk import protect
from alken.forecast import forecast_plan
from alken.markets import Archive, normalized
from alken.protocol import canonical
from alken.rounds import for_market, intervals
from alken.scenarios import derive
from alken.simulator import project, settle
from alken.strategies import learned, risk_aware, statistical
from alken.strategies.forecast import profiles, ridge, seasonal

METHODS = statistical, learned, risk_aware


class StrategyTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.archive = Archive(Path(root.name) / "markets.sqlite")
        self.round = for_market("2026-12-21", "caiso", "day-ahead")
        self.scenarios = [s for s in derive(self.round, "ab" * 32) if s["market"] == "caiso"]
        self.storage = next(s for s in self.scenarios if s["template"] == "storage")
        self.prices = [5] * 8 + [35] * 8 + [130] * 8

    def record(self, age, values, kind="price", observed=None):
        day = self.round.day - timedelta(days=age)
        location = self.storage["location"] if kind == "price" else "caiso"
        ticks = intervals(day, "caiso", "day-ahead")
        rows = normalized(
            "caiso", "day-ahead", day, location, kind, zip(ticks, values, strict=True)
        )
        digest = self.archive.put(canonical(rows))
        observed = observed or self.round.commit_at - timedelta(minutes=1)
        series = f"caiso/day-ahead/{location}/{kind}/{day}"
        with closing(sqlite3.connect(self.archive.path)) as db, db:
            db.execute(
                "INSERT INTO observations(series,observed,digest,sources) VALUES(?,?,?,?)",
                (series, observed.isoformat(), digest, "[]"),
            )

    def test_public_and_private_plans_are_executable(self):
        for age in range(2, 10):
            self.record(age, [p + age for p in self.prices])
            self.record(age, [0] * 8 + [500] * 8 + [0] * 8, "solar")
            self.record(age, [500] * 24, "wind")
        for method in METHODS:
            for source in ("public", "private"):
                scenarios = [dict(s, source=source) for s in self.scenarios]
                for s in scenarios:
                    if s["template"] == "consumer":
                        s["asset"] = dict(s["asset"], min_energy_mwh=s["asset"]["max_mw"] * 20)
                with self.subTest(strategy=method.__name__, source=source):
                    plans = method(scenarios, self.archive)
                    self.assertEqual(len(plans), len(scenarios))
                    for s, plan in zip(scenarios, plans, strict=True):
                        self.assertEqual(project(s, plan), plan)
                        output = [0] * 24 if s["template"] == "producer" else None
                        settle(s, plan, self.prices, output)

    def test_late_revisions_and_target_day_never_enter_forecasts(self):
        self.record(3, [20] * 24, observed=self.round.commit_at - timedelta(hours=2))
        self.record(3, self.prices)
        before = [method([self.storage], self.archive) for method in METHODS]
        self.assertTrue(all(before))
        self.record(3, self.prices[::-1], observed=self.round.commit_at)
        self.record(2, self.prices[::-1], observed=self.round.commit_at + timedelta(seconds=1))
        self.record(0, self.prices[::-1])
        days = profiles(self.storage, self.archive, self.storage["location"], "price")
        self.assertEqual(list(days), [self.round.day - timedelta(days=3)])
        np.testing.assert_array_equal(next(iter(days.values())), self.prices)
        self.assertEqual(before, [method([self.storage], self.archive) for method in METHODS])

    def test_missing_output_only_skips_unobserved_plant(self):
        self.record(2, self.prices)
        expected = [s["id"] for s in self.scenarios if s["template"] != "producer"]
        for method in METHODS:
            self.assertEqual(
                [p["scenario"] for p in method(self.scenarios, self.archive)], expected
            )

    def test_ridge_fits_thin_and_lagged_history(self):
        for n in (1, 10):
            days = [self.round.day - timedelta(days=i) for i in range(n + 1, 1, -1)]
            matrix = np.array([self.prices] * n)
            forecast = ridge(days, matrix, self.round.day)
            self.assertLess(forecast[:8].mean(), forecast[-8:].mean())
            self.assertFalse(np.allclose(forecast, seasonal(days, matrix, self.round.day)))

    def test_adverse_tail_can_outweigh_three_profitable_days(self):
        for age in (2, 3, 4):
            self.record(age, self.prices)
        self.record(5, self.prices[::-1])
        scenario = [self.storage]
        plan = risk_aware(scenario, self.archive)[0]
        self.assertEqual(plan["net_mw"], ["0.000"] * 24)
        self.assertNotEqual(statistical(scenario, self.archive)[0], plan)

    def test_load_guard_scales_only_discretionary_cuts_and_obeys_planning_time(self):
        s = next(s for s in self.scenarios if s["template"] == "consumer")
        s = dict(
            s,
            asset=dict(
                s["asset"],
                value_per_mwh=50,
                max_mw=10,
                min_mw=0,
                start_load_mw=10,
                ramp_mw_per_hour=10,
                min_energy_mwh=0,
            ),
        )
        plan = project(s, {"load_mw": ["0.000"] * 24})
        cutoff = self.round.commit_at - timedelta(hours=1)
        self.record(1, [60, 30] * 12, observed=cutoff - timedelta(minutes=1))
        self.record(1, [100] * 24, observed=cutoff)
        self.record(0, [500] * 24, observed=cutoff - timedelta(minutes=1))
        self.assertEqual(protect(s, plan, self.archive, before=cutoff)["load_mw"], ["5.000"] * 24)
        self.assertEqual(protect(s, plan, self.archive), plan)
        limited = dict(s, asset=dict(s["asset"], min_energy_mwh=24))
        partial = project(limited, {"load_mw": ["1.000"] * 24})
        self.assertEqual(protect(limited, partial, self.archive, before=cutoff), partial)

    def test_all_strategies_respect_recent_profitable_load_and_ignore_late_revisions(self):
        s = next(s for s in self.scenarios if s["template"] == "consumer")
        s = dict(
            s,
            asset=dict(
                s["asset"],
                value_per_mwh=50,
                max_mw=10,
                min_mw=0,
                start_load_mw=10,
                ramp_mw_per_hour=10,
                min_energy_mwh=0,
            ),
        )
        for age in range(2, 9):
            self.record(age, [120] * 24)
        self.record(1, [20] * 24)
        self.record(1, [120] * 24, observed=self.round.commit_at)
        for source in ("synthetic", "private"):
            case = dict(s, source=source)
            plans = [forecast_plan(case, self.archive)]
            plans.extend(method([case], self.archive)[0] for method in METHODS)
            for plan in plans:
                self.assertEqual(plan["load_mw"], ["10.000"] * 24)

    def test_cycling_guard_respects_required_terminal_charge_and_other_markets(self):
        s = self.storage
        self.record(1, [30] * 24)
        plan = project(s, {"net_mw": ["-1.000", "0.500"] + ["0.000"] * 22})
        self.assertEqual(protect(s, plan, self.archive)["net_mw"], ["0.000"] * 24)
        terminal = dict(s, asset=dict(s["asset"], end_energy_mwh=0))
        self.assertEqual(protect(terminal, plan, self.archive), plan)
        self.assertEqual(protect(dict(s, market="ieso"), plan, self.archive), plan)

    def test_high_wind_preserves_exports_instead_of_discharging_into_a_full_line(self):
        s = next(s for s in self.scenarios if s["template"] == "producer")
        asset = dict(s["asset"], plant="wind", capacity_mw=100, connection_mw=90)
        s = dict(s, asset=asset)
        self.record(1, [30] * 24)
        plan = project(s, {"output_share": ["1.000"] * 24, "battery_mw": ["1.000"] * 24})
        for age in range(1, 30):
            self.record(age, [500] * 24, "wind")
        self.assertEqual(protect(s, plan, self.archive), plan)
        self.record(30, [500] * 24, "wind")
        revised = protect(s, plan, self.archive)
        self.assertEqual(revised["battery_mw"], ["0.000"] * 24)
        self.assertEqual(revised["output_share"], plan["output_share"])
        self.assertEqual(revised, project(s, revised))

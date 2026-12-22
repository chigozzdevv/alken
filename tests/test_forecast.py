import unittest
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from alken.forecast import blend, forecast_plan, predict
from alken.markets import Archive
from alken.rounds import for_market, intervals
from alken.scenarios import derive
from alken.simulator import project


class ForecastTests(unittest.TestCase):
    def test_weekend_prices_do_not_dominate_a_weekday(self):
        day = date(2026, 12, 14)
        prices = [
            (day - timedelta(days=i), [Decimal(v)]) for i, v in enumerate([10, 200, 30, 32, 28], 1)
        ]
        self.assertEqual(blend(day, prices), [Decimal("20.00")])
        self.assertEqual(blend(day, prices[:1]), [Decimal("10.00")])

    def test_load_forecast_requires_three_recent_consecutive_lower_days(self):
        day = date(2026, 12, 22)
        prices = [
            (day - timedelta(days=i), [Decimal(v)])
            for i, v in enumerate([20, 19, 22, 40, 40, 40, 40], 1)
        ]
        self.assertEqual(blend(day, prices, flexible_load=True), [Decimal("20.00")])
        for values in (
            prices[:2],
            [prices[0], prices[2], *prices[3:]],
            [(d - timedelta(days=2), p) for d, p in prices],
            [prices[0], (prices[1][0], [Decimal(41)]), *prices[2:]],
            [prices[0], (prices[1][0], [Decimal(-1)]), *prices[2:]],
        ):
            with self.subTest(values=values):
                self.assertEqual(blend(day, values, flexible_load=True), blend(day, values))

    def test_load_discount_is_bounded_and_preserves_negative_prices(self):
        day = date(2026, 12, 22)
        prices = [
            (day - timedelta(days=i), list(map(Decimal, [-20, p, p])))
            for i, p in enumerate([1, 2, 3, 100, 100, 100, 100], 1)
        ]
        self.assertEqual(
            blend(day, prices, flexible_load=True), list(map(Decimal, ["-20", "25.5", "25.5"]))
        )

    def test_stale_weekday_peak_does_not_trigger_curtailment(self):
        r = for_market("2026-12-22", "miso", "day-ahead")
        cases = [s for s in derive(r, bytes(32)) if s["market"] == "miso"]
        load = next(s for s in cases if s["template"] == "consumer")
        load["asset"] = dict(load["asset"], value_per_mwh=52)
        full = load["asset"]["max_mw"]
        with TemporaryDirectory() as tmp:
            archive = Archive(Path(tmp) / "market.sqlite")
            for age in range(1, 8):
                day = r.day - timedelta(days=age)
                values = [24 if age <= 3 else 36] * 24
                values[7] = 46 if age <= 3 else 74
                archive._record(
                    "miso",
                    r.mechanism,
                    day,
                    load["location"],
                    "price",
                    zip(intervals(day, "miso", r.mechanism), values, strict=True),
                    [],
                )
            with closing(archive.connect()) as db, db:
                db.execute(
                    "UPDATE observations SET observed=?",
                    ((r.commit_at - timedelta(hours=1)).isoformat(),),
                )
            self.assertEqual(predict(cases[0], archive)[7], Decimal("60.00"))
            self.assertEqual(predict(load, archive)[7], Decimal("47.67"))
            plan = forecast_plan(load, archive)
            self.assertEqual(project(load, plan), plan)
            self.assertEqual(plan["load_mw"], [f"{full:.3f}"] * 24)
            with closing(archive.connect()) as db, db:
                db.execute(
                    "UPDATE observations SET observed=? WHERE id=2", (r.commit_at.isoformat(),)
                )
            self.assertEqual(predict(load, archive)[7], Decimal("60.00"))

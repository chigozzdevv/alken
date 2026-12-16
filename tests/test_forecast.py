import unittest
from datetime import date, timedelta
from decimal import Decimal
from alken.forecast import blend


class ForecastTests(unittest.TestCase):
    def test_weekend_prices_do_not_dominate_a_weekday(self):
        day = date(2026, 12, 14)
        prices = [
            (day - timedelta(days=i), [Decimal(v)]) for i, v in enumerate([10, 200, 30, 32, 28], 1)
        ]
        self.assertEqual(blend(day, prices), [Decimal("20.00")])
        self.assertEqual(blend(day, prices[:1]), [Decimal("10.00")])

import unittest

from alken_api.private_history import DAY, SUSPENSION, WINDOW, _summary


def outcome(day=1, gain=10, when=0, kind="compared", pause=None):
    return {
        "day": day,
        "committed": when - DAY,
        "expires": when + 2 * DAY,
        "observed": when,
        "kind": kind,
        "change": str(2 * gain),
        "per_mw": str(gain),
        "suspended_until": pause,
    }


class PrivateLimits(unittest.TestCase):
    def test_only_observed_results_earn_capacity(self):
        rows = [outcome(i) for i in range(7)]
        for days, limit in ((0, 1), (2, 1), (3, 3), (6, 3), (7, 10)):
            self.assertEqual(_summary(rows[:days], 1, False)["limit"], limit)
        at_commit = _summary(rows, 0, True)
        self.assertEqual(at_commit["compared_days"], 0)
        self.assertEqual(at_commit["outstanding"], 7)
        self.assertEqual(at_commit["limit"], 1)
        self.assertEqual(_summary(rows, WINDOW + 1, False)["limit"], 1)

    def test_many_jobs_on_one_date_cannot_buy_promotion(self):
        rows = [outcome(gain=100), outcome(gain=-10), outcome(gain=-3)]
        rows.extend([outcome(2), outcome(3)])
        p = _summary(rows, 1, True)
        self.assertEqual(p["compared_days"], 3)
        self.assertEqual(p["sum_daily_per_mw"], 49)
        self.assertEqual(p["worst_loss_per_mw"], 10)
        self.assertEqual(p["adverse_days_last_three"], 1)
        self.assertEqual(p["limit"], 1)
        self.assertEqual(_summary([*rows, outcome(4)], 1, True)["limit"], 3)

    def test_a_single_windfall_cannot_override_negative_cumulative_results(self):
        rows = [outcome(1, -100), outcome(2), outcome(3), outcome(4)]
        p = _summary(rows, 1, False)
        self.assertEqual(p["adverse_days_last_three"], 0)
        self.assertEqual(p["limit"], 1)

    def test_pause_expires_into_probation_without_erasing_risk_limit(self):
        rows = [outcome(1, kind="missed"), outcome(2, -15, pause=SUSPENSION)]
        self.assertEqual(_summary(rows, 0, True)["limit"], 1)
        self.assertEqual(_summary(rows, SUSPENSION - 1, False)["limit"], 0)
        p = _summary(rows, SUSPENSION, True)
        self.assertEqual((p["limit"], p["compared_days"], p["missed"]), (1, 0, 0))
        self.assertEqual(p["worst_loss_per_mw"], 15)
        self.assertEqual(_summary(rows, WINDOW + 1, True)["worst_loss_per_mw"], 0)

    def test_late_settlement_cannot_retroactively_free_capacity(self):
        late = outcome(when=4 * DAY)
        late.update(committed=0, expires=3 * DAY)
        self.assertEqual(_summary([late], 3 * DAY - 1, True)["outstanding"], 1)
        prior = _summary([late], 3 * DAY, True)
        self.assertEqual(prior["outstanding"], 0)
        self.assertEqual(prior["compared_days"], 0)
        self.assertEqual(_summary([late], 4 * DAY + 1, True)["compared_days"], 1)

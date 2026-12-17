from datetime import UTC, datetime
from decimal import Decimal

from alken.scoring.performance import RANKING_RULE


def qualified(hotkey, now, score="0.5", **changes):
    net = Decimal(str(score)) * 400
    metrics = {
        "due": 20,
        "gap": "400",
        "scale": "400",
        "opportunities": 20,
        "valid": 20,
        "valid_days": 10,
        "last_day": str(datetime.fromtimestamp(now, UTC).date()),
        "net": str(net),
        "net_without_best_day": str(net * Decimal("0.9")),
        "sum_daily_per_mw": "100",
        "without_best_day_per_mw": "90",
        "worst_loss_per_mw": "0",
        "missed_opportunity": "0",
        **changes,
    }
    return {
        "hotkey": hotkey,
        "score": score,
        "eligible": True,
        "rule": RANKING_RULE,
        "metrics": metrics,
    }

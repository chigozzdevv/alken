"""Economic outcomes for one miner in a market, product and asset family."""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, localcontext

from alken.simulator.model import ZERO, D, number

RANKING_RULE = "alken/ranking/full-loss/2"
MIN_RELIABILITY_PERCENT = 95
_RATING = {"storage": "power_mw", "consumer": "max_mw", "producer": "capacity_mw"}


def rated_mw(scenario):
    mw = number(scenario["asset"][_RATING[scenario["template"]]])
    if mw <= 0:
        raise ValueError("rated power must be positive")
    return mw


def pair_score(opportunities, gap, scale, net, missed):
    if opportunities < 10 or gap <= 0 or gap < D("0.01") * scale:
        return None
    return (net - missed) / gap


def rounded_score(score):
    with localcontext() as ctx:
        ctx.prec = max(ctx.prec, score.adjusted() + 8)
        return score.quantize(D(".000001"))


@dataclass
class Day:
    count: int = 0
    net: Decimal = ZERO
    per_mw: Decimal = ZERO


@dataclass
class Performance:
    due: int = 0
    opportunities: int = 0
    gap: Decimal = ZERO
    scale: Decimal = ZERO
    net: Decimal = ZERO
    missed_opportunity: Decimal = ZERO
    worst_loss_per_mw: Decimal = ZERO
    days: dict[str, Day] = field(default_factory=lambda: defaultdict(Day))

    def record(self, day, gap, high, mw, change):
        self.due += 1
        if gap:
            self.opportunities += 1
            self.gap += gap
            self.scale += abs(high)
        if change is None:
            self.missed_opportunity += gap
            return
        self.net += change
        outcome = self.days[day]
        outcome.count += 1
        outcome.net += change
        per_mw = change / mw
        outcome.per_mw += per_mw
        self.worst_loss_per_mw = max(self.worst_loss_per_mw, -per_mw)

    def score(self):
        return pair_score(
            self.opportunities, self.gap, self.scale, self.net, self.missed_opportunity
        )

    def summary(self):
        days = self.days.values()
        daily = [d.per_mw / d.count for d in days]
        total = sum(daily, ZERO)
        return {
            "due": self.due,
            "opportunities": self.opportunities,
            "gap": self.gap,
            "scale": self.scale,
            "valid": sum(d.count for d in days),
            "valid_days": len(daily),
            "last_day": max(self.days, default=None),
            "net": self.net,
            "net_without_best_day": self.net - max((d.net for d in days), default=ZERO),
            "sum_daily_per_mw": total,
            "without_best_day_per_mw": total - max(daily, default=ZERO),
            "worst_loss_per_mw": self.worst_loss_per_mw,
            "missed_opportunity": self.missed_opportunity,
        }

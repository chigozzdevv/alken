"""Loss-only recovery for offline scoring with a finalized public receipt history."""

import math
from collections import Counter
from dataclasses import dataclass, replace
from datetime import timedelta

from alken.chain.evidence import Event, Pending, RoundContext, Store, verify_receipt_batches
from alken.rounds import Round, get, on
from alken.simulator import project, settle
from alken.simulator.model import ZERO

from .window import contribution

GRACE = timedelta(minutes=30)


@dataclass(frozen=True)
class ReceiptHistory:
    context: RoundContext
    events: tuple[Event, ...]
    store: Store
    finalized_through: float


def loss_only(row, profit):
    return min(ZERO, contribution(profit, row.baseline, row.hindsight))


def _unique_plans(reveal):
    plans = [
        p
        for p in reveal["bundle"]["schedules"]
        if isinstance(p, dict) and isinstance(p.get("scenario"), str)
    ]
    counts = Counter(p["scenario"] for p in plans)
    return {p["scenario"]: p for p in plans if counts[p["scenario"]] == 1}


@dataclass(frozen=True)
class _Recovery:
    round: Round
    timely: frozenset
    proposals: dict

    def losses(self, row, prices, generation):
        s = row.scenario
        if (
            s["round"] != self.round.id
            or row.commit_time != self.round.commit_at
            or s["day"] != str(self.round.day)
            or s["market"] not in self.round.markets
            or s["product"] != {"day-ahead": "da", "real-time": "rt"}[self.round.mechanism]
            or not row.profits.keys() <= self.timely
        ):
            raise ValueError("Recovery history does not match settlement")
        changes = {}
        for miner, proposals in self.proposals.items():
            if s["id"] not in proposals:
                continue
            try:
                plan = project(s, proposals[s["id"]])
                profit = settle(s, plan, prices, generation)["profit"]
            except (ValueError, TypeError, ArithmeticError):
                continue
            changes[miner] = loss_only(row, profit)
        return changes


def verify_recovery(ctx, events, store, round_id, *, finalized_through):
    """Require the authoritative commit state and complete finalized receipt events."""
    r = get(round_id)
    group = tuple(sorted(k.id for k in on(r.day) if k.commit_at == r.commit_at))
    if (
        ctx.rounds != group
        or ctx.commit_at != r.commit_at.timestamp()
        or ctx.reveal_at != r.reveal_at.timestamp()
    ):
        raise ValueError("Unexpected commitment or reveal window")
    end = (r.reveal_at + GRACE).timestamp()
    if not math.isfinite(finalized_through) or finalized_through < end:
        raise Pending("Recovery window is not finalized")
    history = tuple(events)
    timely, _ = verify_receipt_batches(ctx, history, store, r.id)
    # Only this offline pass considers additional receipts. The commit cutoff is unchanged.
    all_reveals, _ = verify_receipt_batches(replace(ctx, reveal_at=end), history, store, r.id)
    late = {k: _unique_plans(v) for k, v in all_reveals.items() if k not in timely}
    return _Recovery(r, frozenset(timely), late)

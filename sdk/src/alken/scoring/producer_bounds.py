"""Exact discharge bounds when many renewable charging choices have equal value."""

from bisect import bisect_left
from fractions import Fraction
from math import ceil, floor
from time import monotonic


def _options(period, lower, upper, a, b, rate):
    # On the charging side the adjusted payoff is concave and linear between knots.
    if lower <= 0:
        end = min(0, upper)
        knots = {lower, end, *(q for q in period.knots if lower < q < end)}
        rewards = {q: period.cash(q) - rate * a * q for q in knots}
        peak = max(rewards.values())
        tied = [q for q in knots if rewards[q] == peak]
        yield 0, peak, -max(tied), -min(tied)
    for q in range(max(1, lower), upper + 1):
        yield q, period.cash(q) - rate * b * q, 0, 0


def _suffixes(options, deadline):
    # Each total discharge keeps the best adjusted cash and an outer bound on tied charges.
    tables = [{0: (Fraction(0), 0, 0)}]
    for row in reversed(options):
        if monotonic() >= deadline:
            raise ValueError("exact producer proof timed out")
        table = {}
        for q, cash, lo, hi in row:
            for d, (future, left, right) in tables[-1].items():
                value = cash + future
                old = table.get(q + d)
                if old is None or value > old[0]:
                    table[q + d] = value, lo + left, hi + right
                elif value == old[0]:
                    table[q + d] = value, min(old[1], lo + left), max(old[2], hi + right)
        tables.append(table)
    return list(reversed(tables))


def _replay(periods, options, tables, a, b, slo, shi, discharge, charge):
    state, plan = 0, []
    for i, (period, row) in enumerate(zip(periods, options, strict=True)):
        best = tables[i][discharge][0]
        choices = []
        for d, cash, lo, hi in row:
            rest = tables[i + 1].get(discharge - d)
            if rest is None or cash + rest[0] != best:
                continue
            before = state - b * d
            lo = max(lo, charge - rest[2], -((before - slo[i + 1]) // a))
            hi = min(hi, charge - rest[1], (shi[i + 1] - before) // a)
            if lo > hi:
                continue
            # First minimize output share, then net battery power within that share.
            share = period.share(d - lo)
            charges = range(lo, hi + 1)
            last = bisect_left(charges, share + 1, key=lambda c: period.share(d - c)) - 1
            choices.append((share, d - charges[last]))
        if not choices:
            return None
        share, q = min(choices)
        plan.append((share, q))
        state -= q * (a if q < 0 else b)
        charge -= max(-q, 0)
        discharge -= max(q, 0)
    return plan if charge == discharge == 0 else None


def discharge_bound(periods, a, b, sale, purchase, domains, rate, deadline):
    """Drop intermediate inventory limits, then require an executable upper-bound witness."""
    qlo, qhi, slo, shi = domains
    widths = [max(0, hi) - max(0, lo) for lo, hi in zip(qlo, qhi, strict=True)]
    if sum(widths) > 512 or rate in (sale, purchase):
        return None
    options = [
        list(_options(p, lo, hi, a, b, rate)) for p, lo, hi in zip(periods, qlo, qhi, strict=True)
    ]
    tables = _suffixes(options, deadline)
    # For fixed discharge, check both inventory endpoints and the grid points beside zero.
    bounds = []
    for d, (cash, _, _) in tables[0].items():
        lo = max(0, ceil(Fraction(slo[-1] + b * d, a)))
        hi = floor(Fraction(shi[-1] + b * d, a))
        for c in {lo, hi, b * d // a, b * d // a + 1}:
            if lo <= c <= hi:
                state = a * c - b * d
                carry = min(sale * state, purchase * state) - rate * state
                bounds.append((cash + carry, d, c))
    if not bounds:
        return None
    optimum = max(bounds)[0]
    winners = [(d, c) for value, d, c in bounds if value == optimum]
    if len(winners) > 8:
        return None
    plans = []
    for d, c in winners:
        plan = _replay(periods, options, tables, a, b, slo, shi, d, c)
        if plan is None:
            return None
        plans.append(plan)
    shares, actions = zip(*min(plans), strict=True)
    return list(actions), list(shares), optimum

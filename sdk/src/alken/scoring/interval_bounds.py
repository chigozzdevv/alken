"""Bound the canonical inventory path by exchanging equal-sized energy increments."""

from collections import Counter
from math import ceil
from time import monotonic


def _earlier(domains, prices, a, b):
    lo, hi, lower, upper = domains
    for i, price in enumerate(prices):
        if not lo[i] < hi[i] <= 0:
            continue
        # Before a transferable tick, either the earlier action fills or inventory hits a ceiling.
        ceiling = upper[i + 1] - a + 1
        required = lower[i + 1]
        rise = 0
        for j in range(i + 1, len(prices)):
            q = lo[j]
            if q < 0 and prices[j] >= price:
                q = min(0, hi[j])
            rise -= q * (a if q < 0 else b)
            required = max(required, min(lower[j + 1] - rise, ceiling))
            ceiling = min(ceiling, upper[j + 1] - a + 1 - rise)
        lower[i + 1] = max(lower[i + 1], min(lower[i] - a * lo[i], required))


def _reverse(domains):
    lo, hi, lower, upper = domains
    return [-q for q in reversed(hi)], [-q for q in reversed(lo)], lower[::-1], upper[::-1]


def _surplus(periods, a, b, domains):
    lo, hi, lower, upper = domains
    credits = [
        p.unit_revenue - p.price
        if lo[i] < hi[i] <= 0
        and p.generation > 0
        and p.unit_revenue > 0
        and lo[i] >= p.connection - 1000 * p.generation
        else None
        for i, p in enumerate(periods)
    ]
    for i, credit in enumerate(credits):
        if credit is None:
            continue
        # Deferring a full share tick strictly improves the first differing producer share.
        batch = a * ceil(periods[i].generation)
        required = upper[i] - a * hi[i]
        rise = 0
        for j in range(i + 1, len(periods)):
            if credits[j] == credit:
                rise -= a * lo[j]
                upper[i + 1] = min(upper[i + 1], max(required, upper[j + 1] - rise) + batch - 1)
            else:
                rise -= hi[j] * (a if hi[j] < 0 else b)
            required = max(required, lower[j + 1] - rise)


def tighten(periods, a, b, domains, storage, propagate, deadline):
    """Apply necessary bounds in both time directions, preserving the original tie order."""
    if storage:
        forward = [p.price for p in periods]
        backward = [p.wear - p.price for p in reversed(periods)]
    for _ in range(32):
        if monotonic() >= deadline:
            raise ValueError("exact battery inventory proof timed out")
        before = tuple(v.copy() for v in domains)
        if storage:
            _earlier(domains, forward, a, b)
            reverse = _reverse(propagate(a, b, *domains))
            _earlier(reverse, backward, b, a)
            domains = _reverse(reverse)
        else:
            _surplus(periods, a, b, domains)
        domains = propagate(a, b, *domains)
        if domains == before:
            break
    return domains


def expand(periods, b, domains, storage):
    """Relax mixed intervals into two actions while preserving all physical schedules."""
    lo, hi, lower, upper = domains
    counts = Counter(periods)
    rows, pairs = [], {}
    for i, p in enumerate(periods):
        split = lo[i] < 0 < hi[i] and p.share(0) == p.share(hi[i])
        if storage:
            split = split and counts[p] > 1 and -lo[i] > -p.knots[0] // 2
        if split and hi[i] < 100:
            pairs[i] = len(rows)
            rows.append((p, lo[i], 0, lower[i], upper[i]))
            rows.append((p, 0, hi[i], lower[i + 1], upper[i + 1] + b * hi[i]))
        else:
            rows.append((p, lo[i], hi[i], lower[i], upper[i]))
    expanded, lq, hq, ls, hs = map(list, zip(*rows, strict=True))
    return expanded, (lq, hq, ls + [lower[-1]], hs + [upper[-1]]), pairs

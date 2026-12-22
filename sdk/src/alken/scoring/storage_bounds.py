"""Exact domain reductions for storage actions before the integer inventory proof."""

from itertools import chain, pairwise
from math import ceil, floor
from time import monotonic


def _segments(curve):
    for (x, y), (end, value) in pairwise(curve):
        yield (value - y) / (end - x), end - x


def _advance(curve, action, low, high):
    """Maximise prefix value plus interval cash at each reachable inventory."""
    x = curve[0][0] + action[0][0]
    y = curve[0][1] + action[0][1]
    result = [(x, y)] if x >= low else []
    # Both curves are concave. Allocate each extra inventory unit to the higher marginal.
    for slope, width in sorted(chain(_segments(curve), _segments(action)), reverse=True):
        end = min(high, x + width)
        if x < low <= end:
            result.append((low, y + (low - x) * slope))
        y += (end - x) * slope
        if end > max(low, x):
            result.append((end, y))
        if end == high:
            break
        x = end
    return result


def _values(curve, points):
    i = 0
    for x in points:
        while curve[i][0] < x:
            i += 1
        end, value = curve[i]
        if x < end:
            start, initial = curve[i - 1]
            value -= (end - x) * (value - initial) / (end - start)
        yield value


def _window(prefix, suffix, incumbent):
    """Keep every integer state where the relaxed total can match the incumbent."""
    low = max(prefix[0][0], suffix[0][0])
    high = min(prefix[-1][0], suffix[-1][0])
    points = sorted({x for x, _ in chain(prefix, suffix) if low <= x <= high})
    total = map(sum, zip(_values(prefix, points), _values(suffix, points), strict=True))
    previous = None
    for x, value in zip(points, total, strict=True):
        if previous is not None:
            start, initial = previous
            if initial < incumbent <= value:
                low = ceil(start + (incumbent - initial) * (x - start) / (value - initial))
            if value < incumbent <= initial:
                high = floor(start + (initial - incumbent) * (x - start) / (initial - value))
        previous = x, value
    return low, high


def inventory_bounds(periods, a, b, low, high, sale, purchase, domains, incumbent, deadline):
    """Bound each intermediate state using the best continuous prefix and suffix."""
    qlo, qhi, slo, shi = domains
    prefixes = [[(0, 0)]]
    actions = []
    for i, period in enumerate(periods):
        if monotonic() >= deadline:
            raise ValueError("exact battery inventory proof timed out")
        knots = sorted({qlo[i], qhi[i], max(qlo[i], min(0, qhi[i]))}, reverse=True)
        action = [(-q * (a if q < 0 else b), period.cash(q)) for q in knots]
        if len(action) == 3:
            left, right = _segments(action)
            if left[0] < right[0]:
                # Negative prices can make the zero action lie below the endpoint chord.
                action.pop(1)
        actions.append(action)
        prefixes.append(_advance(prefixes[-1], action, slo[i + 1], shi[i + 1]))

    suffix = [(x, min(sale * x, purchase * x)) for x in sorted({low, 0, high})]
    for i in reversed(range(len(periods))):
        if monotonic() >= deadline:
            raise ValueError("exact battery inventory proof timed out")
        slo[i + 1], shi[i + 1] = _window(prefixes[i + 1], suffix, incumbent)
        reverse = [(-x, y) for x, y in reversed(actions[i])]
        suffix = _advance(suffix, reverse, slo[i], shi[i])


def exchange_bounds(periods, a, b, low, high, domains):
    """Remove one direction when moving it to a better interval is always feasible."""
    qlo, qhi, slo, shi = domains
    for i, period in enumerate(periods):
        for charging, step, ticks in ((True, a, -qlo[i]), (False, b, qhi[i])):
            if ticks <= 0:
                continue
            for direction in (-1, 1):
                raises_state = charging == (direction < 0)
                room = high - low
                for j in range(i + direction, -1 if direction < 0 else len(periods), direction):
                    k = j + 1 if direction < 0 else j
                    room = min(room, high - shi[k] if raises_state else slo[k] - low)
                    if room < step:
                        break
                    target = periods[j]
                    if target.price == period.price:
                        if not raises_state:
                            continue
                    elif charging != (target.price < period.price):
                        continue
                    if charging and qlo[j] == target.knots[0]:
                        continue
                    if not charging and qhi[j] == target.knots[-1]:
                        continue
                    # Transfer one tick for like signs. For opposite signs swap both actions.
                    opposite = b * qhi[j] if charging else -a * qlo[j]
                    if opposite > 0 and room < opposite + step * ticks:
                        continue
                    if charging:
                        qlo[i] = 0
                    else:
                        qhi[i] = 0
                    break
                if (qlo[i] if charging else qhi[i]) == 0:
                    break

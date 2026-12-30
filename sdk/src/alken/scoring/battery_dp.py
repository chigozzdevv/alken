"""Prove battery benchmarks on a restricted integer inventory lattice.

A continuous relaxation proposes prices for stored energy and an executable
incumbent. All subsequent bounds, comparisons and the optimality proof use
exact arithmetic. They remain valid for *any* relaxation prices.
"""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction as F
from itertools import accumulate, pairwise
from math import ceil, floor, lcm
from time import monotonic

import highspy as hi
import numpy as np

from alken.simulator.model import GRID, number, series, wire

from .exact import _integer_inventory
from .interval_bounds import expand, tighten
from .producer_bounds import discharge_bound
from .storage_bounds import exchange_bounds, inventory_bounds


@dataclass(frozen=True)
class Period:
    price: F
    wear: F
    generation: F  # MW; one share tick offers this many 0.001 MW units
    connection: F  # 0.001 MW units
    unit_revenue: F
    grid_charging: bool
    knots: tuple[int, ...]

    def cash(self, q):
        retained = min(self.generation * 1000, self.connection - q)
        return self.price * q - self.wear * max(q, 0) + max(0, self.unit_revenue) * retained

    def share(self, q):
        if not self.generation:
            return 0
        if self.unit_revenue > 0:
            return min(1000, ceil((self.connection - q) / self.generation))
        minimum = max(0, -self.connection - q) if self.grid_charging else max(0, -q)
        return ceil(minimum / self.generation)


def _periods(scenario, asset, prices, generation):
    power = floor(F(asset.power) / F(GRID))
    spec = scenario["asset"]
    producer = scenario["template"] == "producer"
    connection, available, credit, grid = F(power), [0] * len(prices), F(0), True
    if producer:
        available = series(generation, len(prices), "available generation")
        if min(available) < 0 or max(available) > number(spec["capacity_mw"]):
            raise ValueError("available generation outside installed capacity")
        connection = F(number(spec["connection_mw"])) / F(GRID)
        credit, grid = F(number(spec["production_credit_per_mwh"])), spec["grid_charging"]
        # With negative unit revenue and mandatory generation for charging,
        # the least feasible share can create a staircase in the payoff.
        if min(prices) + credit < 0 and (not grid or power > connection):
            return None
    periods = []
    for price, output in zip(prices, available, strict=True):
        output = F(output)
        lower = max(-power, ceil(-connection - output * 1000))
        if not grid:
            lower = max(lower, ceil(-output * 1000))
        upper = min(power, floor(connection))
        kink = connection - output * 1000
        knots = {lower, upper, 0}
        knots.update(q for q in (floor(kink), ceil(kink)) if lower < q < upper)
        periods.append(
            Period(
                price, F(asset.wear), output, connection, price + credit, grid, tuple(sorted(knots))
            )
        )
    return periods


def _delta(q, a, b):
    return -q * (a if q < 0 else b)


def _relax(periods, a, b, low, high, sale, purchase, deadline):
    model = hi.Highs()
    model.setOptionValue("output_flag", False)
    model.setOptionValue("threads", 1)
    balances, mixtures = [], []
    objective, previous = model.expr(), 0
    slopes = {sale, purchase, F(0)}
    for period in periods:
        knots = period.knots
        if len(knots) == 1:
            # Fixed actions have no marginal price.
            weights = [model.addVariable(1, 1)]
        else:
            weights = [model.addVariable(0, 1) for _ in knots]
            model.addConstr(sum(weights) == 1)
        cash = [period.cash(q) for q in knots]
        delta = [_delta(q, a, b) for q in knots]
        for j, d in enumerate(delta):
            slopes.update(-(c - cash[j]) / (e - d) for c, e in zip(cash[j + 1 :], delta[j + 1 :]))
        inv = model.addVariable(low / b, high / b)
        # Keep the current-state coefficient +1 on every row. An equality
        # between two HiGHS expressions can swap sides when one has fewer terms,
        # which reverses the reported dual price on those intervals.
        transfer = sum(w * (d / b) for w, d in zip(weights, delta, strict=True))
        balances.append(model.addConstr(inv - previous - transfer == 0))
        objective += sum(w * float(c - cash[0]) for w, c in zip(weights, cash, strict=True))
        previous = inv
        mixtures.append(weights)
    carry = model.addVariable(-hi.kHighsInf, hi.kHighsInf)
    model.addConstr(carry <= float(sale * b) * previous)
    model.addConstr(carry <= float(purchase * b) * previous)
    model.setObjective(objective + carry, hi.ObjSense.kMaximize)
    model.setOptionValue("time_limit", max(0, deadline - monotonic()))
    model.run()
    if model.getModelStatus() != hi.HighsModelStatus.kOptimal:
        return None
    slopes = sorted(slopes)
    multipliers, incumbent = [], []
    state = 0
    for period, weights, row in zip(periods, mixtures, balances, strict=True):
        # Snapping improves tightness; any rational multiplier gives a valid bound.
        price = model.constrDual(row) / b
        j = bisect_left(slopes, price)
        multipliers.append(min(slopes[max(0, j - 1) : j + 1], key=lambda x: abs(float(x) - price)))
        action = round(sum(q * model.val(w) for q, w in zip(period.knots, weights, strict=True)))
        lower = max(period.knots[0], ceil(F(state - high, a)))
        upper = min(period.knots[-1], floor(F(state - low, b)))
        q = max(lower, min(upper, action))
        incumbent.append(q)
        state += _delta(q, a, b)
    cash = sum(p.cash(q) for p, q in zip(periods, incumbent, strict=True))
    return multipliers, cash + min(sale * state, purchase * state), incumbent


def _restrict(periods, a, b, low, high, sale, purchase, prices, incumbent):
    # Add lambda[i] * (delta[i] - state[i+1] + state[i]) to the payoff.
    # Every feasible trajectory adds zero. Maximizing the resulting action,
    # inventory and terminal terms independently gives a rational upper bound.
    rewards = [
        [p.cash(q) + m * _delta(q, a, b) for q in p.knots]
        for p, m in zip(periods, prices, strict=True)
    ]
    changes = [y - x for x, y in pairwise(prices)]
    state_bounds = [max(low * d, high * d) for d in changes]
    terminal = max(min(sale * s, purchase * s) - prices[-1] * s for s in (low, 0, high))
    gap = sum(map(max, rewards)) + sum(state_bounds) + terminal - incumbent
    if gap < 0:
        raise ValueError("battery upper bound below its feasible incumbent")

    # A contender can lose at most 'gap' in any single independent term.
    # Each segment interpolates exactly between adjacent integer knots.
    qlo, qhi = [], []
    for p, values in zip(periods, rewards, strict=True):
        threshold = max(values) - gap
        keep = [q for q, value in zip(p.knots, values, strict=True) if value >= threshold]
        for x, y, vx, vy in zip(p.knots, p.knots[1:], values, values[1:]):
            if vx < threshold <= vy:
                keep.append(x + ceil((threshold - vx) * (y - x) / (vy - vx)))
            elif vy < threshold <= vx:
                keep.append(x + floor((vx - threshold) * (y - x) / (vx - vy)))
        qlo.append(min(keep))
        qhi.append(max(keep))
    slo, shi = [0], [0]
    for d, bound in zip(changes, state_bounds, strict=True):
        slo.append(max(low, ceil((bound - gap) / d)) if d > 0 else low)
        shi.append(min(high, floor((bound - gap) / d)) if d < 0 else high)
    lower, upper = low, high
    for slope in (sale - prices[-1], purchase - prices[-1]):
        if slope > 0:
            lower = max(lower, ceil((terminal - gap) / slope))
        elif slope < 0:
            upper = min(upper, floor((terminal - gap) / slope))
    slo.append(lower)
    shi.append(upper)
    return _propagate(a, b, qlo, qhi, slo, shi)


def _propagate(a, b, qlo, qhi, slo, shi):
    # Propagate necessary reachability conditions in each direction.
    for i in range(len(qlo)):
        slo[i + 1] = max(slo[i + 1], slo[i] + _delta(qhi[i], a, b))
        shi[i + 1] = min(shi[i + 1], shi[i] + _delta(qlo[i], a, b))
    for i in reversed(range(len(qlo))):
        slo[i] = max(slo[i], slo[i + 1] - _delta(qlo[i], a, b))
        shi[i] = min(shi[i], shi[i + 1] - _delta(qhi[i], a, b))
        minimum, maximum = slo[i + 1] - shi[i], shi[i + 1] - slo[i]
        qlo[i] = max(qlo[i], ceil(F(-maximum, a if maximum > 0 else b)))
        qhi[i] = min(qhi[i], floor(F(-minimum, a if minimum > 0 else b)))
    return qlo, qhi, slo, shi


def _feasible(branch):
    return all(
        x <= y
        for lo, hi in ((branch[0], branch[1]), (branch[2], branch[3]))
        for x, y in zip(lo, hi, strict=True)
    )


def _delay_charging(domains, periods, a, b, low):
    _, qhi, slo, _ = domains
    for i in range(1, len(periods)):
        if (
            periods[i - 1].price > periods[i].price
            and qhi[i - 1] < 0
            and qhi[i] <= 0
            and slo[i] - a >= low
        ):
            # A cheaper adjacent interval must fill before charging at the dearer one.
            qhi[i] = periods[i].knots[0]
    return _propagate(a, b, *domains)


def _earlier_storage(domains, prices, a, b, capacity, deadline):
    """Tighten boxes around the earliest optimal schedule at repeated prices."""
    qlo, qhi, slo, shi = domains
    groups = defaultdict(list)
    for i, (lower, upper, price) in enumerate(zip(qlo, qhi, prices, strict=True)):
        if lower < upper:
            groups[price, -lower > upper].append(i)
    for (_, charging), intervals in groups.items():
        step = a if charging else b
        fixed_sign = all(qhi[i] <= 0 if charging else qlo[i] >= 0 for i in intervals)
        runs = []
        for i in intervals:

            def headroom(j):
                change = step
                if qhi[j] > 0 and qlo[i] < 0:
                    change = _delta(qlo[i], a, b) - _delta(qhi[j], a, b)
                return max(shi[j + 1 : i + 1]) + change <= capacity

            if not runs or not (fixed_sign or all(headroom(j) for j in runs[-1])):
                runs.append([])
            runs[-1].append(i)
        if fixed_sign and len(intervals) > 2:
            runs.extend([i, j] for i, j in pairwise(intervals))
        for run in runs:
            if len(run) < 2:
                continue

            def earlier_limit(i):
                if not fixed_sign or max(shi[i + 1 : run[-1] + 1]) <= capacity - step:
                    return qlo[i] if charging else max(qlo[i], 0)
                # Reserve headroom up to the first later action that can give up a tick.
                changes = (
                    _delta(qhi[j] if j in later else qlo[j], a, b) for j in range(i + 1, run[-1])
                )
                rise = max(accumulate(changes, initial=0))
                ticks = (capacity - shi[i] - rise) // step
                return max(qlo[i], -max(0, ticks) if charging else max(0, -ticks))

            for cut in range(1, len(run)):
                if monotonic() >= deadline:
                    raise ValueError("exact battery inventory proof timed out")
                later = set(run[cut:])
                left = [v.copy() for v in domains]
                right = [v.copy() for v in domains]
                for i in run[:cut]:
                    limit = earlier_limit(i)
                    left[1][i] = min(left[1][i], limit)
                for i in run[cut:]:
                    limit = min(0, right[1][i]) if charging else right[1][i]
                    right[0][i] = max(right[0][i], limit)
                feasible = []
                for branch in (left, right):
                    _propagate(a, b, *branch)
                    if _feasible(branch):
                        feasible.append(branch)
                if not feasible:
                    raise ValueError("no canonical storage trajectory in exact proof")
                if len(feasible) == 1:
                    domains = feasible[0]
                else:
                    domains = [
                        list(map(combine, u, v))
                        for combine, u, v in zip((min, max, min, max), left, right, strict=True)
                    ]
                qlo, qhi, slo, shi = domains
    return _propagate(a, b, qlo, qhi, slo, shi)


_UNREACHABLE = -(2**61)
# Limit active working arrays and fall back to the general solver on broad domains.
_ARRAY_LIMIT = 7_000_000
_CHECKPOINT = 12


def _advance(segments, following, low, high, next_low, next_high):
    dtype = following.dtype
    missing = -float("inf") if dtype.hasobject else _UNREACHABLE
    result = np.full(high - low + 1, missing, dtype=dtype)
    for left, right, step, slope, base in segments:
        # Narrow action ranges are common away from a marginal market price.
        # A few aligned slices avoid allocating the padded sliding-window arrays.
        if right - left <= 3:
            for q in range(left, right + 1):
                shift = step * q
                first, last = max(low, next_low + shift), min(high, next_high + shift)
                if first > last:
                    continue
                values = following[first - shift - next_low : last - shift - next_low + 1]
                cash = base + slope * (q - left)
                dest = result[first - low : last - low + 1]
                np.maximum(dest, values + cash if cash else values, out=dest)
            continue
        start = max(low, next_low + step * left)
        end = min(high, next_high + step * right)
        if start > end:
            continue
        # Within an inventory residue class, the recurrence is a sliding
        # maximum of V(next) minus a linear function. Process residues together.
        width = right - left + 1
        anchor = start - step * right
        length = end - start + 1
        span = length + (width - 1) * step
        rows = ceil(F(span, step))
        values = np.full((rows + (-rows % width), step), missing, dtype=dtype)
        first, last = max(anchor, next_low), min(anchor + span - 1, next_high)
        values.ravel()[first - anchor : last - anchor + 1] = following[
            first - next_low : last - next_low + 1
        ]
        if slope:
            values[:rows] -= slope * np.arange(rows, dtype=dtype)[:, None]
        blocks = values.reshape(-1, width, step)
        prefix = np.maximum.accumulate(blocks, axis=1).reshape(-1, step)
        # Reuse the input buffer for suffix maxima and the combined window.
        np.maximum.accumulate(blocks[:, ::-1], axis=1, out=blocks[:, ::-1])
        values = values[: rows - width + 1]
        np.maximum(values, prefix[width - 1 : rows], out=values)
        del blocks, prefix
        if slope:
            values += slope * (np.arange(len(values), dtype=dtype)[:, None] + width - 1)
        values += base
        dest = result[start - low : end - low + 1]
        np.maximum(dest, values.ravel()[:length], out=dest)
    if not dtype.hasobject:
        result[result < _UNREACHABLE // 2] = _UNREACHABLE
    return result


def _lattice(
    periods, a, b, sale, purchase, domains, deadline, witness=None, *, pilot=False, wide=False
):
    qlo, qhi, slo, shi = domains
    sizes = [y - x + 1 for x, y in zip(slo, shi, strict=True)]
    if max(sizes) > _ARRAY_LIMIT or sum(sizes) > 250_000_000:
        return None
    # Bound Python integer storage on feeds too precise for the int64 proof.
    if wide and (max(sizes) > 1_000_000 or sum(sizes) > 11_000_000):
        return None
    dtype = object if wide else np.int64
    # Subtract constant renewable income. Only payoff *differences* and the
    # terminal slopes need a common integer denomination, even on decimal feeds.
    segments, constants = [], []
    units = lcm(sale.denominator if slo[-1] < 0 else 1, purchase.denominator if shi[-1] > 0 else 1)
    exact = True
    for i, p in enumerate(periods):
        lower, upper = qlo[i], qhi[i]
        pivot = lower if witness is None else witness[i]
        constant = p.cash(pivot)
        constants.append(constant)
        knots = sorted({lower, upper, pivot, *(q for q in p.knots if lower < q < upper)})
        row = []
        for left, right in zip(knots, knots[1:] or knots):
            base = p.cash(left) - constant
            slope = (p.cash(right) - p.cash(left)) / (right - left) if right > left else F(0)
            step = a if (right < 0 or (right == 0 and left < 0)) else b
            row.append((left, right, step, slope, base))
            if wide:
                units = lcm(units, base.denominator, slope.denominator)
            elif right - left > 1:
                units = lcm(units, slope.denominator)
        segments.append(row)
    if wide and units.bit_length() > 192:
        return None
    if not wide and units > 100_000_000:
        units = 10_000_000
    scaled = []
    limit = 2**240 if wide else 2**57
    total = max(abs(s) for s in (slo[-1], shi[-1])) * max(abs(sale), abs(purchase)) * units
    for i, row in enumerate(segments):
        integer = []
        max_cash = 0
        for left, right, step, slope, base in row:
            width = right - left + 1
            cells = sizes[i] + (2 * width + 1) * step
            start_value, end_value = base * units, (base + slope * (right - left)) * units
            if start_value.denominator != 1 or (slope * units).denominator != 1:
                exact = False
            if right == left:
                slope, base = 0, ceil(start_value)
            elif witness is not None and right <= witness[i]:
                slope = (ceil(end_value) - ceil(start_value)) // (right - left)
                base = ceil(end_value) - slope * (right - left)
            else:
                slope = ceil(F(ceil(end_value) - ceil(start_value), right - left))
                base = ceil(start_value)
            if wide and cells > 3_000_000:
                return None
            if cells > _ARRAY_LIMIT * 3 or abs(slope) * (cells // step + 2) + abs(base) >= limit:
                return None
            max_cash = max(max_cash, abs(base), abs(base + slope * (width - 1)))
            integer.append((left, right, step, slope, base))
        total += max_cash
        scaled.append(integer)
    if 2 * total >= limit or max(map(abs, (*slo, *shi))) >= 2**60:
        return None

    def advance(i, following):
        if monotonic() >= deadline:
            raise ValueError("exact battery inventory proof timed out")
        return _advance(scaled[i], following, slo[i], shi[i], slo[i + 1], shi[i + 1])

    n = len(periods)
    inventory = np.arange(slo[n], shi[n] + 1, dtype=dtype)
    # Avoid converting an out-of-range Python integer when terminal inventory is zero.
    target = sum(_delta(q, a, b) for q in witness) if witness is not None else 0
    terminal = min(sale * target, purchase * target)
    constants.append(terminal)
    following = np.zeros_like(inventory)
    for lower, upper, rate in ((slo[n], min(0, shi[n]), sale), (max(0, slo[n]), shi[n], purchase)):
        if lower > upper:
            continue
        if lower == upper == 0:
            following[inventory == 0] = ceil(-terminal * units)
            continue
        if (rate * units).denominator != 1:
            exact = False
        for lo, stop, coefficient in (
            (lower, min(upper, target), floor(rate * units)),
            (max(lower, target), upper, ceil(rate * units)),
        ):
            if lo > stop:
                continue
            anchor = max(lo, min(stop, target))
            mask = (inventory >= lo) & (inventory <= stop)
            following[mask] = coefficient * (inventory[mask] - anchor) + ceil(
                (rate * anchor - terminal) * units
            )
    checkpoints = {n: following}
    for i in reversed(range(n)):
        following = advance(i, following)
        if i % _CHECKPOINT == 0:
            checkpoints[i] = following
    if following[0] == (-float("inf") if wide else _UNREACHABLE):
        raise _Unreachable("no feasible incumbent in exact battery inventory proof")
    optimum = int(following[0])
    actions, shares, state = [], [], 0
    for start in range(0, n, _CHECKPOINT):
        end = min(start + _CHECKPOINT, n)
        block = {end: checkpoints[end], start: checkpoints[start]}
        for i in reversed(range(start + 1, end)):
            block[i] = advance(i, block[i + 1])
        for i in range(start, end):
            goal = block[i][state - slo[i]]
            candidates = []
            for left, right, step, slope, base in scaled[i]:
                first = max(left, ceil(F(state - shi[i + 1], step)))
                last = min(right, floor(F(state - slo[i + 1], step)))
                if first > last:
                    continue
                q = np.arange(first, last + 1, dtype=np.int64)
                future = block[i + 1][state - step * q - slo[i + 1]]
                values = future + slope * (q.astype(dtype, copy=False) - left) + base
                matches = q[values == goal]
                if len(matches):
                    # The least optimal share is monotone nonincreasing in q.
                    share = periods[i].share(int(matches[-1]))
                    j = bisect_left(matches, -share, key=lambda v: -periods[i].share(int(v)))
                    candidates.append((share, int(matches[j])))
            if not candidates:
                raise ValueError("could not replay exact battery optimality proof")
            share, action = min(candidates)
            actions.append(action)
            shares.append(share)
            state += _delta(action, a, b)
    if pilot:
        cash = sum(p.cash(q) for p, q in zip(periods, actions, strict=True))
        return actions, shares, cash + min(sale * state, purchase * state)
    if not exact:
        # Ceiling every segment relative to the candidate bounds every competing path from above.
        if witness is None:
            return _lattice(periods, a, b, sale, purchase, domains, deadline, actions)
        if actions != witness:
            for i, (q, w) in enumerate(zip(actions, witness, strict=True)):
                if q != w:
                    raise _Refine(i, (q + w) // 2)
    return actions, shares, sum(constants) + F(optimum, units)


class _Refine(Exception):
    """The upper bound selected another trajectory. Separate the two candidates."""


class _Unreachable(ValueError):
    pass


def _partition(periods, a, b, sale, purchase, domains, deadline, storage, depth=0):
    qlo, qhi, slo, shi = domains
    width, i = max((y - x, j) for j, (x, y) in enumerate(zip(slo, shi, strict=True)))
    split = None
    if width < _ARRAY_LIMIT:
        try:
            return _lattice(periods, a, b, sale, purchase, domains, deadline)
        except _Refine as conflict:
            split = conflict.args
    if depth >= 6 or monotonic() >= deadline:
        return None

    left, right = ([v.copy() for v in domains] for _ in range(2))
    if split is not None:
        j, mid = split
        left[1][j], right[0][j] = mid, mid + 1
    elif (
        storage
        and 0 < i < len(periods)
        and periods[i - 1].price == periods[i].price
        and qhi[i - 1] > 0
        and 0 <= qhi[i] < periods[i].knots[-1]
    ):
        # A discharge can always move one tick to the next equal-price discharge.
        left[1][i] = -1
        right[0][i] = max(0, qlo[i])
        right[1][i - 1] = 0
    else:
        mid = (slo[i] + shi[i]) // 2
        left[3][i], right[2][i] = mid, mid + 1
    results = []
    for branch in (left, right):
        _propagate(a, b, *branch)
        if not _feasible(branch):
            continue
        try:
            result = _partition(periods, a, b, sale, purchase, branch, deadline, storage, depth + 1)
        except _Unreachable:
            continue
        if result is None:
            return None
        results.append(result)
    if not results:
        raise _Unreachable("no executable inventory in partition")
    return min(results, key=lambda x: (-x[2], list(zip(x[1], x[0], strict=True))))


def _exchange_proof(periods, a, b, sale, purchase, domains, deadline, storage, depth=0):
    expanded, boxes, pairs = expand(periods, b, domains, storage)
    boxes = tighten(expanded, a, b, _propagate(a, b, *boxes), storage, _propagate, deadline)
    if not _feasible(boxes):
        raise _Unreachable("no reachable inventory after exchanges")
    result = None
    if max(y - x for x, y in zip(boxes[2], boxes[3], strict=True)) < _ARRAY_LIMIT:
        try:
            result = _lattice(expanded, a, b, sale, purchase, boxes, deadline)
        except _Refine:
            result = _lattice(expanded, a, b, sale, purchase, boxes, deadline, wide=True)
    if result is None:
        result = _partition(expanded, a, b, sale, purchase, boxes, deadline, False)
    if result is None or not pairs:
        return result
    actions, shares, cash = result
    for i, j in reversed(pairs.items()):
        if actions[j] and actions[j + 1]:
            # Simultaneous flows only bound the optimum. Prove both physical signs separately.
            if depth >= 6 or monotonic() >= deadline:
                return None
            options = []
            for side, limit in ((1, 0), (0, 1)):
                branch = [v.copy() for v in domains]
                branch[side][i] = limit
                _propagate(a, b, *branch)
                if not _feasible(branch):
                    continue
                try:
                    option = _exchange_proof(
                        periods, a, b, sale, purchase, branch, deadline, storage, depth + 1
                    )
                except _Unreachable:
                    continue
                if option is None:
                    return None
                options.append(option)
            if not options:
                raise _Unreachable("no physical inventory in either branch")
            return min(options, key=lambda x: (-x[2], list(zip(x[1], x[0], strict=True))))
        actions[j] += actions.pop(j + 1)
        shares.pop(j + 1)
        shares[j] = periods[i].share(actions[j])
        cash -= periods[i].cash(0)
    return actions, shares, cash


def battery_benchmark(scenario, asset, prices, generation, minutes, deadline):
    """Return a proved, lexicographically first plan and exact tick cashflow, or fall back."""
    if asset.end is not None:
        return None
    price = list(map(F, prices))
    periods = _periods(scenario, asset, price, generation)
    if periods is None:
        return None
    a, b, low, high, _ = _integer_inventory(asset, minutes)
    if b > 1_000_000 or max(abs(low), high) > 2**53:
        return None
    sale = max(price) / a
    purchase = min(min(price) / b, sale)
    relaxation = _relax(periods, a, b, low, high, sale, purchase, deadline)
    if relaxation is None:
        return None
    multipliers, incumbent, actions = relaxation
    domains = _restrict(periods, a, b, low, high, sale, purchase, multipliers, incumbent)
    storage = scenario["template"] == "storage"
    large = sum(y - x for x, y in zip(domains[2], domains[3], strict=True)) > 5_000_000
    if large:
        # Quickly improve the lower bound near the rounded LP trajectory.
        # Only the subsequent unrestricted proof can certify a score.
        qlo, qhi, slo, shi = (v.copy() for v in domains)
        state = 0
        radius = min(12 * b, 12_000) if storage else min(4 * b, 4000)
        for i, q in enumerate(actions, 1):
            state += _delta(q, a, b)
            slo[i], shi[i] = max(slo[i], state - radius), min(shi[i], state + radius)
        corridor = _propagate(a, b, qlo, qhi, slo, shi)
        pilot = _lattice(periods, a, b, sale, purchase, corridor, deadline, pilot=True)
        if pilot and pilot[2] > incumbent:
            incumbent = pilot[2]
            domains = _restrict(periods, a, b, low, high, sale, purchase, multipliers, incumbent)
        if storage:
            inventory_bounds(periods, a, b, low, high, sale, purchase, domains, incumbent, deadline)
            _propagate(a, b, *domains)
            exchange_bounds(periods, a, b, low, high, domains)
    if storage:
        domains = _delay_charging(domains, periods, a, b, low)
        if len(set(price)) < len(price):
            domains = _earlier_storage(domains, price, a, b, high, deadline)
    solved = None
    if large and not storage and len(set(multipliers)) == 1:
        solved = discharge_bound(periods, a, b, sale, purchase, domains, multipliers[0], deadline)
    if solved is None and large:
        solved = _exchange_proof(periods, a, b, sale, purchase, domains, deadline, storage)
    if solved is None:
        solved = _partition(periods, a, b, sale, purchase, domains, deadline, storage)
    if solved is None and storage:
        solved = _lattice(periods, a, b, sale, purchase, domains, deadline, wide=True)
    if solved is None:
        return None
    actions, shares, tick_cash = solved
    producer = scenario["template"] == "producer"
    plan = {
        "scenario": scenario["id"],
        "battery_mw" if producer else "net_mw": [wire(GRID * q) for q in actions],
    }
    if producer:
        plan["output_share"] = [wire(GRID * u) for u in shares]
    return plan, tick_cash * F(minutes) * F(GRID) / 60

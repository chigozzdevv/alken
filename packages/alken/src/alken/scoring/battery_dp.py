"""Prove battery benchmarks on a restricted integer inventory lattice.

A continuous relaxation proposes prices for stored energy and an executable
incumbent. All subsequent bounds, comparisons and the optimality proof use
exact arithmetic. They remain valid for *any* relaxation prices.
"""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction as F
from itertools import pairwise
from math import ceil, floor, lcm
from time import monotonic

import highspy as hi
import numpy as np

from alken.simulator.model import GRID, number, series, wire

from .exact import _integer_inventory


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


def _earlier_storage(domains, prices, a, b, capacity, deadline):
    """Tighten boxes around the earliest optimal schedule at repeated prices."""
    qlo, qhi, slo, shi = domains
    groups = defaultdict(list)
    for i, (lower, upper, price) in enumerate(zip(qlo, qhi, prices, strict=True)):
        if lower < upper and (upper <= 0 or lower >= 0):
            groups[price, upper <= 0].append(i)
    for (_, charging), intervals in groups.items():
        step = a if charging else b
        runs = []
        for i in intervals:
            if not runs or max(shi[runs[-1][-1] + 1 : i + 1]) > capacity - step:
                runs.append([])
            runs[-1].append(i)
        for run in runs:
            for cut in range(1, len(run)):
                if monotonic() >= deadline:
                    raise ValueError("exact battery inventory proof timed out")
                # Reducing an earlier q by one and increasing a later q by one
                # leaves cash and the final state identical. Intermediate states
                # rise by exactly 'step', which fits by construction. Hence
                # either all earlier q are at their minimum or all later q are
                # at their maximum in the canonical optimum.
                left = [v.copy() for v in domains]
                right = [v.copy() for v in domains]
                for i in run[:cut]:
                    left[1][i] = left[0][i]
                for i in run[cut:]:
                    right[0][i] = right[1][i]
                feasible = []
                for branch in (left, right):
                    _propagate(a, b, *branch)
                    if all(
                        x <= y
                        for lo, hi in ((branch[0], branch[1]), (branch[2], branch[3]))
                        for x, y in zip(lo, hi, strict=True)
                    ):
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
    result = np.full(high - low + 1, _UNREACHABLE, dtype=np.int64)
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
        values = np.full((rows, step), _UNREACHABLE, dtype=np.int64)
        first, last = max(anchor, next_low), min(anchor + span - 1, next_high)
        values.ravel()[first - anchor : last - anchor + 1] = following[
            first - next_low : last - next_low + 1
        ]
        if slope:
            values -= slope * np.arange(rows, dtype=np.int64)[:, None]
        if width > 1:
            extra = -rows % width
            if extra:
                values = np.pad(values, ((0, extra), (0, 0)), constant_values=_UNREACHABLE)
            blocks = values.reshape(-1, width, step)
            suffix = np.maximum.accumulate(blocks[:, ::-1], axis=1)[:, ::-1].reshape(-1, step)
            prefix = np.maximum.accumulate(blocks, axis=1).reshape(-1, step)
            count = rows - width + 1
            values = np.maximum(suffix[:count], prefix[width - 1 : width - 1 + count])
        if slope:
            values += slope * (np.arange(len(values), dtype=np.int64)[:, None] + width - 1)
        values += base
        dest = result[start - low : end - low + 1]
        np.maximum(dest, values.ravel()[:length], out=dest)
    result[result < _UNREACHABLE // 2] = _UNREACHABLE
    return result


def _lattice(periods, a, b, sale, purchase, domains, deadline):
    qlo, qhi, slo, shi = domains
    sizes = [y - x + 1 for x, y in zip(slo, shi, strict=True)]
    if max(sizes) > _ARRAY_LIMIT or sum(sizes) > 250_000_000:
        return None
    # Subtract constant renewable income. Only payoff *differences* and the
    # terminal slopes need a common integer denomination, even on decimal feeds.
    segments, constants = [], []
    units = lcm(sale.denominator, purchase.denominator)
    for i, p in enumerate(periods):
        lower, upper = qlo[i], qhi[i]
        constant = p.cash(lower)
        constants.append(constant)
        knots = sorted({lower, upper, *(q for q in p.knots if lower < q < upper)})
        row = []
        for left, right in zip(knots, knots[1:] or knots):
            base = p.cash(left) - constant
            slope = (p.cash(right) - p.cash(left)) / (right - left) if right > left else F(0)
            step = a if (right < 0 or (right == 0 and left < 0)) else b
            row.append((left, right, step, slope, base))
            units = lcm(units, slope.denominator, base.denominator)
        segments.append(row)
    scaled = []
    limit = 2**57
    total = max(abs(s) for s in (slo[-1], shi[-1])) * max(abs(sale), abs(purchase)) * units
    for i, row in enumerate(segments):
        integer = []
        max_cash = 0
        for left, right, step, slope, base in row:
            width = right - left + 1
            cells = sizes[i] + (2 * width + 1) * step
            slope, base = int(slope * units), int(base * units)
            if cells > _ARRAY_LIMIT * 3 or abs(slope) * (cells // step + 2) + abs(base) >= limit:
                return None
            max_cash = max(max_cash, abs(base), abs(base + slope * (width - 1)))
            integer.append((left, right, step, slope, base))
        total += max_cash
        scaled.append(integer)
    if total >= limit or max(map(abs, (*slo, *shi))) >= 2**60:
        return None

    def advance(i, following):
        if monotonic() >= deadline:
            raise ValueError("exact battery inventory proof timed out")
        return _advance(scaled[i], following, slo[i], shi[i], slo[i + 1], shi[i + 1])

    n = len(periods)
    inventory = np.arange(slo[n], shi[n] + 1, dtype=np.int64)
    # Avoid converting an out-of-range Python integer when terminal inventory is zero.
    following = (
        np.minimum(int(sale * units) * inventory, int(purchase * units) * inventory)
        if slo[n] or shi[n]
        else np.zeros(1, dtype=np.int64)
    )
    checkpoints = {n: following}
    for i in reversed(range(n)):
        following = advance(i, following)
        if i % _CHECKPOINT == 0:
            checkpoints[i] = following
    optimum = int(following[0])
    if optimum == _UNREACHABLE:
        raise ValueError("no feasible incumbent in exact battery inventory proof")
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
                values = block[i + 1][state - step * q - slo[i + 1]] + slope * (q - left) + base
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
    return actions, shares, sum(constants) + F(optimum, units)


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
    if sum(y - x for x, y in zip(domains[2], domains[3], strict=True)) > 5_000_000:
        # Quickly improve the lower bound near the rounded LP trajectory.
        # Only the subsequent unrestricted proof can certify a score.
        qlo, qhi, slo, shi = (v.copy() for v in domains)
        state = 0
        radius = min(4 * b, 4000)
        for i, q in enumerate(actions, 1):
            state += _delta(q, a, b)
            slo[i], shi[i] = max(slo[i], state - radius), min(shi[i], state + radius)
        corridor = _propagate(a, b, qlo, qhi, slo, shi)
        pilot = _lattice(periods, a, b, sale, purchase, corridor, deadline)
        if pilot and pilot[2] > incumbent:
            domains = _restrict(periods, a, b, low, high, sale, purchase, multipliers, pilot[2])
    if scenario["template"] == "storage" and len(set(price)) < len(price):
        domains = _earlier_storage(domains, price, a, b, high, deadline)
    solved = _lattice(periods, a, b, sale, purchase, domains, deadline)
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

"""Independent checks on a floating-point optimizer's proposed schedule."""

from fractions import Fraction as F
from math import isqrt, lcm
from time import monotonic

import numpy as np
import z3

from alken.simulator.model import GRID, Consumer, enforce_load


def _integer_inventory(asset, minutes):
    # One charge tick adds a units and one discharge tick consumes b, where
    # eta=a/b. Derive bounds by squaring rational numbers before integer sqrt.
    eta = F(asset.efficiency)
    a, b = eta.as_integer_ratio()
    scale = F(60 * b) / (F(minutes) * F(GRID))

    def squared(delta):
        return (F(delta) * scale) ** 2 * eta

    def floor_root(x):
        return isqrt(x.numerator // x.denominator)

    low, high = -floor_root(squared(asset.start)), floor_root(squared(asset.capacity - asset.start))
    target = None
    if asset.end is not None:
        diff = asset.end - asset.start
        x = squared(diff)
        target = floor_root(x)
        if target**2 != x:
            raise ValueError("terminal inventory does not lie on the executable grid")
        if diff < 0:
            target = -target
    return a, b, low, high, target


def _rolling_max(values, width):
    """Maximum of the last width values in O(n), without materializing n × width."""
    width = min(width, len(values))
    # Combine a suffix of the previous block and a prefix of the current.
    padded = np.pad(
        values, (width - 1, (-len(values) - width + 1) % width), constant_values=-(2**61)
    )
    blocks = padded.reshape(-1, width)
    suffix = np.maximum.accumulate(blocks[:, ::-1], axis=1)[:, ::-1].reshape(-1)
    prefix = np.maximum.accumulate(blocks, axis=1).reshape(-1)
    return np.maximum(suffix[: len(values)], prefix[width - 1 : width - 1 + len(values)])


def _fixed_terminal_upper(asset, prices, minutes, budget_end):
    """Exact fixed-terminal storage DP for bounded-size inventories; returns tick revenue."""
    a, b, low, high, target = _integer_inventory(asset, minutes)
    size = high - low + 1
    if target is None or size > 2_000_000 or size * len(prices) > 55_000_000:
        return None
    p = [F(v) for v in prices]
    wear = F(asset.wear)
    units = lcm(*(v.denominator for v in [*p, wear]))
    ticks = int(F(asset.power) / F(GRID))
    prices_int = [int(v * units) for v in p]
    wear_int = int(wear * units)
    largest_price = max(abs(v) + abs(wear_int) for v in prices_int)
    # Protect both the true cashflow and the sliding-window transformations
    # against fixed-width integer overflow, including unreachable sentinels.
    if largest_price * (ticks * len(p) + 2 * size) >= 2**54:
        return None
    state = np.full(size, -(2**60), dtype=np.int64)
    state[-low] = 0
    for price in prices_int:
        if monotonic() > budget_end:
            raise ValueError("exact inventory proof timed out")
        following = state.copy()
        # Forward by a per charge tick and backward by b per discharge tick.
        for step, cost, direction in ((a, price, 1), (b, wear_int - price, -1)):
            src, dst = state[::direction], following[::direction]
            for shift in range(min(step, size)):
                points = src[shift::step]
                offsets = np.arange(len(points), dtype=np.int64) * cost
                best = _rolling_max(points + offsets, ticks + 1) - offsets
                np.maximum(dst[shift::step], best, out=dst[shift::step])
        state = following
    return F(int(state[target - low]), units)


def _q(value, ctx):
    fraction = F(value)
    return z3.RealVal(f"{fraction.numerator}/{fraction.denominator}", ctx)


def certify(scenario, asset, prices, generation, minutes, plan, profit, canonical, deadline):
    """Reject unless an independent exact check excludes every better schedule."""

    def ticks(field):
        return [int(F(v) / F(GRID)) for v in plan[field]]

    # If the full constant load is feasible and valuable even at the most
    # expensive tick, it uniquely maximizes revenue above the requirement.
    # Below the requirement the penalty's marginal gain is max(price)-price,
    # so reducing demand further can never recover that strict loss.
    if isinstance(asset, Consumer) and asset.target_ticks is None:
        maximum = int(F(asset.high) / F(GRID))
        load = maximum * F(GRID)
        full_energy = load * F(minutes) * len(prices) / 60
        first_step_feasible = (
            load >= F(asset.low) and abs(load - F(asset.start)) <= F(asset.ramp) * F(minutes) / 60
        )
        if (
            first_step_feasible
            and asset.value > max(prices)
            and full_energy > F(asset.requirement)
            and ticks("load_mw") == [maximum] * len(prices)
        ):
            return
    if scenario["template"] == "storage" and asset.end is not None and not canonical:
        upper = _fixed_terminal_upper(asset, prices, minutes, deadline)
        if upper is not None:
            submitted = ticks("net_mw")
            a, b, low, high, target = _integer_inventory(asset, minutes)
            inventory = 0
            power = int(F(asset.power) / F(GRID))
            for action in submitted:
                inventory -= action * (b if action >= 0 else a)
                if abs(action) > power or not low <= inventory <= high:
                    raise ValueError("proposed benchmark violates exact inventory bounds")
            if inventory != target:
                raise ValueError("proposed benchmark violates the exact terminal inventory")
            attained = sum(
                q * F(p) - max(q, 0) * F(asset.wear) for q, p in zip(submitted, prices, strict=True)
            )
            if upper != attained:
                raise ValueError("exact inventory bound exceeds the proposed benchmark")
            return

    # Separate contexts avoid sharing mutable Z3 state across concurrent requests.
    ctx = z3.Context()
    solver = z3.Solver(ctx=ctx)

    def rational(v):
        return _q(v, ctx)

    def integer(name, i):
        return z3.Int(f"{name}_{i}", ctx)

    def run():
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise ValueError("exact optimality check timed out")
        solver.set(timeout=max(1, int(1000 * remaining)))
        result = solver.check()
        if result == z3.unknown:
            raise ValueError("exact optimality check unresolved")
        return result

    n = len(prices)
    q = [integer("q", i) for i in range(n)]
    order = q
    cash = []
    if isinstance(asset, Consumer):
        submitted = ticks("load_mw")
        previous = rational(F(asset.start) / F(GRID))
        ramp = rational(F(asset.ramp) * F(minutes) / (60 * F(GRID)))
        for load, price in zip(q, prices, strict=True):
            solver.add(
                load >= rational(F(asset.low) / F(GRID)),
                load <= rational(F(asset.high) / F(GRID)),
                load - previous <= ramp,
                previous - load <= ramp,
            )
            previous = load
            cash.append(load * rational(F(asset.value) - F(price)))
        deficit = rational(F(asset.requirement) * 60 / (F(minutes) * F(GRID))) - z3.Sum(q)
        if asset.target_ticks is not None:
            solver.add(z3.Sum(q) == asset.target_ticks)
        elif enforce_load(scenario):
            solver.add(deficit <= 0)
        else:
            cash.append(-z3.If(deficit > 0, deficit, 0) * rational(F(max(prices)) - F(asset.value)))
    else:
        a, b, low, high, target = _integer_inventory(asset, minutes)
        producer = scenario["template"] == "producer"
        submitted = ticks("battery_mw" if producer else "net_mw")
        if producer:
            share = [integer("u", i) for i in range(n)]
            order = [v for pair in zip(share, q, strict=True) for v in pair]
            submitted = [
                v for pair in zip(ticks("output_share"), submitted, strict=True) for v in pair
            ]
        prev = 0
        power = int(F(asset.power) / F(GRID))
        for i, (action, p) in enumerate(zip(q, prices, strict=True)):
            inv = integer("s", i)
            solver.add(
                action >= -power,
                action <= power,
                inv >= low,
                inv <= high,
                inv == prev + z3.If(action < 0, -a * action, -b * action),
            )
            prev = inv
            cash.append(action * rational(p) - z3.If(action > 0, action, 0) * rational(asset.wear))
            if producer:
                spec = scenario["asset"]
                x = rational(F(str(spec["connection_mw"])) / F(GRID))
                offered = rational(F(str(generation[i]))) * share[i]
                retained = z3.If(offered < x - action, offered, x - action)
                solver.add(share[i] >= 0, share[i] <= 1000, retained >= 0, retained + action >= -x)
                if not spec["grid_charging"]:
                    solver.add(-action <= retained)
                cash.append(retained * rational(F(p) + F(str(spec["production_credit_per_mwh"]))))
        if target is not None:
            solver.add(prev == target)
        else:
            sale = F(max(prices)) / a
            purchase = min(F(min(prices)) / b, sale)
            cash.append(z3.If(prev < 0, prev * rational(sale), prev * rational(purchase)))
    objective = z3.Sum(cash)
    solver.push()
    solver.add(*[v == x for v, x in zip(order, submitted, strict=True)])
    if run() != z3.sat:
        raise ValueError("proposed benchmark fails exact feasibility check")
    value = solver.model().eval(objective)
    attained = F(value.as_fraction()) * F(minutes) * F(GRID) / 60
    if abs(attained - F(profit)) > F(1, 10**22):
        raise ValueError("exact cashflow disagrees with settlement replay")
    solver.pop()
    challenge = objective > value
    if canonical:
        less = z3.BoolVal(False, ctx)
        for var, x in reversed(list(zip(order, submitted, strict=True))):
            less = z3.Or(var < x, z3.And(var == x, less))
        challenge = z3.Or(challenge, z3.And(objective == value, less))
    solver.add(challenge)
    if run() != z3.unsat:
        raise ValueError("independent exact check found a superior or earlier executable plan")

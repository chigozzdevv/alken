"""HiGHS executable-grid benchmarks. An unproved optimum cannot settle a round."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR
from fractions import Fraction
from time import monotonic
from zoneinfo import ZoneInfo

import highspy as hi

from alken.simulator import project, settle
from alken.simulator.model import (
    GRID,
    Consumer,
    D,
    asset_model,
    ceil_grid,
    dimensions,
    enforce_load,
    fixed_context,
    floor_grid,
    number,
    series,
    wire,
)

from .battery_dp import battery_benchmark
from .exact import certify


class BenchmarkUnavailable(ValueError):
    """The benchmark or required historical replay cannot yet be certified."""


def _integer(model, low, high):
    return model.addVariable(lb=float(low), ub=float(high), type=hi.HighsVarType.kInteger)


def _flexible_load(scenario, asset, prices, minutes):
    """Propagate discrete concave value slopes, then replay each leftmost optimum."""
    low = int(ceil_grid(asset.low) / GRID)
    high = int(floor_grid(asset.high) / GRID)
    ramp = int(asset.ramp * minutes / (60 * GRID))
    slopes = []
    peaks = []
    for price in reversed(prices):
        gain = Fraction(asset.value) - Fraction(price)
        positive = [(min(high, end - ramp), v) for end, v in slopes if v > 0 and end - ramp > low]
        falling = [
            (max(low, start + ramp), v)
            for start, (_, v) in zip([low, *(end for end, _ in slopes)], slopes)
            if v < 0 and start + ramp < high
        ]
        flat_end = falling[0][0] if falling else high
        slopes = positive
        if flat_end > (slopes[-1][0] if slopes else low):
            slopes.append((flat_end, Fraction(0)))
        for i, (_, v) in enumerate(falling):
            slopes.append((falling[i + 1][0] if i + 1 < len(falling) else high, v))
        slopes = [(end, v + gain) for end, v in slopes]
        peaks.append(max((end for end, v in slopes if v > 0), default=low))

    width = asset.ramp * minutes / 60
    previous = asset.start
    values = []
    for peak in reversed(peaks):
        lower = max(low, int(ceil_grid(previous - width) / GRID))
        upper = min(high, int(floor_grid(previous + width) / GRID))
        if lower > upper:
            raise BenchmarkUnavailable("no reachable load on the execution grid")
        previous = GRID * max(lower, min(peak, upper))
        values.append(wire(previous))
    return {"scenario": scenario["id"], "load_mw": values}


def _consumer_problem(model, scenario, consumer, price, minutes):
    lower = int(ceil_grid(consumer.low) / GRID)
    upper = int(floor_grid(consumer.high) / GRID)
    if lower > upper:
        raise BenchmarkUnavailable("empty load grid")
    loads = [_integer(model, lower, upper) for _ in price]
    ramp = consumer.ramp * minutes / (60 * GRID)
    previous = float(consumer.start / GRID)
    for hour, load in enumerate(loads):
        if hour == 0:
            model.addConstr(
                load <= int((consumer.start / GRID + ramp).to_integral_value(rounding=ROUND_FLOOR))
            )
            model.addConstr(
                load
                >= int((consumer.start / GRID - ramp).to_integral_value(rounding=ROUND_CEILING))
            )
        else:
            model.addConstr(load - previous <= int(ramp))
            model.addConstr(previous - load <= int(ramp))
        previous = load
    total = sum(loads)
    if consumer.target_ticks is not None:
        model.addConstr(total == consumer.target_ticks)
        cost = sum(float(p) * v for p, v in zip(price, loads, strict=True))
        return -cost, {"load_mw": loads}, loads
    target = float(consumer.requirement * 60 / (minutes * GRID))
    objective = sum(float(consumer.value - p) * v for p, v in zip(price, loads, strict=True))
    if enforce_load(scenario):
        model.addConstr(total >= target)
    elif target:
        # max(0, target-total) must also be exact on all-negative-price days.
        short = model.addVariable(lb=0, ub=target)
        active = _integer(model, 0, 1)
        model.addConstr(short >= target - total)
        model.addConstr(short <= target * active)
        model.addConstr(short <= target - total + upper * len(price) * (1 - active))
        objective -= float(max(price) - consumer.value) * short
    return objective, {"load_mw": loads}, loads


def _battery_problem(model, scenario, battery, prices, generation, minutes):
    power = int(floor_grid(battery.power) / GRID)
    producer = scenario["template"] == "producer"
    if producer:
        asset = scenario["asset"]
        available = series(generation, len(prices), "available generation")
        if min(available) < 0 or max(available) > number(asset["capacity_mw"]):
            raise ValueError("available generation outside installed capacity")
        connection = float(number(asset["connection_mw"]) / GRID)
        credit = number(asset["production_credit_per_mwh"])
    # Integer inventory offsets avoid accumulating roundoff at tick boundaries.
    a, b = battery.efficiency.as_integer_ratio()
    if b > 1_000_000:
        a, b = battery.efficiency, 1
    scale = D(b) * battery.scale / (minutes * GRID)
    low = -battery.start * scale
    high = (battery.capacity - battery.start) * scale
    if isinstance(a, int):
        low = low.to_integral_value(rounding=ROUND_CEILING)
        high = high.to_integral_value(rounding=ROUND_FLOOR)
    previous = 0
    actions, shares, order, charges = [], [], [], []
    objective = model.expr()
    for i, price in enumerate(prices):
        c = _integer(model, 0, power)
        charges.append(c)
        d = _integer(model, 0, power)
        mode = _integer(model, 0, 1)
        model.addConstr(c <= power * mode)
        model.addConstr(d <= power * (1 - mode))
        # Each side must fit even before netting the charge and discharge.
        # These valid bounds tighten the solver's relaxation at empty/full states.
        model.addConstr(previous + float(a) * c <= float(high))
        model.addConstr(previous - float(b) * d >= float(low))
        inventory = model.addVariable(lb=float(low), ub=float(high))
        model.addConstr(inventory - previous == float(a) * c - float(b) * d)
        previous = inventory
        q = d - c
        actions.append(q)
        objective += float(price) * q - float(battery.wear) * d
        if producer:
            share = _integer(model, 0, 1000)
            offered = float(available[i]) * share  # in 0.001 MW
            max_generation = float(available[i] / GRID)
            y = model.addVariable(lb=0, ub=max_generation)
            # y = min(offered, connection-q), including negative-price operation.
            model.addConstr(y <= offered)
            model.addConstr(y + q <= connection)
            # Above zero unit revenue the maximizing objective already raises
            # retained output to its physical limit. A negative unit revenue
            # needs an explicit either/or to prevent fictional curtailment.
            if price + credit < 0:
                spill = _integer(model, 0, 1)
                model.addConstr(y >= offered - max_generation * spill)
                model.addConstr(y + q >= connection - (connection + power) * (1 - spill))
            model.addConstr(y + q >= -connection)
            if not asset["grid_charging"]:
                model.addConstr(c <= y)
            objective += float(price + credit) * y
            shares.append(share)
            order.append(share)
        order.append(q)
    if battery.end is not None:
        model.addConstr(previous == float((battery.end - battery.start) * scale))
        if battery.start == battery.end and b > 1:
            # Equal endpoints imply a * charge = b * discharge with coprime a and b.
            blocks = _integer(model, 0, power * len(prices) // b)
            model.addConstr(sum(charges) == b * blocks)
    else:
        sqrt_eta = battery.efficiency.sqrt()
        a_value = max(prices) / sqrt_eta
        b_value = min(sqrt_eta * min(prices), a_value)
        carry = model.addVariable(lb=-hi.kHighsInf, ub=hi.kHighsInf)
        denom = D(b) * sqrt_eta
        model.addConstr(carry <= float(a_value / denom) * previous)
        model.addConstr(carry <= float(b_value / denom) * previous)
        objective += carry
    vectors = {"output_share": shares, "battery_mw": actions} if producer else {"net_mw": actions}
    return objective, vectors, order


def _model():
    model = hi.Highs()
    for key, value in {
        "output_flag": False,
        "threads": 1,
        "random_seed": 0,
        "mip_rel_gap": 0.0,
        "mip_abs_gap": 0.0,
        "mip_feasibility_tolerance": 1e-8,
    }.items():
        if model.setOptionValue(key, value) == hi.HighsStatus.kError:
            raise BenchmarkUnavailable(f"solver rejected {key}")
    return model


def _solve(model, deadline, expr, sense):
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise BenchmarkUnavailable("benchmark time limit reached")
    model.setOptionValue("time_limit", remaining)
    model.setObjective(expr, sense)
    status = model.run()
    if status != hi.HighsStatus.kOk or model.getModelStatus() != hi.HighsModelStatus.kOptimal:
        raise BenchmarkUnavailable(model.modelStatusToString(model.getModelStatus()))
    return model.getInfo().objective_function_value


@fixed_context
def shift_load(scenario, usual, forecast, *, time_limit=10):
    """Plan a private load comparison with the same work and boundary loads.

    Only the forecast belongs here. This is a candidate schedule, never a
    certified hindsight benchmark or a submission to a public round.
    """
    n, minutes = dimensions(scenario)
    prices = series(forecast, n, "forecast")
    asset = asset_model(scenario)
    if not isinstance(asset, Consumer) or project(scenario, usual) != usual:
        raise ValueError("usual load must be an executable consumer schedule")
    original = [int(D(v) / GRID) for v in usual["load_mw"]]
    deadline = monotonic() + time_limit
    model = _model()
    objective, _, loads = _consumer_problem(model, scenario, asset, prices, minutes)
    model.addConstr(sum(loads) == sum(original))
    model.addConstr(loads[0] == original[0])
    model.addConstr(loads[-1] == original[-1])
    optimum = _solve(model, deadline, objective, hi.ObjSense.kMaximize)
    # Within a tied forecast, prefer fewer changes to the customer's load.
    model.addConstr(objective >= optimum)
    deviations = []
    for load, target in zip(loads, original, strict=True):
        delta = model.addVariable(lb=0)
        model.addConstr(delta >= load - target)
        model.addConstr(delta >= target - load)
        deviations.append(delta)
    _solve(model, deadline, sum(deviations), hi.ObjSense.kMinimize)
    shifted = [round(model.val(v)) for v in loads]
    plan = {"scenario": scenario["id"], "load_mw": [wire(D(x) * GRID) for x in shifted]}
    if (
        sum(shifted) != sum(original)
        or shifted[0] != original[0]
        or shifted[-1] != original[-1]
        or project(scenario, plan) != plan
    ):
        raise BenchmarkUnavailable("load comparison failed the execution check")
    return plan


@fixed_context
def best(scenario, prices, generation=None, *, lexicographic=False, time_limit=90):
    """Prove the maximal executable profit. Baselines also request a unique optimal plan."""
    n, minutes = dimensions(scenario)
    price = series(prices, n, "prices")
    asset = asset_model(scenario)
    deadline = monotonic() + time_limit
    if isinstance(asset, Consumer) and asset.target_ticks is None:
        if not asset.requirement or enforce_load(scenario) or asset.value <= max(price):
            unconstrained = _flexible_load(scenario, asset, price, minutes)
            energy = sum(map(D, unconstrained["load_mw"])) * minutes / 60
            if energy >= asset.requirement:
                return unconstrained
        full = floor_grid(asset.high)
        if (
            asset.value > max(price)
            and full >= asset.low
            and abs(full - asset.start) * 60 <= asset.ramp * minutes
            and full * minutes * n > asset.requirement * 60
        ):
            plan = {"scenario": scenario["id"], "load_mw": [wire(full)] * n}
            profit = settle(scenario, plan, price)["profit"]
            certify(scenario, asset, price, None, minutes, plan, profit, lexicographic, deadline)
            return plan
    elif not isinstance(asset, Consumer) and n >= 23:
        try:
            result = battery_benchmark(scenario, asset, price, generation, minutes, deadline)
        except ValueError as exc:
            raise BenchmarkUnavailable(str(exc)) from exc
        if result is not None:
            plan, proved = result
            replay = settle(scenario, plan, price, generation)
            field = "net_mw" if scenario["template"] == "storage" else "battery_mw"
            if replay["actions"][field] != plan[field]:
                raise BenchmarkUnavailable("settlement changed an optimized battery action")
            if abs(Fraction(replay["profit"]) - proved) > Fraction(1, 10**22):
                raise BenchmarkUnavailable("exact battery benchmark disagrees with settlement")
            return plan
    model = _model()
    if isinstance(asset, Consumer):
        objective, vectors, order = _consumer_problem(model, scenario, asset, price, minutes)
    else:
        objective, vectors, order = _battery_problem(
            model, scenario, asset, price, generation, minutes
        )

    opt = _solve(model, deadline, objective, hi.ObjSense.kMaximize)
    if abs(opt - model.getInfo().mip_dual_bound) > 1e-5:
        raise BenchmarkUnavailable("optimality bound disagrees with computed objective")
    if lexicographic:
        model.addConstr(objective >= opt)
        for action in order:
            value = _solve(model, deadline, action, hi.ObjSense.kMinimize)
            model.addConstr(action == round(value))
        # Last constraint invalidates the solver's current solution.
        _solve(model, deadline, objective, hi.ObjSense.kMaximize)
    plan = {"scenario": scenario["id"]}
    for field, variables in vectors.items():
        plan[field] = [wire(D(round(model.val(v))) * GRID) for v in variables]
    actual = settle(scenario, plan, price, generation)["profit"]
    expected = D(str(opt)) * minutes * GRID / 60
    if isinstance(asset, Consumer) and asset.target_ticks is not None:
        expected += asset.value * asset.target_ticks * minutes * GRID / 60
    if abs(actual - expected) > D("0.0000005"):
        raise BenchmarkUnavailable(
            f"solver/replay mismatch: expected {expected}, replayed {actual}"
        )
    try:
        certify(scenario, asset, price, generation, minutes, plan, actual, lexicographic, deadline)
    except ValueError as exc:
        raise BenchmarkUnavailable(str(exc)) from exc
    return plan


def _time(value):
    dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(dt, datetime) or dt.tzinfo is None:
        raise ValueError("historical replay requires an offset-aware timestamp")
    return dt.astimezone(UTC)


def _zone(value):
    if not isinstance(value, str):
        return value
    return ZoneInfo(value)


def map_intervals(source_start, target_start, source_count, target_count, minutes, timezone):
    """Match repeated wall-clock intervals by occurrence across DST changes."""
    zone = _zone(timezone)
    if zone is None:
        raise ValueError("market timezone is required for historical replay")
    start = _time(source_start)
    target = _time(target_start)
    groups = defaultdict(list)

    def clock(dt):
        local = dt.astimezone(zone)
        return local.hour * 60 + local.minute

    step = timedelta(minutes=minutes)
    for i in range(source_count):
        groups[clock(start + step * i)].append(i)
    order = sorted(groups)
    seen = defaultdict(int)
    index = []
    for i in range(target_count):
        k = clock(target + step * i)
        source_key = k if k in groups else next((v for v in order if v > k), order[0])
        occurrences = groups[source_key]
        index.append(occurrences[min(seen[k], len(occurrences) - 1)])
        seen[k] += 1
    return index


@fixed_context
def baseline(
    scenario,
    historical_prices,
    historical_generation=None,
    *,
    historical_start=None,
    timezone=None,
    time_limit=90,
):
    """Replay the optimal plan for a certified completed historical market day."""
    source = dict(scenario, intervals=len(historical_prices))
    if historical_start is not None:
        source["start"] = historical_start
    if historical_start is None:
        if source["intervals"] != scenario["intervals"]:
            raise ValueError(
                "different day lengths require historical starting time and market timezone"
            )
        indices = range(source["intervals"])
    else:
        indices = map_intervals(
            historical_start,
            scenario["start"],
            source["intervals"],
            scenario["intervals"],
            scenario["interval_minutes"],
            timezone,
        )
    if "target_energy_mwh" in scenario:
        return best(
            scenario,
            [historical_prices[i] for i in indices],
            lexicographic=True,
            time_limit=time_limit,
        )
    previous = best(
        source, historical_prices, historical_generation, lexicographic=True, time_limit=time_limit
    )
    proposal = {"scenario": scenario["id"]}
    for key, values in previous.items():
        if key != "scenario":
            proposal[key] = [values[i] for i in indices]
    return project(scenario, proposal)


@fixed_context
def private_candidate(scenario, forecast, generation=None, *, time_limit=10):
    """Optimize a private recommendation without certifying a public benchmark."""
    if scenario.get("source") != "private":
        raise ValueError("private forecast required")
    n, minutes = dimensions(scenario)
    prices = series(forecast, n, "forecast")
    asset = asset_model(scenario)
    model = _model()
    if isinstance(asset, Consumer):
        objective, columns, _ = _consumer_problem(model, scenario, asset, prices, minutes)
    else:
        objective, columns, _ = _battery_problem(
            model, scenario, asset, prices, generation, minutes
        )
    model.setOptionValue("time_limit", float(time_limit))
    if scenario["template"] == "storage":
        # Project the continuous net dispatch onto the battery's executable grid.
        model.setOptionValue("solve_relaxation", True)
    if "target_energy_mwh" not in scenario:
        model.setOptionValue("mip_rel_gap", 0.0001)
    model.setObjective(objective, hi.ObjSense.kMaximize)
    model.run()
    if model.getInfo().primal_solution_status != hi.SolutionStatus.kSolutionStatusFeasible:
        raise BenchmarkUnavailable("no feasible private forecast within the time limit")
    proposal = {
        field: [wire(D(round(model.val(v))) * GRID) for v in variables]
        for field, variables in columns.items()
    }
    return project(scenario, proposal)

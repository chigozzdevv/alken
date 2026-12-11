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
    target = float(consumer.requirement * 60 / (minutes * GRID))
    total = sum(loads)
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
    actions, shares, order = [], [], []
    objective = model.expr()
    for i, price in enumerate(prices):
        c = _integer(model, 0, power)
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


@fixed_context
def best(scenario, prices, generation=None, *, lexicographic=False, time_limit=90):
    """Prove the maximal executable profit. Baselines also request a unique optimal plan."""
    n, minutes = dimensions(scenario)
    price = series(prices, n, "prices")
    asset = asset_model(scenario)
    deadline = monotonic() + time_limit
    if n >= 48 and not isinstance(asset, Consumer):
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
    if isinstance(asset, Consumer):
        objective, vectors, order = _consumer_problem(model, scenario, asset, price, minutes)
    else:
        objective, vectors, order = _battery_problem(
            model, scenario, asset, price, generation, minutes
        )

    def solve(expr, sense):
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise BenchmarkUnavailable("benchmark time limit reached")
        model.setOptionValue("time_limit", remaining)
        model.setObjective(expr, sense)
        status = model.run()
        if status != hi.HighsStatus.kOk or model.getModelStatus() != hi.HighsModelStatus.kOptimal:
            raise BenchmarkUnavailable(model.modelStatusToString(model.getModelStatus()))
        return model.getInfo().objective_function_value

    opt = solve(objective, hi.ObjSense.kMaximize)
    if abs(opt - model.getInfo().mip_dual_bound) > 1e-5:
        raise BenchmarkUnavailable("optimality bound disagrees with computed objective")
    if lexicographic:
        model.addConstr(objective >= opt)
        for action in order:
            value = solve(action, hi.ObjSense.kMinimize)
            model.addConstr(action == round(value))
        # Last constraint invalidates the solver's current solution.
        solve(objective, hi.ObjSense.kMaximize)
    plan = {"scenario": scenario["id"]}
    for field, variables in vectors.items():
        plan[field] = [wire(D(round(model.val(v))) * GRID) for v in variables]
    actual = settle(scenario, plan, price, generation)["profit"]
    expected = D(str(opt)) * minutes * GRID / 60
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
    previous = best(
        source, historical_prices, historical_generation, lexicographic=True, time_limit=time_limit
    )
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
    proposal = {"scenario": scenario["id"]}
    for key, values in previous.items():
        if key != "scenario":
            proposal[key] = [values[i] for i in indices]
    return project(scenario, proposal)

"""Conservative cashflow bounds for offline public incentive evaluation."""

from alken.simulator.model import (
    ONE,
    ZERO,
    Consumer,
    D,
    asset_model,
    dimensions,
    fixed_context,
    number,
    series,
)


def _consumer_floor(model, prices, hours):
    def linear(value):
        return sum(min(model.low * (value - p), model.high * (value - p)) for p in prices) * hours

    peak = max(prices)
    normal = linear(model.value)
    makeup = linear(peak) + model.requirement * (model.value - peak)
    # The shortfall payoff is the maximum of the two lines when value exceeds peak.
    return max(normal, makeup) if model.value >= peak else min(normal, makeup)


def _battery_floor(model, prices, hours):
    efficiency = model.efficiency.sqrt()
    buy = max(prices) / efficiency
    sell = min(efficiency * min(prices), buy)

    def bound(reference):
        # Subtract reference times inventory change from each action and add it back at close.
        running = (
            sum(
                min(ZERO, p - model.wear - reference / efficiency, reference * efficiency - p)
                for p in prices
            )
            * model.power
            * hours
        )
        closing = min(
            ZERO,
            (reference - buy) * model.start,
            (sell - reference) * (model.capacity - model.start),
        )
        return running + closing

    return max(bound(r) for r in (ZERO, sorted(prices)[len(prices) // 2], buy, sell))


@fixed_context
def profit_floor(scenario, prices, generation=None):
    """Relax interval coupling to bound every executable public plan from below."""
    if scenario["source"] not in ("synthetic", "customer"):
        raise ValueError("Expected a public scenario")
    n, minutes = dimensions(scenario)
    model = asset_model(scenario)
    prices = series(prices, n, "prices")
    hours = minutes / 60
    if isinstance(model, Consumer):
        floor = _consumer_floor(model, prices, hours)
    else:
        floor = _battery_floor(model, prices, hours)
        if scenario["template"] == "producer":
            asset = scenario["asset"]
            output = series(generation, n, "available generation")
            if min(output) < 0 or max(output) > number(asset["capacity_mw"]):
                raise ValueError("Invalid generation")
            credit = number(asset["production_credit_per_mwh"])
            floor += (
                sum(min(ZERO, (p + credit) * y) for p, y in zip(prices, output, strict=True))
                * hours
            )
    return floor - max(ONE, abs(floor)) * D("1e-24")

"""Produce executable plans and settle the exact actions identified by a delivery."""

from .model import (
    GRID,
    MODEL_VERSION,
    ONE,
    ZERO,
    Battery,
    Consumer,
    asset_model,
    clip,
    dimensions,
    enforce_load,
    fixed_context,
    number,
    series,
    wire,
    wire_values,
)


def _proposal(scenario, proposal):
    count, mins = dimensions(scenario)
    name = scenario.get("template")
    keys = {
        "storage": ("net_mw",),
        "producer": ("output_share", "battery_mw"),
        "consumer": ("load_mw",),
    }.get(name)
    if not keys or not isinstance(proposal, dict) or set(proposal) - {"scenario", *keys}:
        raise ValueError("unexpected proposal fields")
    if "scenario" in proposal and proposal["scenario"] != scenario.get("id"):
        raise ValueError("proposal references a different scenario")
    return mins, asset_model(scenario), [wire_values(proposal, k, count) for k in keys]


def _battery_run(battery, requests, minutes, producer=None):
    inventory = battery.start * battery.scale
    actions, generation = [], []
    for t, request in enumerate(requests):
        low, high = battery.bounds(inventory, minutes)
        if producer is not None:
            available, shares, connection, grid = producer
            requested_gen = available[t] * shares[t]
            low = max(low, -connection - requested_gen)
            if not grid:
                low = max(low, -requested_gen)
            high = min(high, connection)
        action = clip(request, low, high)
        if producer is not None:
            generation.append(min(requested_gen, connection - action))
        actions.append(action)
        inventory = battery.advance(inventory, action, minutes)
    if battery.end is not None and inventory != battery.end * battery.scale:
        raise ValueError("plan violates the required terminal energy")
    return actions, generation, inventory


@fixed_context
def project(scenario, proposal):
    """Project a wire proposal from the scenario's frozen starting inputs."""
    mins, model, columns = _proposal(scenario, proposal)
    plan = {"scenario": scenario["id"]}
    if scenario["template"] == "producer":
        # Actual generation is not known at delivery. Retain the conditional request.
        plan["output_share"] = [wire(clip(q, ZERO, ONE)) for q in columns[0]]
        plan["battery_mw"] = [wire(clip(q, -model.power, model.power)) for q in columns[1]]
    elif isinstance(model, Battery):
        power, _, _ = _battery_run(model, columns[0], mins)
        plan["net_mw"] = list(map(wire, power))
    else:
        ramp = model.ramp * mins / 60
        previous = model.start
        power = []
        for request in columns[0]:
            previous = clip(
                request, max(model.low, previous - ramp), min(model.high, previous + ramp)
            )
            power.append(previous)
        total = sum(power)
        if model.target_ticks is not None and total != model.target_ticks * GRID:
            raise ValueError("The schedule must match the daily energy target exactly.")
        if enforce_load(scenario) and total * mins < model.requirement * 60:
            raise ValueError("plan does not supply required daily energy")
        plan["load_mw"] = list(map(wire, power))
    return plan


@fixed_context
def available_generation(scenario, regional_output, historical_output):
    count, _ = dimensions(scenario)
    if scenario.get("template") != "producer":
        raise ValueError("generation applies only to producers")
    observations = series(regional_output, count, "regional output")
    if not historical_output:
        raise ValueError("historical generation reference missing")
    history = [number(v) for v in historical_output]
    reference = max(history)
    if reference <= 0 or min(history + observations) < 0:
        raise ValueError("generation reference or observation invalid")
    capacity = number(scenario["asset"]["capacity_mw"])
    return [capacity * min(ONE, v / reference) for v in observations]


@fixed_context
def settle(
    scenario,
    plan,
    prices,
    generation=None,
    *,
    contracted_mwh=None,
    contract_prices=None,
    balancing_mwh=None,
):
    """Replay a projected plan. Cashflows are Decimal in the market currency."""
    mins, model, columns = _proposal(scenario, plan)
    if project(scenario, plan) != {**plan, "scenario": scenario["id"]}:
        raise ValueError("settlement requires the projected plan")
    n = len(columns[0])
    price = series(prices, n, "prices")
    grid_energy = []
    wear = terminal = production_credit = value = shortfall = shortfall_cost = ZERO
    result = {"simulated": True, "model_version": MODEL_VERSION}
    if isinstance(model, Consumer):
        load = columns[0]
        grid_energy = [-x * mins / 60 for x in load]
        consumption = sum(load) * mins / 60
        value = consumption * model.value
        shortfall = max(ZERO, model.requirement - consumption)
        shortfall_cost = shortfall * (max(price) - model.value)
        actions = {"load_mw": list(map(wire, load))}
    else:
        producer = None
        if scenario["template"] == "producer":
            gen = series(generation, n, "available generation")
            asset = scenario["asset"]
            if min(gen) < 0 or max(gen) > number(asset["capacity_mw"]):
                raise ValueError("available generation outside installed capacity")
            producer = (gen, columns[0], number(asset["connection_mw"]), asset["grid_charging"])
        power, retained, inventory = _battery_run(model, columns[-1], mins, producer)
        generation_power = retained if retained else [ZERO] * n
        exported = [x + y for x, y in zip(power, generation_power, strict=True)]
        grid_energy = [x * mins / 60 for x in exported]
        wear = sum(max(x, ZERO) for x in power) * mins * model.wear / 60
        delta_energy = (inventory - model.start * model.scale) / model.scale
        a = max(price) / model.efficiency.sqrt()
        b = min(model.efficiency.sqrt() * min(price), a)
        terminal = (a if delta_energy < 0 else b) * delta_energy
        if producer:
            production_credit = (
                sum(retained) * mins * number(asset["production_credit_per_mwh"]) / 60
            )
            actions = {
                "battery_mw": list(map(wire, power)),
                "generation_mw": retained,
                "export_mw": exported,
            }
        else:
            actions = {"net_mw": list(map(wire, power))}
        result["end_energy_mwh"] = inventory / model.scale
    has_position = contracted_mwh is not None
    if (
        contract_prices is not None
        and not has_position
        or balancing_mwh is not None
        and not has_position
    ):
        raise ValueError("a contract position is required for customer settlement adjustments")
    is_gb = scenario["market"].lower() == "gb"
    if (has_position or balancing_mwh is not None) and not is_gb:
        raise ValueError("position-specific cashflows currently require the GB settlement model")
    if has_position and scenario.get("source") != "private":
        raise ValueError("public GB benchmarks always assume zero contracts")
    contract = series(contracted_mwh, n, "contracted_mwh") if has_position else [ZERO] * n
    adjust = series(balancing_mwh, n, "balancing_mwh") if balancing_mwh is not None else [ZERO] * n
    imbalance = [a - b - c for a, b, c in zip(grid_energy, contract, adjust, strict=True)]
    residual = sum(v * p for v, p in zip(imbalance, price, strict=True))
    contract_cash = ZERO
    if contract_prices is not None:
        cp = series(contract_prices, n, "contract prices")
        contract_cash = sum(v * p for v, p in zip(contract, cp, strict=True))
    partial = has_position and contract_prices is None
    energy_cash = None if partial else residual + contract_cash
    basis = "product-price"
    if is_gb:
        basis = (
            "zero-contract-imbalance-benchmark"
            if not has_position
            else ("imbalance-component-only" if partial else "contract-and-imbalance")
        )
    result.update(
        actions=actions,
        grid_mwh=grid_energy,
        wear=wear,
        terminal=terminal,
        production_credit=production_credit,
        consumption_value=value,
        shortfall=shortfall,
        shortfall_cost=shortfall_cost,
        energy_cashflow=energy_cash,
        settlement_basis=basis,
        profit=None
        if partial
        else energy_cash + value + production_credit + terminal - wear - shortfall_cost,
    )
    if is_gb:
        result.update(
            imbalance_mwh=imbalance,
            imbalance_cashflow=residual,
            contract_cashflow=None if partial else contract_cash,
        )
    return result

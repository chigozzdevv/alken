"""Pre-commit checks for discretionary demand, cycling losses and wind export limits."""

import json
from datetime import timedelta

from .evaluation import read_series
from .markets.history import aligned, editions
from .rounds import as_day, get
from .simulator import project, settle
from .simulator.model import fixed_context, floor_grid, number, wire


def _load(s, plan, prices):
    high = wire(floor_grid(number(s["asset"]["max_mw"])))
    full = project(s, {"load_mw": [high] * s["intervals"]})
    value = number(s["asset"]["value_per_mwh"])
    cuts = [number(a) - number(b) for a, b in zip(full["load_mw"], plan["load_mw"], strict=True)]
    margins = [cut * (price - value) for cut, price in zip(cuts, prices, strict=True)]
    gain = sum(x for x in margins if x > 0)
    loss = -sum(x for x in margins if x < 0)
    if gain >= loss:
        return plan
    # Shrink discretionary cuts in proportion to how much of their cost was recovered.
    requests = [
        wire(floor_grid(number(load) - cut * gain / loss))
        for load, cut in zip(full["load_mw"], cuts, strict=True)
    ]
    return project(s, {"load_mw": requests})


def _recent(s, archive, before, location, kind, count):
    r = get(s["round"])
    prior = editions(archive, s, r.mechanism, location, kind, min(before, r.commit_at))
    days = sorted(prior, reverse=True)[:count]
    if len(days) < count or r.day - as_day(days[0]) > timedelta(days=3):
        return []
    result = []
    for day in days:
        rows = json.loads(archive.read(prior[day][1]))
        values = read_series(s, rows, day, generation=kind != "price")
        result.append(aligned(s, rows[0]["interval_start"], values))
    return result


def _wind(s, plan, archive, before, prices):
    asset = s["asset"]
    history = _recent(s, archive, before, asset["generation_region"], "wind", 30)
    if not history:
        return plan
    peak = max(map(max, history))
    if peak <= 0:
        return plan
    capacity = number(asset["capacity_mw"])
    latest = [capacity * (v / peak) for v in history[0]]
    # Stress each interval at its nearest-rank 90th percentile across 30 days.
    high = [capacity * (sorted(column)[26] / peak) for column in zip(*history, strict=True)]
    idle = project(s, {"output_share": plan["output_share"], "battery_mw": ["0.000"] * len(prices)})

    def advantage(generation):
        dispatched = settle(s, plan, prices, generation)["profit"]
        return dispatched - settle(s, idle, prices, generation)["profit"]

    stress = advantage(high)
    return idle if stress < 0 and stress + advantage(latest) < 0 else plan


@fixed_context
def protect(s, plan, archive, *, before=None):
    if s["market"] not in {"caiso", "miso"} or "target_energy_mwh" in s:
        return plan
    asset = s["asset"]
    load = s["template"] == "consumer" and number(asset["min_energy_mwh"]) == 0
    wind = s["template"] == "producer" and asset["plant"] == "wind"
    storage = s["template"] == "storage" and s["product"] == "da"
    if not (load or wind or storage) or "end_energy_mwh" in asset.get("battery", asset):
        return plan
    cutoff = before or get(s["round"]).commit_at
    recent = _recent(s, archive, cutoff, s["location"], "price", 1)
    if not recent:
        return plan
    prices = recent[0]
    if storage:
        if settle(s, plan, prices)["profit"] < 0:
            return project(s, {"net_mw": ["0.000"] * s["intervals"]})
        return plan
    return _wind(s, plan, archive, cutoff, prices) if wind else _load(s, plan, prices)

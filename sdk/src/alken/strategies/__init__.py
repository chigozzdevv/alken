"""Independent public and private planning strategies for the Alken miner."""

import logging
from datetime import date
from math import ceil

import numpy as np

from ..dispatch_risk import protect
from ..simulator import project, settle
from .dispatch import schedule
from .forecast import profiles, ridge, seasonal


def _robust(s, prices, generation):
    """Select by average and lower-quartile profit across historical market days."""
    output = np.median(generation, axis=0) if generation is not None else None
    candidates = np.quantile(prices, (0.25, 0.5, 0.75), axis=0)
    actions = []
    if s["template"] == "storage":
        actions.append(project(s, {"net_mw": ["0.000"] * s["intervals"]}))
    elif s["template"] == "producer":
        actions.append(
            project(
                s,
                {
                    "battery_mw": ["0.000"] * s["intervals"],
                    "output_share": ["1.000"] * s["intervals"],
                },
            )
        )
    for profile in [prices[-1], *candidates]:
        plan = schedule(s, profile, output)
        if plan not in actions:
            actions.append(plan)

    def value(plan):
        outcomes = [
            settle(s, plan, p.tolist(), generation[i].tolist() if generation is not None else None)[
                "profit"
            ]
            for i, p in enumerate(prices)
        ]
        count = ceil(len(outcomes) / 4)
        return sum(outcomes) / len(outcomes) + sum(sorted(outcomes)[:count]) / count

    return max(actions, key=value)


def _plan(scenarios, archive, method, adjust):
    results, cache = [], {}

    def history(s, location, kind):
        key = (s["round"], s["market"], location, kind)
        if key not in cache:
            cache[key] = profiles(s, archive, location, kind)
        return cache[key]

    for s in scenarios:
        try:
            prices = history(s, s["location"], "price")
            days = sorted(prices)
            generation = None
            if s["template"] == "producer":
                asset = s["asset"]
                output = history(s, asset["generation_region"], asset["plant"])
                days = sorted(prices.keys() & output.keys())
                if days:
                    generation = np.stack([output[d] for d in days]) * float(asset["capacity_mw"])
            if not days:
                continue
            matrix = np.stack([prices[d] for d in days])
            if method == _robust:
                plan = _robust(s, matrix, generation)
            else:
                target = date.fromisoformat(s["day"])
                forecast = method(days, matrix, target)
                output = None
                if generation is not None:
                    output = np.clip(
                        method(days, generation, target), 0, float(asset["capacity_mw"])
                    )
                plan = schedule(s, forecast, output)
            results.append(adjust(s, plan, archive))
        except (ValueError, ArithmeticError, np.linalg.LinAlgError) as exc:
            logging.getLogger(__name__).warning("Plan unavailable for %s: %s", s["id"], exc)
    return results


def statistical(scenarios, archive, *, adjust=protect):
    return _plan(scenarios, archive, seasonal, adjust)


def learned(scenarios, archive, *, adjust=protect):
    return _plan(scenarios, archive, ridge, adjust)


def risk_aware(scenarios, archive, *, adjust=protect):
    return _plan(scenarios, archive, _robust, adjust)

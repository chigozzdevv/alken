"""Public reference planner using only pre-commit market history."""

import logging
from datetime import datetime

from alken.rounds import MARKETS, get, intervals
from alken.markets.history import historical_inputs
from alken.scoring import baseline


def plan(scenarios, history):
    """History keyed by scenario ID, with complete prior prices, start and optional scaled generation."""
    schedules = []
    for scenario in scenarios:
        item = history.get(scenario["id"])
        if item is None:
            continue
        if scenario.get("source") not in {"synthetic", "customer"}:
            raise ValueError("the public miner cannot process private scenarios")

        historical = datetime.fromisoformat(item["start"])
        opening = datetime.fromisoformat(scenario["start"])
        available = datetime.fromisoformat(item["available_at"])
        if available.utcoffset() is None or available >= get(scenario["round"]).commit_at:
            raise ValueError("reference planner requires history available before commit")
        if historical.utcoffset() is None or historical >= opening:
            raise ValueError("history must precede the target operating day")
        try:
            proposal = baseline(
                scenario,
                item["prices"],
                item.get("generation"),
                historical_start=historical,
                timezone=MARKETS[scenario["market"]].timezone,
            )
        except (ValueError, ArithmeticError) as exc:
            logging.getLogger(__name__).warning(
                "Skipping public scenario %s: %s", scenario["id"], exc
            )
            continue
        schedules.append(proposal)
    return schedules


def plan_from_archive(scenarios, archive):
    history = {}
    for s in scenarios:
        r = get(s["round"])
        try:
            item = historical_inputs(archive, s, r.mechanism, r.commit_at)
        except (KeyError, ValueError, ArithmeticError) as exc:
            logging.getLogger(__name__).warning(
                "Invalid historical evidence for %s: %s", s["id"], exc
            )
            continue
        if item is None:
            continue
        opening = intervals(item["source_day"], s["market"], r.mechanism)[0]
        history[s["id"]] = {
            **item,
            "start": opening.isoformat(),
            "available_at": item["published_at"].isoformat(),
        }
    return plan(scenarios, history)

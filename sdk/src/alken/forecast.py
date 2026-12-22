"""Price and generation forecasts using complete pre-commit operator reports."""

import json
from datetime import date, timedelta
from decimal import Decimal
from statistics import median

from .evaluation import read_series
from .markets.history import editions, historical_inputs
from .reference import plan_from_archive as reference
from .rounds import MARKETS, get, intervals
from .scoring import BenchmarkUnavailable, best, map_intervals
from .scoring.optimizer import private_candidate
from .simulator import project


def aligned(s, start, values):
    indices = map_intervals(
        start,
        s["start"],
        len(values),
        s["intervals"],
        s["interval_minutes"],
        MARKETS[s["market"]].timezone,
    )
    return [values[i] for i in indices]


def _load_scale(target, profiles, typical):
    """Limit curtailment from stale high prices after a sustained price drop."""
    latest = profiles[0][0]
    if len(profiles) < 3 or not 1 <= (target - latest).days <= 2:
        return Decimal(1)
    if any((latest - day).days != i for i, (day, _) in enumerate(profiles[:3])):
        return Decimal(1)
    levels = [median(prices) for _, prices in profiles[:3]]
    seasonal = median(map(median, typical))
    if min(levels) <= 0 or max(levels) >= seasonal:
        return Decimal(1)
    return max(Decimal("0.5"), levels[0] / seasonal)


def blend(target, profiles, *, flexible_load=False):
    """Combine recent prices with a typical profile for the same kind of day."""
    recent = profiles[0][1]
    comparable = [
        prices for day, prices in profiles if (day.weekday() < 5) == (target.weekday() < 5)
    ]
    typical = comparable[:5] if len(comparable) >= 2 else [p for _, p in profiles[:5]]
    scale = _load_scale(target, profiles, typical) if flexible_load else Decimal(1)
    seasonal = map(median, zip(*typical, strict=True))
    return [
        ((latest + (price * scale if price > 0 else price)) / 2).quantize(Decimal("0.01"))
        for latest, price in zip(recent, seasonal, strict=True)
    ]


def predict(s, archive, *, historical=False):
    r = get(s["round"])
    if historical:
        snapshots = []
        for offset in range(2, 10):
            day = r.day - timedelta(days=offset)
            name = f"{s['market']}/{r.mechanism}/{s['location']}/price/{day}"
            report = archive.latest(name)
            if report:
                snapshots.append((day, report["digest"]))
    else:
        prior = editions(archive, s, r.mechanism, s["location"], "price", r.commit_at)
        snapshots = [
            (date.fromisoformat(day), prior[day][1]) for day in sorted(prior, reverse=True)[:10]
        ]
    if not snapshots:
        return None
    profiles = []
    for day, revision in snapshots:
        rows = json.loads(archive.read(revision))
        profiles.append((day, aligned(s, rows[0]["interval_start"], read_series(s, rows, day))))
    return blend(r.day, profiles, flexible_load=s["template"] == "consumer")


def storage_plan(s, archive, *, historical=False):
    if s["template"] != "storage":
        return None
    prices = predict(s, archive, historical=historical)
    if prices is None:
        return None
    width = 60 // s["interval_minutes"]
    hourly = [sum(prices[t : t + width]) / width for t in range(0, len(prices), width)]
    try:
        schedule = best(dict(s, intervals=len(hourly), interval_minutes=60), hourly, time_limit=8)
    except BenchmarkUnavailable:
        return None
    return project(s, {"net_mw": [v for v in schedule["net_mw"] for _ in range(width)]})


def forecast_plan(s, archive):
    if s["template"] == "storage" and s.get("source") != "private":
        return storage_plan(s, archive)
    prices = predict(s, archive)
    if prices is None:
        return None
    generation = None
    if s["template"] == "producer":
        r = get(s["round"])
        history = historical_inputs(archive, s, r.mechanism, r.commit_at)
        if not history:
            return None
        day = history["source_day"]
        values = history["generation"]
        generation = aligned(s, intervals(day, s["market"], r.mechanism)[0], values)
    try:
        if s.get("source") == "private":
            return private_candidate(s, prices, generation)
        return best(s, prices, generation, time_limit=15)
    except BenchmarkUnavailable:
        return None


def plan_from_archive(scenarios, archive):
    plans = []
    for s in scenarios:
        if s.get("source") not in {"synthetic", "customer"}:
            raise ValueError("the forecast planner accepts only public scenarios")
        plan = forecast_plan(s, archive)
        if plan is not None:
            plans.append(plan)
        else:
            plans.extend(reference([s], archive))
    return plans

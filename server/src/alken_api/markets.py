"""Read complete operating days and preserve the exact revisions used for settlement."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from alken.evaluation import read_series
from alken.markets.history import editions
from alken.rounds import ACTIVE_LOCATIONS, MARKETS, for_market, intervals, on
from alken.simulator import available_generation

from .errors import APIError


def catalog():
    products = {}
    for r in on(datetime.now(UTC).date()):
        for market in r.markets:
            products.setdefault(market, {})[r.mechanism] = (
                60 if r.mechanism == "day-ahead" else MARKETS[market].rt_minutes
            )
    return [
        {
            "market": name,
            "location": ACTIVE_LOCATIONS[name],
            "currency": MARKETS[name].currency,
            "timezone": MARKETS[name].timezone,
            "interval_minutes": products[name],
            "templates": ["storage", "consumer"] + (["producer"] if name == "caiso" else []),
        }
        for name in sorted(products)
    ]


def revision(archive, scenario, mechanism, kind, now):
    market = scenario["market"]
    location = scenario["location"] if kind == "price" else market
    key = "/".join([market, mechanism, location, kind, scenario["day"]])
    meta = archive.latest(key)
    if not meta or datetime.fromisoformat(meta["observed_at"]) > now:
        raise APIError(503, f"complete {kind} report unavailable")
    return {"digest": meta["digest"], "observed_at": meta["observed_at"]}


def snapshot(archive, scenario, mechanism, now):
    manifest = {"price": revision(archive, scenario, mechanism, "price", now)}
    if scenario["template"] == "producer":
        plant = scenario["asset"]["plant"]
        manifest["generation"] = revision(archive, scenario, mechanism, plant, now)
        history = editions(archive, scenario, mechanism, scenario["market"], plant, now)
        if len(history) < 30:
            raise APIError(503, "thirty prior generation days required")
        manifest["history"] = {day: history[day][1] for day in sorted(history, reverse=True)[:30]}
    return manifest


def resolve(archive, scenario, manifest):
    def load(day, digest, generation=False):
        rows = json.loads(archive.read(digest))
        return read_series(scenario, rows, day, generation=generation)

    day = scenario["day"]
    prices = load(day, manifest["price"]["digest"])
    generation = None
    if scenario["template"] == "producer":
        history = manifest["history"]
        if len(history) != 30 or max(history) >= day:
            raise ValueError("invalid generation history")
        reference = [v for date, key in history.items() for v in load(date, key, True)]
        actual = load(day, manifest["generation"]["digest"], True)
        generation = available_generation(scenario, actual, reference)
    return prices, generation


def prices_for_day(archive, market, day, mechanism, now):
    r = for_market(day, market, mechanism)
    times = intervals(day, market, mechanism)
    config = MARKETS[market]
    s = {
        "market": market,
        "location": ACTIVE_LOCATIONS[market],
        "currency": config.currency,
        "day": day,
        "round": r.id,
        "product": "da" if mechanism == "day-ahead" else "rt",
        "interval_minutes": 60 if mechanism == "day-ahead" else config.rt_minutes,
        "template": "prices",
    }
    manifest = snapshot(archive, s, mechanism, now)
    values, _ = resolve(archive, s, manifest)
    result = {
        "market": market,
        "location": s["location"],
        "day": day,
        "mechanism": mechanism,
        "timezone": config.timezone,
        "currency": config.currency,
        "unit": "MWh",
        "interval_minutes": s["interval_minutes"],
        "start": times[0],
        "end": times[-1] + timedelta(minutes=s["interval_minutes"]),
        "prices": values,
        "minimum": min(values),
        "maximum": max(values),
        "average": sum(values) / Decimal(len(values)),
        "negative_intervals": sum(x < 0 for x in values),
        "source": manifest["price"],
    }
    if market == "gb":
        result["attribution"] = (
            "Contains BMRS data © Elexon Limited copyright and database right 2026."
        )
    return result


def latest_prices(archive, market, mechanism, now):
    today = now.astimezone(ZoneInfo(MARKETS[market].timezone)).date()
    for offset in range(8):
        day = (today - timedelta(days=offset)).isoformat()
        try:
            return prices_for_day(archive, market, day, mechanism, now)
        except APIError as exc:
            if exc.status != 503:
                raise
    raise APIError(503, "No complete price report in the past week.")


def calendar(market, day):
    products = [r for r in on(day) if market in r.markets]
    if not products:
        raise ValueError("market is outside the active schedule")
    types = next(item["templates"] for item in catalog() if item["market"] == market)
    return [
        {
            "day": day,
            "market": market,
            "mechanism": r.mechanism,
            "timezone": MARKETS[market].timezone,
            "public_cutoff": r.seed_at,
            "private_cutoff": r.commit_at,
            "delivery_at": r.reveal_at,
            "settlement_checkpoints": {kind: r.checkpoint(kind) for kind in types},
            "intervals": len(intervals(day, market, r.mechanism)),
        }
        for r in products
    ]


def price_history(archive, market, mechanism, start, end, now):
    first = for_market(start, market, mechanism).day
    last = for_market(end, market, mechanism).day
    if not 0 <= (last - first).days < 31:
        raise ValueError("choose a range of 1–31 operating days")
    days = []
    for offset in range((last - first).days + 1):
        day = str(first + timedelta(days=offset))
        try:
            summary = prices_for_day(archive, market, day, mechanism, now)
        except APIError as error:
            if error.status != 503:
                raise
            days.append({"day": day, "status": "unavailable"})
        else:
            summary["intervals"] = len(summary.pop("prices"))
            days.append({**summary, "status": "complete"})
    return days

"""Historical customer comparisons, separate from ranked jobs and delivered plans."""

import json
from datetime import date, timedelta
from threading import BoundedSemaphore
from zoneinfo import ZoneInfo

from alken.evaluation import read_series
from alken.forecast import aligned, blend
from alken.markets.history import editions, historical_inputs
from alken.rounds import MARKETS, for_market, intervals
from alken.scoring import BenchmarkUnavailable
from alken.scoring.optimizer import private_candidate, shift_load
from alken.simulator import MODEL_VERSION, project, settle

from .errors import APIError
from .markets import resolve, snapshot
from .validation import PLANNER_SETTINGS, asset_spec, fields, operating_job

_capacity = BoundedSemaphore(1)


def latest_replay_day(service, owner, asset, mechanism, archive):
    spec = service.asset(owner, asset)
    now = service.clock()
    market = spec["market"]
    today = now.astimezone(ZoneInfo(MARKETS[market].timezone)).date()
    for_market(today, market, mechanism)
    spec["day"] = today.isoformat()
    prices = editions(archive, spec, mechanism, spec["location"], "price", now)
    days = prices.keys()
    if spec["template"] == "producer":
        generation = editions(archive, spec, mechanism, market, spec["asset"]["plant"], now)
        days = days & generation.keys()
    if not days:
        return {"day": None}
    latest = max(days)
    cutoff = (date.fromisoformat(latest) - timedelta(days=1)).isoformat()
    if min(days) >= cutoff:
        return {"day": None}
    if spec["template"] == "producer" and sum(day < cutoff for day in generation) < 30:
        return {"day": None}
    return {"day": latest}


def replay_asset(archive, body, now):
    fields(body, {"spec", "day", "mechanism", "inputs"}, {"usual"})
    spec = asset_spec(body["spec"])
    day, product, inputs = body["day"], body["mechanism"], body["inputs"]
    if not isinstance(inputs, dict) or {"consent", "visibility", *PLANNER_SETTINGS}.intersection(
        inputs
    ):
        raise ValueError("replay does not accept publication or assignment options")
    r, s = operating_job(spec, day, product, inputs, "replay")
    end = intervals(day, s["market"], product)[-1] + timedelta(minutes=s["interval_minutes"])
    if end > now:
        raise APIError(409, "choose a completed operating day")
    if not _capacity.acquire(blocking=False):
        raise APIError(429, "another replay is in progress")
    try:
        return _compare(archive, r, s, now, inputs, body.get("usual"))
    except BenchmarkUnavailable as exc:
        raise APIError(503, "no verified replay schedule available within the time limit") from exc
    finally:
        _capacity.release()


def _compare(archive, r, s, now, inputs, usual):
    # Exclude the entire preceding day because commitment happens before that day ends.
    cutoff = dict(s, day=(r.day - timedelta(days=1)).isoformat())
    history = historical_inputs(archive, cutoff, r.mechanism, now)
    if not history:
        raise APIError(503, "insufficient complete historical reports")
    prices = editions(archive, cutoff, r.mechanism, s["location"], "price", now)
    profiles = []
    sources = {}
    for day in sorted(prices, reverse=True)[:10]:
        sources[day] = prices[day][1]
        rows = json.loads(archive.read(sources[day]))
        values = read_series(s, rows, day)
        profiles.append((date.fromisoformat(day), aligned(s, rows[0]["interval_start"], values)))
    start = intervals(history["source_day"], s["market"], r.mechanism)[0]
    gen = history.get("generation")
    forecast = blend(r.day, profiles)
    estimated = aligned(s, start, gen) if gen else None
    if usual is not None:
        reference = project(s, usual)
        if any(reference[k] != v for k, v in usual.items()):
            raise ValueError("the usual plan exceeds equipment limits")
    else:
        reference = private_candidate(s, aligned(s, start, history["prices"]), estimated)
    if s["template"] == "consumer" and usual is not None:
        plan = shift_load(s, reference, forecast)
    else:
        plan = private_candidate(s, forecast, estimated)
    manifest = snapshot(archive, s, r.mechanism, now)
    actual, generation = resolve(archive, s, manifest)
    contract = {
        k: inputs[k] for k in ("contracted_mwh", "contract_prices", "balancing_mwh") if k in inputs
    }
    return {
        "mode": "historical-asset-replay",
        "simulated": True,
        "model_version": MODEL_VERSION,
        "day": s["day"],
        "mechanism": r.mechanism,
        "market": s["market"],
        "location": s["location"],
        "currency": s["currency"],
        "start": s["start"],
        "interval_minutes": s["interval_minutes"],
        "plan": plan,
        "comparison_plan": reference,
        "comparison_source": "customer" if usual is not None else "historical-forecast",
        "result": settle(s, plan, actual, generation, **contract),
        "comparison": settle(s, reference, actual, generation, **contract),
        "source_manifest": manifest,
        "forecast_price_digests": sources,
        "history_reference": history["reference"],
        "history_policy": "latest archived revisions through D-2, including subsequent corrections",
    }

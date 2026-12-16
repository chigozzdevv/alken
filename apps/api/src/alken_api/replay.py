"""Private, on-demand load trials. Only market reports are cached."""

import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from decimal import Decimal
from threading import BoundedSemaphore
from zoneinfo import ZoneInfo

from alken.evaluation import read_series
from alken.rounds import MARKETS, for_market
from alken.scoring import BenchmarkUnavailable
from alken.scoring.optimizer import shift_load
from alken.simulator import MODEL_VERSION, project, settle
from alken.simulator.model import GRID, wire

from .service import APIError
from .validation import fields, operating_job

MISO = MARKETS["miso"]


def yesterday():
    return (datetime.now(ZoneInfo(MISO.timezone)).date() - timedelta(days=1)).isoformat()


def _kw(value):
    if type(value) is not int or not 0 <= value <= 100_000_000:
        raise ValueError("Use whole, nonnegative kW values up to 100,000,000.")
    return value


def _load(body, day):
    fields(body, {"day", "location", "usual_kw", "min_kw", "max_kw", "step_kw"})
    if body["day"] != day:
        raise APIError(409, "The MISO operating day changed. Reload to use yesterday’s date.")
    if body["location"] not in MISO.locations:
        raise ValueError("Choose a supported MISO hub.")
    low, high, step = map(_kw, (body["min_kw"], body["max_kw"], body["step_kw"]))
    if high == 0 or low > high:
        raise ValueError("Maximum load must be positive and at least the minimum.")
    values = body["usual_kw"]
    if not isinstance(values, list) or len(values) not in (1, 24, 288):
        raise ValueError("Enter one steady load, 24 hourly readings or 288 five-minute readings.")
    kw = [_kw(v) for v in values for _ in range(288 // len(values))]
    if min(kw) < low or max(kw) > high:
        raise ValueError("All usual readings must be within the minimum and maximum load.")
    if any(abs(a - b) > step for a, b in zip(kw, kw[1:])):
        raise ValueError("The usual readings exceed the allowed change per five minutes.")
    spec = {
        "template": "consumer",
        "market": "miso",
        "location": body["location"],
        "asset": {
            "profile": "factory",
            "min_mw": low * GRID,
            "max_mw": high * GRID,
            "ramp_mw_per_hour": step * 12 * GRID,
            # The planner fixes the exact sum of kW ticks, including fractional kWh.
            "min_energy_mwh": 0,
            "value_per_mwh": 0,
        },
    }
    _, scenario = operating_job(
        spec, day, "real-time", {"state_basis": "expected", "start_load_mw": kw[0] * GRID}, "trial"
    )
    usual = project(scenario, {"load_mw": [wire(x * GRID) for x in kw]})
    if [int(Decimal(v) / GRID) for v in usual["load_mw"]] != kw:
        raise ValueError("The usual schedule cannot be followed under these limits.")
    return scenario, usual, kw


class LoadReplay:
    def __init__(self, archive, *, fetch_missing=False):
        self.archive = archive
        self.fetch_missing = fetch_missing
        self.slot = BoundedSemaphore(1)

    def _prices(self, scenario, mechanism):
        day, location = scenario["day"], scenario["location"]
        key = f"miso/{mechanism}/{location}/price/{day}"
        try:
            with closing(sqlite3.connect(self.archive.path)) as db:
                row = db.execute(
                    """SELECT digest FROM observations WHERE series=?
                       ORDER BY observed DESC, id DESC LIMIT 1""",
                    (key,),
                ).fetchone()
            if row:
                revision = row[0]
            elif self.fetch_missing and os.getenv("MISO_API_PRICING_SUBSCRIPTION_KEY"):
                revision = self.archive.fetch("miso", mechanism, day, location=location)["digest"]
            else:
                raise ValueError("missing report")
            rows = json.loads(self.archive.read(revision))
            if mechanism == "day-ahead":
                scenario = dict(
                    scenario,
                    round=for_market(day, "miso", mechanism).id,
                    product="da",
                    interval_minutes=60,
                    intervals=24,
                )
            return read_series(scenario, rows, day), revision
        except Exception as exc:
            # Never send a transport error, upstream URL or raw report to the browser.
            raise APIError(
                503,
                f"Complete {mechanism} prices are unavailable for {location} on {day}. "
                "Try again later or choose another hub.",
            ) from exc

    def run(self, body):
        s, usual, kw = _load(body, yesterday())
        if not self.slot.acquire(blocking=False):
            raise APIError(429, "Another replay is in progress. Try again shortly.")
        try:
            hourly, da_digest = self._prices(s, "day-ahead")
            plan = shift_load(s, usual, [p for p in hourly for _ in range(12)])
            actual, rt_digest = self._prices(s, "real-time")
            # Compare the two daily charges at the same cent precision as the UI.
            cent = Decimal("0.01")
            before = (-settle(s, usual, actual)["energy_cashflow"]).quantize(cent)
            after = (-settle(s, plan, actual)["energy_cashflow"]).quantize(cent)
        except BenchmarkUnavailable as exc:
            raise APIError(503, "The planner could not verify a schedule in time.") from exc
        finally:
            self.slot.release()
        proposed = [int(Decimal(x) / GRID) for x in plan["load_mw"]]
        shifted = sum(max(0, a - b) for a, b in zip(kw, proposed, strict=True))
        return {
            "mode": "historical-load-replay",
            "model_version": MODEL_VERSION,
            "day": s["day"],
            "market": s["market"],
            "location": s["location"],
            "interval_minutes": s["interval_minutes"],
            "start": s["start"],
            "usual_kw": kw,
            "planned_kw": proposed,
            "energy_kwh": format(Decimal(sum(kw)) / 12, ".3f"),
            "shifted_kwh": format(Decimal(shifted) / 12, ".3f"),
            "usual_cost_usd": format(before, ".2f"),
            "planned_cost_usd": format(after, ".2f"),
            "savings_usd": format(before - after, ".2f"),
            "price_digests": {"day_ahead": da_digest, "real_time": rt_digest},
        }

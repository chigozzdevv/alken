"""Retain public MISO five-minute ex-post observations before the rolling file changes."""

import json
import sqlite3
import zlib
from collections import defaultdict
from contextlib import closing
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import requests

from alken.rounds import ACTIVE_LOCATIONS, MARKETS, intervals

from . import IncompleteSeries, utc_text

BASE = "https://public-api.misoenergy.org/api/MarketPricing/GetRealTimeFiveMinExPost/"
ZONE = ZoneInfo(MARKETS["miso"].timezone)
STEP = timedelta(minutes=5)


def download(report):
    response = requests.get(BASE + report, timeout=(8, 35), allow_redirects=False)
    if response.status_code != 200:
        raise IncompleteSeries(f"MISO {report} returned HTTP {response.status_code}")
    return response.content


def points(body, location):
    try:
        return _points(body, location)
    except IncompleteSeries:
        raise
    except (ArithmeticError, IndexError, KeyError, TypeError, ValueError) as exc:
        raise IncompleteSeries("invalid MISO report") from exc


def _points(body, location):
    report = json.loads(body, parse_float=Decimal)
    if report["headers"][:3] != ["INTERVAL", "CPNODE", "LMP"] or not isinstance(
        report["data"], list
    ):
        raise IncompleteSeries("unexpected MISO columns")
    result = {}
    for row in report["data"]:
        if not isinstance(row, list) or len(row) < 3:
            raise IncompleteSeries("invalid MISO row")
        if row[1] != location:
            continue
        end = datetime.fromisoformat(row[0])
        if end.tzinfo or end.minute % 5 or end.second or end.microsecond:
            raise IncompleteSeries("invalid MISO interval boundary")
        start = end.replace(tzinfo=ZONE).astimezone(UTC) - STEP
        value = Decimal(str(row[2]))
        if not value.is_finite() or start in result:
            raise IncompleteSeries("invalid or duplicate MISO interval")
        result[start] = value
    if not result:
        raise IncompleteSeries("hub absent from MISO report")
    return result


def _save(archive, now, kind, body, rows):
    table = "miso_current" if kind == "Current" else "miso_rolling"
    ref = archive.put(body)
    location = ACTIVE_LOCATIONS["miso"]
    with closing(sqlite3.connect(archive.path)) as db, db:
        db.execute(f"""CREATE TABLE IF NOT EXISTS {table}(
            location TEXT, start TEXT, price TEXT, digest TEXT, PRIMARY KEY(location,start))""")
        db.executemany(
            f"""INSERT INTO {table} VALUES(?,?,?,?)
            ON CONFLICT(location,start) DO UPDATE SET price=excluded.price,digest=excluded.digest""",
            [(location, utc_text(t), str(p), ref) for t, p in rows.items()],
        )
        db.execute(f"DELETE FROM {table} WHERE start < ?", (utc_text(now - timedelta(days=4)),))


def _saved(archive, location, first, last):
    saved = {}
    with closing(sqlite3.connect(archive.path)) as db:
        for kind in ("Current", "Rolling"):
            table = "miso_" + kind.lower()
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
                continue
            for start, price, ref in db.execute(
                f"SELECT start,price,digest FROM {table} WHERE location=? AND start BETWEEN ? AND ?",
                (location, utc_text(first), utc_text(last)),
            ):
                t = datetime.fromisoformat(start)
                value = Decimal(price)
                if saved.setdefault(t, (value, kind, ref))[0] != value:
                    raise IncompleteSeries("MISO reports disagree")
    return saved


def capture(archive, now):
    location = ACTIVE_LOCATIONS["miso"]
    body = download("Current")
    rows = points(body, location)
    if len(rows) != 1:
        raise IncompleteSeries("expected one current MISO interval")
    start = next(iter(rows))
    if not start + STEP <= now < start + timedelta(hours=2):
        raise IncompleteSeries("stale or unfinished MISO interval")
    _save(archive, now, "Current", body, rows)


def backfill(archive, now):
    """Rescue skipped intervals while MISO still serves today's rolling report."""
    location = ACTIVE_LOCATIONS["miso"]
    day = now.astimezone(ZONE).date()
    ticks = intervals(day, "miso", "real-time")
    # The midnight interval end belongs to the previous operating day.
    midnight = ticks[0] - STEP
    saved = _saved(archive, location, midnight, now)
    missing = {t for t in [midnight, *ticks] if t + 3 * STEP <= now and t not in saved}
    yesterday = day - timedelta(days=1)
    if midnight in missing and archive.latest(f"miso/real-time/{location}/price/{yesterday}"):
        missing.remove(midnight)
    if not missing:
        return
    body = download("Rolling")
    rows = points(body, location)
    if any(rows[t] != saved[t][0] for t in rows.keys() & saved.keys()):
        raise IncompleteSeries("MISO reports disagree")
    rescued = {t: rows[t] for t in missing & rows.keys()}
    if rescued:
        _save(archive, now, "Rolling", body, rescued)


def _verify(archive, location, prices, needed):
    for (kind, ref), expected in needed.items():
        try:
            rows = points(archive.read(ref), location)
        except (ValueError, KeyError, zlib.error) as exc:
            raise IncompleteSeries("invalid saved MISO report") from exc
        if (kind == "Current" and len(rows) != 1) or not expected <= rows.keys():
            raise IncompleteSeries("saved MISO report differs from its index")
        if any(rows[t] != prices[t] for t in rows.keys() & prices.keys()):
            raise IncompleteSeries("MISO reports disagree")
        yield {"locator": BASE + kind, "sha256": ref}


def recover(archive, day, location, now):
    ticks = intervals(day, "miso", "real-time")
    age = (now.astimezone(ZONE).date() - day).days
    if age not in (1, 2):
        raise IncompleteSeries("MISO recovery requires a recently closed day")
    existing = archive.latest(f"miso/real-time/{location}/price/{day}")
    if existing:
        return existing
    saved = _saved(archive, location, ticks[0], ticks[-1])
    prices = {}
    reports = {}
    if age == 1:
        try:
            body = download("Previous")
        except (OSError, IncompleteSeries):
            pass
        else:
            previous = points(body, location)
            if any((start + STEP).astimezone(ZONE).date() != day for start in previous):
                raise IncompleteSeries("wrong day in MISO Previous")
            prices = {t: previous[t] for t in ticks if t in previous}
            reports["Previous"] = body
    if any(prices[t] != saved[t][0] for t in prices.keys() & saved.keys()):
        raise IncompleteSeries("MISO reports disagree")
    needed = defaultdict(set)
    for t in ticks:
        if t not in prices and t in saved:
            prices[t], kind, ref = saved[t]
            needed[kind, ref].add(t)
    if age == 1 and set(ticks) - prices.keys() == {ticks[-1]}:
        try:
            rolling = download("Rolling")
        except OSError as exc:
            raise IncompleteSeries("MISO midnight close unavailable") from exc
        rows = points(rolling, location)
        if any(rows[t] != prices[t] for t in rows.keys() & prices.keys()):
            raise IncompleteSeries("MISO reports disagree")
        if ticks[-1] in rows:
            prices[ticks[-1]] = rows[ticks[-1]]
            reports["Rolling"] = rolling
    if len(prices) < len(ticks):
        raise IncompleteSeries(f"MISO still missing {len(ticks) - len(prices)} intervals")
    sources = list(_verify(archive, location, prices, needed))
    for kind, report in reports.items():
        sources.append({"locator": BASE + kind, "sha256": archive.put(report)})
    return archive._record("miso", "real-time", day, location, "price", prices.items(), sources)

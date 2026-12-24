"""Retain public MISO five-minute ex-post observations before the rolling file changes."""

import json
import os
import re
import sqlite3
import zlib
from collections import defaultdict
from contextlib import closing
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests

from alken.rounds import ACTIVE_LOCATIONS, MARKETS, as_day, intervals

from . import IncompleteSeries, utc_text

PRICING = "https://apim.misoenergy.org/pricing/v1"
BASE = "https://public-api.misoenergy.org/api/MarketPricing/GetRealTimeFiveMinExPost/"
ZONE = ZoneInfo(MARKETS["miso"].timezone)
STEP = timedelta(minutes=5)
CACHE = {"Previous": "miso_previous", "Rolling": "miso_rolling", "Current": "miso_current"}


def _pricing_query(day, location, ahead):
    product = "day-ahead" if ahead else "real-time"
    params = {"node": location}
    if not ahead:
        params["timeResolution"] = "5min"
    return f"{PRICING}/{product}/{day}/lmp-expost", params


def pricing_report(day, location, ahead, key):
    url, params = _pricing_query(day, location, ahead)
    return requests.get(
        url,
        params=params,
        headers={"Ocp-Apim-Subscription-Key": key},
        allow_redirects=False,
        timeout=(8, 30),
    )


def pricing_points(day, location, ahead, body):
    """One hub fits on one Data Exchange page. Never mix Preliminary and Final."""
    page, records = body["page"], body["data"]
    if (
        page["pageNumber"] != 1
        or page["totalPages"] != 1
        or page["lastPage"] is not True
        or page["totalElements"] != len(records)
        or not records
    ):
        raise IncompleteSeries("incomplete MISO pricing response")
    if not ahead:
        editions = {row["preliminaryFinal"] for row in records}
        if editions not in ({"Preliminary"}, {"Final"}):
            raise IncompleteSeries("mixed or unknown MISO pricing edition")
    product = "day-ahead" if ahead else "real-time"
    ticks = intervals(day, "miso", product)
    step = ticks[1] - ticks[0]
    prices = {}
    for row in records:
        interval = row["timeInterval"]
        if row["node"] != location or interval["resolution"] != ("hourly" if ahead else "5min"):
            raise IncompleteSeries("wrong MISO pricing location or resolution")
        start = datetime.fromisoformat(interval["start"])
        end = datetime.fromisoformat(interval["end"])
        if start.tzinfo or end.tzinfo or start.date() != day or end - start != step:
            raise IncompleteSeries("wrong MISO pricing day or duration")
        tick = start.replace(tzinfo=ZONE).astimezone(UTC)
        price = Decimal(str(row["lmp"]))
        if not price.is_finite() or tick in prices:
            raise IncompleteSeries("invalid or duplicate MISO price")
        prices[tick] = price
    if prices.keys() != set(ticks):
        raise IncompleteSeries("incomplete MISO pricing day")
    return [(t, prices[t]) for t in ticks]


def record_pricing(archive, day, location, body):
    """Validate a complete original Data Exchange response before archiving it."""
    day = as_day(day)
    try:
        rows = pricing_points(day, location, False, json.loads(body, parse_float=Decimal))
    except IncompleteSeries:
        raise
    except (ArithmeticError, KeyError, TypeError, ValueError) as exc:
        raise IncompleteSeries("invalid MISO pricing report") from exc
    url, params = _pricing_query(day, location, False)
    sources = [{"locator": f"{url}?{urlencode(params)}", "sha256": archive.put(body)}]
    return archive._record("miso", "real-time", day, location, "price", rows, sources)


def fetch_recent(archive, day, location, now):
    key = os.getenv("MISO_API_PRICING_SUBSCRIPTION_KEY")
    if not key:
        return recover(archive, day, location, now)
    try:
        response = pricing_report(day, location, False, key)
        if response.status_code != 200:
            raise IncompleteSeries(f"MISO pricing returned HTTP {response.status_code}")
        return record_pricing(archive, day, location, response.content)
    except (OSError, IncompleteSeries) as exc:
        reason = str(exc) if isinstance(exc, IncompleteSeries) else type(exc).__name__
    try:
        return recover(archive, day, location, now)
    except IncompleteSeries as exc:
        raise IncompleteSeries(f"{reason}. Public recovery failed: {exc}") from exc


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


def _rows(body):
    """Decode the public report a row at a time instead of retaining every node."""
    text = body.decode("utf-8-sig") if isinstance(body, bytes) else body
    decode = json.JSONDecoder(parse_float=Decimal).raw_decode
    space = re.compile(r"[ \t\r\n]*").match

    def skip(i, token):
        i = space(text, i).end()
        if text[i] != token:
            raise IncompleteSeries("invalid MISO report")
        return space(text, i + 1).end()

    i = skip(0, "{")
    fields = set()
    while True:
        name, i = decode(text, i)
        if not isinstance(name, str) or name in fields:
            raise IncompleteSeries("duplicate MISO field")
        fields.add(name)
        i = skip(i, ":")
        if name == "data":
            i = skip(i, "[")
            if text[i] != "]":
                while True:
                    row, i = decode(text, i)
                    yield row
                    i = space(text, i).end()
                    if text[i] == "]":
                        break
                    i = skip(i, ",")
            i += 1
        else:
            value, i = decode(text, i)
            if name == "headers" and value[:3] != ["INTERVAL", "CPNODE", "LMP"]:
                raise IncompleteSeries("unexpected MISO columns")
        i = space(text, i).end()
        if text[i] == "}":
            break
        i = skip(i, ",")
    if not {"headers", "data"} <= fields or skip(i, "}") != len(text):
        raise IncompleteSeries("invalid MISO report")


def _points(body, location):
    result = {}
    for row in _rows(body):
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


def _save(archive, now, location, kind, body, rows):
    table = CACHE[kind]
    ref = archive.put(body)
    with closing(sqlite3.connect(archive.path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(f"""CREATE TABLE IF NOT EXISTS {table}(
            location TEXT, start TEXT, price TEXT, digest TEXT, PRIMARY KEY(location,start))""")
        for t, p in rows.items():
            previous = db.execute(
                f"SELECT price FROM {table} WHERE location=? AND start=?", (location, utc_text(t))
            ).fetchone()
            if previous and Decimal(previous[0]) != Decimal(p):
                raise IncompleteSeries("MISO reports disagree")
        db.executemany(
            f"INSERT OR IGNORE INTO {table} VALUES(?,?,?,?)",
            [(location, utc_text(t), str(p), ref) for t, p in rows.items()],
        )
        db.execute(f"DELETE FROM {table} WHERE start < ?", (utc_text(now - timedelta(days=4)),))


def _saved(archive, location, first, last):
    saved = {}
    with closing(sqlite3.connect(archive.path)) as db:
        for kind, table in CACHE.items():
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
    _save(archive, now, location, "Current", body, rows)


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
        return 0
    body = download("Rolling")
    rows = points(body, location)
    _rescue(archive, now, location, "Rolling", body, rows, saved, missing)
    return len(missing - rows.keys())


def _rescue(archive, now, location, kind, body, rows, saved, missing):
    if any(rows[t] != saved[t][0] for t in rows.keys() & saved.keys()):
        raise IncompleteSeries("MISO reports disagree")
    rescued = {t: rows[t] for t in missing & rows.keys()}
    if rescued:
        _save(archive, now, location, kind, body, rescued)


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


def _repair_reports(age, missing, close, now):
    # The publisher can rotate either report late at midnight.
    near_rotation = now.astimezone(ZONE).hour == 0
    if age == 1:
        if missing - {close}:
            yield "Previous"
        if close in missing or (missing and near_rotation):
            yield "Rolling"
    elif close in missing or (missing and near_rotation):
        yield "Previous"


def recover(archive, day, location, now):
    ticks = intervals(day, "miso", "real-time")
    age = (now.astimezone(ZONE).date() - day).days
    if age not in (1, 2):
        raise IncompleteSeries("MISO recovery requires a recently closed day")
    existing = archive.latest(f"miso/real-time/{location}/price/{day}")
    if existing:
        return existing
    saved = _saved(archive, location, ticks[0], ticks[-1])
    missing = set(ticks) - saved.keys()
    for kind in _repair_reports(age, missing, ticks[-1], now):
        if not missing:
            break
        try:
            body = download(kind)
            rows = points(body, location)
        except (OSError, IncompleteSeries):
            continue
        end_days = {(t + STEP).astimezone(ZONE).date() for t in rows}
        if len(end_days) != 1 or not missing.intersection(rows):
            continue
        _rescue(archive, now, location, kind, body, rows, saved, missing)
        del body
        saved = _saved(archive, location, ticks[0], ticks[-1])
        missing = set(ticks) - saved.keys()
    if missing:
        raise IncompleteSeries(
            f"MISO still missing {len(missing)} interval{'s' if len(missing) != 1 else ''}, "
            f"first start {utc_text(min(missing))}"
        )
    prices, needed = {}, defaultdict(set)
    for t in ticks:
        prices[t], kind, ref = saved[t]
        needed[kind, ref].add(t)
    sources = list(_verify(archive, location, prices, needed))
    return archive._record("miso", "real-time", day, location, "price", prices.items(), sources)

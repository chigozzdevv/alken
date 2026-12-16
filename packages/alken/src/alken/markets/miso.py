"""Retain public MISO five-minute ex-post observations before the rolling file changes."""

import json
import sqlite3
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
    report = json.loads(body, parse_float=Decimal)
    if report["headers"][:3] != ["INTERVAL", "CPNODE", "LMP"]:
        raise IncompleteSeries("unexpected MISO columns")
    result = {}
    for row in report["data"]:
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


def capture(archive, now):
    location = ACTIVE_LOCATIONS["miso"]
    body = download("Current")
    rows = points(body, location)
    if len(rows) != 1:
        raise IncompleteSeries("expected one current MISO interval")
    start, price = next(iter(rows.items()))
    if not start + STEP <= now < start + timedelta(hours=2):
        raise IncompleteSeries("stale or unfinished MISO interval")
    ref = archive.put(body)
    with closing(sqlite3.connect(archive.path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS miso_current(
            location TEXT, start TEXT, price TEXT, digest TEXT, PRIMARY KEY(location,start))""")
        db.execute(
            """INSERT INTO miso_current VALUES(?,?,?,?)
            ON CONFLICT(location,start) DO UPDATE SET price=excluded.price,digest=excluded.digest""",
            (location, utc_text(start), str(price), ref),
        )
        db.execute("DELETE FROM miso_current WHERE start < ?", (utc_text(now - timedelta(days=4)),))


def recover(archive, day, location, now):
    ticks = intervals(day, "miso", "real-time")
    if day != now.astimezone(ZONE).date() - timedelta(days=1):
        raise IncompleteSeries("MISO Previous is only available for yesterday")
    with closing(sqlite3.connect(archive.path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='miso_current'").fetchone():
            raise IncompleteSeries("no saved MISO observations")
        saved = {
            datetime.fromisoformat(t): (Decimal(p), ref)
            for t, p, ref in db.execute(
                "SELECT start,price,digest FROM miso_current WHERE location=? AND start BETWEEN ? AND ?",
                (location, utc_text(ticks[0]), utc_text(ticks[-1])),
            )
        }
    if not saved:
        raise IncompleteSeries("no saved MISO observations for this hub and day")
    body = download("Previous")
    previous = points(body, location)
    if any(t.astimezone(ZONE).date() != day for t in (start + STEP for start in previous)):
        raise IncompleteSeries("wrong day in MISO Previous")
    prices = {t: previous[t] for t in ticks if t in previous}
    if any(prices[t] != saved[t][0] for t in prices.keys() & saved.keys()):
        raise IncompleteSeries("MISO reports disagree")
    sources = []
    if ticks[-1] not in saved and ticks[-1] not in prices:
        rolling = download("Rolling")
        close = points(rolling, location).get(ticks[-1])
        if close is not None:
            prices[ticks[-1]] = close
            sources.append({"locator": BASE + "Rolling", "sha256": archive.put(rolling)})
    missing = [t for t in ticks if t not in prices]
    if any(t not in saved for t in missing):
        raise IncompleteSeries(
            f"MISO still missing {sum(t not in saved for t in missing)} intervals"
        )
    for t in missing:
        price, ref = saved[t]
        if points(archive.read(ref), location) != {t: price}:
            raise IncompleteSeries("saved MISO report differs from its index")
        prices[t] = price
        sources.append({"locator": BASE + "Current", "sha256": ref})
    sources.append({"locator": BASE + "Previous", "sha256": archive.put(body)})
    return archive._record("miso", "real-time", day, location, "price", prices.items(), sources)

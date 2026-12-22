"""Compare MISO's consolidated display with the settlement feed without mixing products."""

import argparse
import hashlib
import json
import sqlite3
import zlib
from contextlib import closing
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import requests
from alken.markets import Archive, IncompleteSeries, utc_text
from alken.markets.miso import STEP, ZONE, _saved
from alken.rounds import ACTIVE_LOCATIONS, for_market, intervals

URL = "https://public-api.misoenergy.org/api/MarketPricing/GetLmpConsolidatedTable"
HUB = ACTIVE_LOCATIONS["miso"]


def observation(body, now):
    try:
        table = json.loads(body, parse_float=Decimal)["LMPData"]
        end = datetime.strptime(table["RefId"], "%d-%b-%Y - Interval %H:%M EST")
        end = end.replace(tzinfo=ZONE).astimezone(UTC)
        prices = table["FiveMinLMP"]
        if (
            end.minute % 5
            or not end <= now < end + timedelta(minutes=15)
            or prices["HourAndMin"] != end.astimezone(ZONE).strftime("%H:%M")
        ):
            raise ValueError
        (row,) = [p for p in prices["PricingNode"] if p["name"] == HUB]
        price = Decimal(str(row["LMP"]))
        if not price.is_finite():
            raise ValueError
        return end - STEP, price
    except (ArithmeticError, KeyError, TypeError, ValueError) as exc:
        raise IncompleteSeries("invalid or stale MISO consolidated observation") from exc


def retain(db, body, now):
    start, price = observation(body, now)
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS snapshots (
            start TEXT, price TEXT, observed TEXT, digest TEXT, body BLOB,
            PRIMARY KEY(start,price))""")
        db.execute(
            "INSERT OR IGNORE INTO snapshots VALUES(?,?,?,?,?)",
            (
                utc_text(start),
                str(price),
                utc_text(now),
                hashlib.sha256(body).hexdigest(),
                zlib.compress(body),
            ),
        )
        db.execute("DELETE FROM snapshots WHERE start < ?", (utc_text(now - timedelta(days=4)),))
    return start


def coverage(db, archive, day, now):
    ticks = intervals(day, "miso", "real-time")
    due = {t for t in ticks if t + 3 * STEP <= now}
    prices = _saved(archive, HUB, ticks[0], ticks[-1])
    missing = due - prices.keys()
    seen, conflicts = {}, set()
    for stamp, raw in db.execute(
        "SELECT start,price FROM snapshots WHERE start BETWEEN ? AND ?",
        (utc_text(ticks[0]), utc_text(ticks[-1])),
    ):
        t, price = datetime.fromisoformat(stamp), Decimal(raw)
        if t not in due:
            continue
        if seen.setdefault(t, price) != price or (t in prices and prices[t][0] != price):
            conflicts.add(t)
    checkpoint = for_market(day, "miso", "real-time").checkpoint("storage")
    return {
        "day": str(day),
        "due": len(due),
        "public_missing": [utc_text(t) for t in sorted(missing)],
        "display_only": [utc_text(t) for t in sorted(missing & seen.keys() - conflicts)],
        "matching": len((prices.keys() & seen.keys()) - conflicts),
        "conflicts": [utc_text(t) for t in sorted(conflicts)],
        "complete_report": bool(archive.latest(f"miso/real-time/{HUB}/price/{day}")),
        "checkpoint": utc_text(checkpoint),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--display", type=Path, required=True)
    args = parser.parse_args()
    if args.archive.resolve() == args.display.resolve():
        parser.error("Use a separate database for display observations")
    archive = Archive(args.archive, snapshot=True)
    with closing(sqlite3.connect(args.display)) as db:
        response = requests.get(URL, timeout=(6, 16), allow_redirects=False)
        response.raise_for_status()
        now = datetime.now(UTC)
        retain(db, response.content, now)
        today = now.astimezone(ZONE).date()
        for offset in range(3):
            day = today - timedelta(days=offset)
            if now < for_market(day, "miso", "real-time").checkpoint("storage"):
                print(json.dumps(coverage(db, archive, day, now)))


if __name__ == "__main__":
    main()

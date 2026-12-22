"""Fetch and archive operator data. An observation becomes authoritative through certification."""

import hashlib
import json
import sqlite3
import zlib
from contextlib import closing
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from alken.protocol import canonical
from alken.rounds import MARKETS, as_day, intervals

from . import international


class IncompleteSeries(ValueError):
    """The downloaded data do not establish a complete operating day."""


def utc_text(instant):
    if instant.utcoffset() is None:
        raise ValueError("interval start needs a timezone")
    return instant.astimezone(UTC).isoformat().replace("+00:00", "Z")


def normalized(market, mechanism, day, location, series, observations):
    day = as_day(day)
    expected = intervals(day, market, mechanism)
    config = MARKETS[market]
    if series not in {"price", "solar", "wind"}:
        raise ValueError("unknown market series")
    if series == "price" and location not in config.locations:
        raise ValueError("unknown price location")
    if series != "price" and (market not in {"ercot", "caiso"} or location != market):
        raise ValueError("unsupported regional generation source")
    values = {}
    for timestamp, raw in observations:
        key = utc_text(timestamp)
        try:
            val = Decimal(str(raw))
        except InvalidOperation as exc:
            raise IncompleteSeries(f"invalid observation at {key}") from exc
        if not val.is_finite() or (series != "price" and val < 0):
            raise IncompleteSeries(f"invalid value at {key}")
        if key in values and val != values[key]:
            raise IncompleteSeries(f"conflicting observations at {key}")
        values[key] = val
    times = list(map(utc_text, expected))
    if set(values) != set(times):
        raise IncompleteSeries(
            f"expected {len(times)} intervals, found {len(set(values) & set(times))} matching intervals and {len(set(values) - set(times))} unexpected"
        )
    rows = []
    for t in times:
        value = format(values[t], "f")
        value = value.rstrip("0").rstrip(".") if "." in value else value
        value = "0" if values[t].is_zero() else value
        row = dict(
            market=market,
            location=location,
            product="da" if mechanism == "day-ahead" else "rt",
            interval_start=t,
            minutes=60 if mechanism == "day-ahead" else config.rt_minutes,
        )
        if series == "price":
            row.update(price=value, currency=config.currency)
        else:
            row.update(plant=series, generation_mw=value)
        rows.append(row)
    return rows


class Archive:
    """Immutable original responses and normalized day revisions, indexed by digest."""

    def __init__(self, path, *, snapshot=False):
        self.path = Path(path)
        self.snapshot = snapshot
        if snapshot:
            self.path = self.path.resolve(strict=True)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(mode=0o600, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS content (
                    digest TEXT PRIMARY KEY, body BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS observations (
                    id INTEGER PRIMARY KEY, series TEXT NOT NULL, observed TEXT NOT NULL,
                    digest TEXT NOT NULL, sources TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS series_edition ON observations(series,observed,id);
            """)

    def connect(self):
        if self.snapshot:
            return sqlite3.connect(self.path.as_uri() + "?mode=ro&immutable=1", uri=True)
        return sqlite3.connect(self.path)

    def put(self, data):
        digest = hashlib.sha256(data).hexdigest()
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO content VALUES (?,?)", (digest, zlib.compress(data)))
        return digest

    def read(self, digest):
        with closing(self.connect()) as db:
            row = db.execute("SELECT body FROM content WHERE digest=?", (digest,)).fetchone()
        if row is None:
            raise KeyError(digest)
        body = zlib.decompress(row[0])
        if hashlib.sha256(body).hexdigest() != digest:
            raise ValueError("archived content digest mismatch")
        return body

    def fetch(self, market, mechanism, day, *, location=None, series="price"):
        day = as_day(day)
        intervals(day, market, mechanism)
        if series not in {"price", "solar", "wind"}:
            raise ValueError("unknown market series")
        location = location or (MARKETS[market].locations[0] if series == "price" else market)
        if series == "price" and location not in MARKETS[market].locations:
            raise ValueError("unknown market location")
        if series != "price" and (market not in {"caiso", "ercot"} or location != market):
            raise ValueError("unsupported regional generation series")
        sources = []

        def retain(url, body):
            sources.append({"locator": url, "sha256": self.put(body)})

        if market in {"gb", "nem", "wem"}:
            observations = []
            for url in international.reports(market, day, location):
                locator, body = international.fetch_report(url)
                retain(locator, body)
                observations.extend(international.parse(market, day, location, body))
        else:
            if market == "miso" and mechanism == "real-time":
                from . import miso

                now = datetime.now(UTC)
                if (now.astimezone(miso.ZONE).date() - day).days in (1, 2):
                    try:
                        return miso.fetch_recent(self, day, location, now)
                    except IncompleteSeries as exc:
                        from .north_america import Unavailable

                        raise Unavailable(str(exc)) from exc
            from .north_america import rows

            observations = rows(
                market, mechanism, day, series=series, location=location, archive=retain
            )
        return self._record(market, mechanism, day, location, series, observations, sources)

    def fetch_generation(self, day):
        from .north_america import _generation

        day = as_day(day)
        url = f"https://www.caiso.com/outlook/history/{day:%Y%m%d}/fuelsource.csv"
        data = international.download(url)
        sources = [{"locator": url, "sha256": self.put(data)}]
        reports = []
        for mechanism in ("day-ahead", "real-time"):
            ticks = intervals(day, "caiso", mechanism)
            for kind in ("solar", "wind"):
                values = _generation(
                    day, "caiso", kind, ticks, ticks[1] - ticks[0], fuel_report=data
                )
                reports.append(
                    self._record("caiso", mechanism, day, "caiso", kind, values, sources)
                )
        return reports

    def latest(self, name):
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT observed,digest,sources FROM observations WHERE series=? ORDER BY observed DESC,id DESC LIMIT 1",
                (name,),
            ).fetchone()
        if row is None:
            return None
        observed, revision, sources = row
        return {
            "series": name,
            "digest": revision,
            "observed_at": observed,
            "intervals": len(json.loads(self.read(revision))),
            "sources": json.loads(sources),
        }

    def _record(self, market, mechanism, day, location, series, observations, sources):
        rows = normalized(market, mechanism, day, location, series, observations)
        revision = self.put(canonical(rows))
        key = "/".join([market, mechanism, location, series, day.isoformat()])
        observed = utc_text(datetime.now(UTC))
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO observations(series,observed,digest,sources) VALUES (?,?,?,?)",
                (key, observed, revision, json.dumps(sources)),
            )
        return {
            "series": key,
            "digest": revision,
            "observed_at": observed,
            "intervals": len(rows),
            "sources": sources,
            "adapter_version": "alken-markets/1",
        }

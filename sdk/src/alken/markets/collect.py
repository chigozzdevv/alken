"""Collect real operating days for replay or pre-commit preparation."""

import argparse
import csv
import io
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from alken.rounds import ACTIVE_LOCATIONS, MARKETS, as_day, on

from . import Archive


def miso_week(archive, published, body):
    """Stream MISO's weekly zip, keeping only the configured hub."""
    from . import normalized

    location = ACTIVE_LOCATIONS["miso"]
    zone = ZoneInfo(MARKETS["miso"].timezone)
    filename = f"{published:%Y%m%d}_5MIN_LMP"
    days = {published - timedelta(days=i): [] for i in range(14, 7, -1)}
    with ZipFile(io.BytesIO(body)) as report, report.open(filename + ".CSV") as file:
        title = [file.readline().decode().strip() for _ in range(5)]
        if title[1] != f"Published Date {published:%m/%d/%Y}" or title[4].split(",")[:3] != [
            "MKTHOUR_EST",
            "PNODENAME",
            "LMP",
        ]:
            raise ValueError("unexpected MISO weekly report")
        marker = f",{location},".encode()
        for row in csv.reader(line.decode() for line in file if marker in line):
            when = datetime.strptime(row[0], "%m/%d/%Y %H:%M").replace(tzinfo=zone)
            if row[1] != location or when.date() not in days:
                raise ValueError("wrong MISO hub or operating week")
            days[when.date()].append((when, row[2]))
    for day, rows in days.items():
        normalized("miso", "real-time", day, location, "price", rows)
    url = f"https://docs.misoenergy.org/marketreports/{filename}.zip"
    sources = [{"locator": url, "sha256": archive.put(body)}]
    return [
        archive._record("miso", "real-time", day, location, "price", rows, sources)
        for day, rows in days.items()
    ]


def collect(archive, day, days, *, refresh=False, exclude=()):
    def fetch(job):
        market, product, operating = job
        try:
            if product == "generation":
                ids = [
                    f"caiso/{m}/caiso/{kind}/{operating}"
                    for m in ("day-ahead", "real-time")
                    for kind in ("solar", "wind")
                ]
            else:
                ids = [f"{market}/{product}/{ACTIVE_LOCATIONS[market]}/price/{operating}"]
            if not refresh and all(archive.latest(name) for name in ids):
                return {"series": ids, "status": "cached"}
            if product == "generation":
                archive.fetch_generation(operating)
            else:
                archive.fetch(market, product, operating, location=ACTIVE_LOCATIONS[market])
            return {"series": ids, "status": "verified"}
        except (ValueError, KeyError, OSError, ArithmeticError) as exc:
            return {"series": ids, "status": "unavailable", "reason": str(exc)}

    def jobs():
        for offset in range(days + 31):
            operating = day - timedelta(days=offset)
            yield "caiso", "generation", operating
            if offset < days + 2:
                for r in on(operating):
                    for market in r.markets:
                        yield market, r.mechanism, operating

    with ThreadPoolExecutor(max_workers=3) as pool:
        yield from pool.map(fetch, (job for job in jobs() if job not in exclude))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True)
    parser.add_argument("--through", required=True, type=as_day)
    parser.add_argument("--days", type=int, default=1)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument(
        "--miso-week", type=as_day, help="Also collect a finalized MISO report by publication date"
    )
    args = parser.parse_args()
    if args.days < 1:
        parser.error("--days must be positive")
    failed = False
    archive = Archive(args.archive)
    if args.miso_week:
        from .international import download

        url = f"https://docs.misoenergy.org/marketreports/{args.miso_week:%Y%m%d}_5MIN_LMP.zip"
        for item in miso_week(archive, args.miso_week, download(url)):
            print(json.dumps({"series": [item["series"]], "status": "verified"}))
    for report in collect(archive, args.through, args.days, refresh=args.refresh):
        print(json.dumps(report), flush=True)
        failed |= report["status"] == "unavailable"
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())

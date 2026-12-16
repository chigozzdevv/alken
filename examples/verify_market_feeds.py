"""Fetch complete operating days and verify the locally archived rows and original reports."""

import argparse
import json
from pathlib import Path
from urllib.error import URLError

from alken.markets import Archive, IncompleteSeries, utc_text
from alken.rounds import MARKETS, as_day, intervals


def verify(archive, market, mechanism, day, series):
    observation = archive.fetch(market, mechanism, day, series=series)
    rows = json.loads(archive.read(observation["digest"]))
    expected = [utc_text(tick) for tick in intervals(day, market, mechanism)]
    if [row["interval_start"] for row in rows] != expected:
        raise IncompleteSeries("archived timestamps differ from the operating-day calendar")
    if not observation["sources"]:
        raise IncompleteSeries("missing original operator reports")
    for source in observation["sources"]:
        if not archive.read(source["sha256"]):
            raise IncompleteSeries("empty original operator report")
    return observation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", required=True, type=as_day)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument(
        "--markets", nargs="+", choices=sorted(MARKETS), default=("ercot", "spp", "nyiso", "pjm")
    )
    args = parser.parse_args()
    archive = Archive(args.archive)
    failed = False
    for market in dict.fromkeys(args.markets):
        series = ("price", "solar", "wind") if market in {"ercot", "caiso"} else ("price",)
        for mechanism in ("day-ahead", "real-time"):
            if mechanism == "day-ahead" and market in ("gb", "nem", "wem"):
                continue
            for name in series:
                try:
                    item = verify(archive, market, mechanism, args.day, name)
                except (ValueError, URLError) as exc:
                    failed = True
                    item = {
                        "day": args.day.isoformat(),
                        "market": market,
                        "mechanism": mechanism,
                        "series": name,
                        "status": "unavailable",
                        "reason": str(exc),
                    }
                else:
                    item["status"] = "verified"
                print(json.dumps(item, sort_keys=True), flush=True)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())

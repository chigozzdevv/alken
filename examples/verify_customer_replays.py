"""Exercise supported customer templates against a read-only snapshot of operator reports."""

import argparse
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from alken.markets import Archive
from alken.rounds import as_day
from alken_api.backtest import replay_asset
from alken_api.markets import catalog, prices_for_day

BATTERY = {
    "power_mw": 20,
    "energy_mwh": 40,
    "round_trip_efficiency": "0.86",
    "wear_cost_per_mwh": 4,
}
EQUIPMENT = {
    "storage": BATTERY,
    "producer": {
        "plant": "solar",
        "capacity_mw": 100,
        "connection_mw": 80,
        "grid_charging": False,
        "production_credit_per_mwh": 0,
        "generation_region": "caiso",
        "battery": BATTERY,
    },
    "consumer": {
        "profile": "factory",
        "max_mw": 10,
        "min_mw": 2,
        "min_energy_mwh": 120,
        "value_per_mwh": 0,
        "ramp_mw_per_hour": 5,
    },
}


def check(archive, market, day, product, template, now):
    spec = {
        "market": market["market"],
        "location": market["location"],
        "template": template,
        "asset": EQUIPMENT[template],
    }
    inputs = {"start_load_mw": 4} if template == "consumer" else {"start_energy_mwh": 20}
    inputs["state_basis"] = "expected"
    request = {"spec": spec, "day": day, "mechanism": product, "inputs": inputs}
    prices = prices_for_day(archive, spec["market"], day, product, now)
    report = replay_asset(archive, request, now)
    if report["source_manifest"]["price"] != prices["source"]:
        raise ValueError("price revision mismatch")
    count = len(prices["prices"])
    for key in ("plan", "comparison_plan"):
        for field, values in report[key].items():
            if field != "scenario" and len(values) != count:
                raise ValueError("interval count mismatch")
    if not all(report[key]["simulated"] for key in ("result", "comparison")):
        raise ValueError("missing modeled outcome")
    return {"intervals": count, "digest": prices["source"]["digest"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--day", required=True, type=as_day)
    args = parser.parse_args()
    now = datetime.now(UTC)
    failed = 0
    with TemporaryDirectory() as directory:
        path = Path(directory) / "prices.sqlite"
        uri = args.archive.resolve(strict=True).as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as src, closing(sqlite3.connect(path)) as dest:
            src.backup(dest)
        archive = Archive(path)
        for market in catalog():
            for product in market["interval_minutes"]:
                for kind in market["templates"]:
                    row = {
                        "day": str(args.day),
                        "market": market["market"],
                        "mechanism": product,
                        "template": kind,
                    }
                    try:
                        row.update(check(archive, market, str(args.day), product, kind, now))
                        row["status"] = "passed"
                    except Exception as exc:
                        failed += 1
                        row.update(status="failed", reason=str(exc))
                    print(json.dumps(row), flush=True)
    return int(failed > 0)


if __name__ == "__main__":
    raise SystemExit(main())

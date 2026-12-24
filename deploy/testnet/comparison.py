"""Compare recorded public decisions and replay US dispatch changes in isolation."""

import argparse
import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from alken.dispatch_risk import protect
from alken.evaluation import read_series
from alken.markets import Archive
from alken.markets.history import editions
from alken.rounds import as_day, get
from alken.scoring.window import ranking_plan
from alken.simulator import available_generation, settle
from alken.simulator.model import fixed_context

from deploy.testnet.benchmark import STRATEGIES, report
from deploy.testnet.defences import verified_records
from deploy.testnet.trial import campaign_starts
from deploy.testnet.value import outcomes, participants

LEAD_MINUTES = {"m2": 60, "m6": 90, "m7": 80, "m8": 70}


def observations(s, archive):
    r = get(s["round"])
    through = dict(s, day=str(r.day + timedelta(days=1)))

    def series(location, kind, cutoff):
        lookup = editions(archive, through, r.mechanism, location, kind, cutoff)
        revision = lookup[s["day"]][1]
        return read_series(s, json.loads(archive.read(revision)), r.day, generation=kind != "price")

    prices = series(s["location"], "price", r.checkpoint("storage"))
    if s["template"] != "producer":
        return prices, None
    region, kind = s["asset"]["generation_region"], s["asset"]["plant"]
    prior = editions(archive, s, r.mechanism, region, kind, r.commit_at)
    days = sorted(prior, reverse=True)[:30]
    if len(days) < 30:
        raise ValueError("Incomplete generation history")
    history = [
        value
        for day in days
        for value in read_series(s, json.loads(archive.read(prior[day][1])), day, generation=True)
    ]
    generation = series(region, kind, r.checkpoint("producer"))
    return prices, available_generation(s, generation, history)


def replay(row, keys, archive):
    s = row.scenario
    proposed = {}
    for name, key in keys.items():
        issued = row.plans[key].copy()
        issued.pop("executed_battery_mw", None)
        issued.pop("retained_generation_mw", None)
        before = row.commit_time - timedelta(minutes=LEAD_MINUTES[name])
        proposed[key] = issued, protect(s, issued, archive, before=before)

    prices, output = observations(s, archive)
    changes = {}
    for key, (issued, revised) in proposed.items():
        result = settle(s, issued, prices, output)
        if (
            result["profit"] != row.profits[key]
            or ranking_plan(s, issued, result) != row.plans[key]
        ):
            raise ValueError("Original result did not reproduce")
        profit = settle(s, revised, prices, output)["profit"]
        if profit > row.hindsight:
            raise ValueError("Revised result exceeded hindsight")
        changes[key] = profit
    return changes


def summarize(rows, keys):
    if not rows:
        return {"cases": 0}
    records, revised = zip(*rows, strict=True)
    results = {}
    for name, key in keys.items():
        original = [r.profits[key] for r in records]
        changed = [entry[key] for entry in revised]
        results[name] = {
            "original": outcomes(records, original),
            "revised": outcomes(records, changed),
            "improved": sum(b > a for a, b in zip(original, changed, strict=True)),
            "worsened": sum(b < a for a, b in zip(original, changed, strict=True)),
        }
    return {"cases": len(records), "miners": results}


@fixed_context
def dispatch_report(status, left, right, archive, frozen_at):
    if frozen_at.tzinfo is None:
        raise ValueError("Expected timezone for the revision cutoff")
    nodes, registered = participants(status, STRATEGIES)
    miners = {p["hotkey"]: p["uid"] for p in nodes.values()}
    keys = {n: nodes[n]["hotkey"] for n in STRATEGIES}
    cutoff = max(registered[str(miners[k])] for k in keys.values())
    periods = {"historical": [], "forward": []}
    groups = defaultdict(list)
    excluded = {}
    for row in verified_records(status, left, right, miners, registered):
        s = row.scenario
        if row.commit_time <= cutoff or s["market"] not in {"caiso", "miso"}:
            continue
        if not set(keys.values()) <= row.profits.keys():
            excluded[s["id"]] = "missing submission"
            continue
        try:
            revised = replay(row, keys, archive)
        except (KeyError, ValueError, ArithmeticError) as exc:
            excluded[s["id"]] = str(exc)
            continue
        start = row.commit_time - timedelta(minutes=max(LEAD_MINUTES.values()))
        period = "forward" if start > frozen_at else "historical"
        periods[period].append((row, revised))
        groups["/".join((period, s["market"], s["product"], s["template"]))].append((row, revised))
    return {
        "frozen_at": frozen_at.isoformat(),
        "scope": "USD replays of accepted plans with common submissions. Changes use reports "
        "observed before each miner's planning cutoff. Original outcomes must reproduce exactly.",
        "excluded": excluded,
        "groups": {k: summarize(v, keys) for k, v in groups.items()},
        **{period: summarize(rows, keys) for period, rows in periods.items()},
    }


def run(args, expected=None):
    status = json.loads(args.status.read_text())
    first = as_day(status["firstDay"])
    if expected and first != expected:
        raise ValueError("Unexpected report date")
    if args.left.samefile(args.right):
        raise ValueError("Supply both validator reports")
    output = args.output / f"{first}.json"
    if output.exists():
        previous = json.loads(output.read_text())
        if previous["height"] > status["height"]:
            raise ValueError("Stale dashboard snapshot")
        if previous["us_dispatch"]["frozen_at"] != args.frozen_at.isoformat():
            raise ValueError("Cannot change the evaluation cutoff within a report")
        if previous["height"] == status["height"] and not previous["us_dispatch"]["excluded"]:
            return
    result = report(status, registry=args.registry)
    result["first_day"] = str(first)
    result["last_day"] = status["lastDay"]
    result["us_dispatch"] = dispatch_report(
        status,
        json.loads(args.left.read_text()),
        json.loads(args.right.read_text()),
        Archive(args.archive, snapshot=True),
        args.frozen_at,
    )
    tmp = output.with_suffix(".partial")
    tmp.write_text(json.dumps(result, indent=2, allow_nan=False))
    tmp.replace(output)
    print(first, result["cohort"], "US exclusions", len(result["us_dispatch"]["excluded"]))


def compare_campaigns(args):
    if not args.first_day:
        return run(args)
    for start in campaign_starts(args.first_day):
        status = args.status.with_stem(f"{args.status.stem}-{start}")
        if start != args.first_day and not status.exists():
            continue
        paths = vars(args).copy()
        paths["status"] = status
        if start != args.first_day:
            for side in ("left", "right"):
                path = paths[side]
                paths[side] = path.parent / str(start) / path.name
        run(SimpleNamespace(**paths), expected=start)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("status", "registry", "left", "right", "archive", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--frozen-at", type=datetime.fromisoformat, required=True)
    parser.add_argument("--first-day", type=as_day, help="Follow dated trial snapshots")
    compare_campaigns(parser.parse_args())

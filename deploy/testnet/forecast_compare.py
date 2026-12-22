"""Replay M2 public load schedules against the observed testnet results."""

import argparse
import json
from collections import defaultdict
from datetime import datetime, timedelta

from alken.evaluation import read_series
from alken.forecast import aligned, blend
from alken.markets import Archive
from alken.markets.history import editions
from alken.rounds import as_day, get
from alken.scoring import BenchmarkUnavailable, best
from alken.simulator import settle
from alken.simulator.model import fixed_context

from deploy.testnet.value import matched, outcomes, participants


def inputs(s, miner, validator):
    r = get(s["round"])
    prior = editions(
        miner, s, r.mechanism, s["location"], "price", r.commit_at - timedelta(hours=1)
    )
    profiles = []
    for day in sorted(prior, reverse=True)[:10]:
        rows = json.loads(miner.read(prior[day][1]))
        values = read_series(s, rows, day)
        profiles.append((as_day(day), aligned(s, rows[0]["interval_start"], values)))
    through_target = dict(s, day=(r.day + timedelta(days=1)).isoformat())
    reports = editions(
        validator, through_target, r.mechanism, s["location"], "price", r.checkpoint("consumer")
    )
    if not profiles or s["day"] not in reports:
        return None
    actual = read_series(s, json.loads(validator.read(reports[s["day"]][1])), r.day)
    return blend(r.day, profiles), blend(r.day, profiles, flexible_load=True), actual


def activation(value):
    if "T" not in value:
        return as_day(value)
    when = datetime.fromisoformat(value)
    if when.tzinfo is None:
        raise ValueError("Activation time requires an explicit time zone")
    return when


@fixed_context
def report(status, miner, validator, *, since=None, through=None, revised_from=None):
    if since and through and since > through:
        raise ValueError("Inverted operating date range")
    nodes, registered = participants(status, ["m2"])
    if nodes["m2"]["role"] != "forecast":
        raise ValueError("Expected the M2 forecast miner")
    uid = str(nodes["m2"]["uid"])
    prices = {}
    groups = defaultdict(list)
    excluded = defaultdict(list)
    for row in matched(status, registered):
        s = row.scenario
        day = as_day(s["day"])
        if s["template"] != "consumer" or (since and day < since) or (through and day > through):
            continue
        if uid not in row.profits:
            excluded["missing_submission"].append(s["id"])
            continue
        key = s["round"], s["market"], s["location"]
        if key not in prices:
            prices[key] = inputs(s, miner, validator)
        data = prices[key]
        if data is None:
            excluded["missing_reports"].append(s["id"])
            continue
        original, revised, actual = data
        try:
            old = settle(s, best(s, original, time_limit=15), actual)["profit"]
            new = old
            if revised != original:
                new = settle(s, best(s, revised, time_limit=15), actual)["profit"]
        except BenchmarkUnavailable:
            excluded["solver_unavailable"].append(s["id"])
            continue
        boundary = get(s["round"]).commit_at if isinstance(revised_from, datetime) else day
        observed = new if revised_from and boundary >= revised_from else old
        if observed != row.profits[uid]:
            excluded["profit_mismatch"].append(s["id"])
        elif max(old, new) > row.hindsight:
            excluded["inconsistent_hindsight"].append(s["id"])
        else:
            groups[s["currency"]].append((row, old, new))

    comparisons = {}
    for currency, cases in sorted(groups.items()):
        rows, before, after = zip(*cases, strict=True)
        comparisons[currency] = {
            "cases": len(rows),
            "original": outcomes(rows, before),
            "revised": outcomes(rows, after),
            "improved": sum(new > old for _, old, new in cases),
            "worsened": sum(new < old for _, old, new in cases),
        }
    count = sum(map(len, groups.values()))
    return {
        "height": status["height"],
        "since": since.isoformat() if since else None,
        "through": through.isoformat() if through else None,
        "revised_from": revised_from.isoformat() if revised_from else None,
        "matched_loads": count + sum(map(len, excluded.values())),
        "reproduced": count,
        "excluded": dict(excluded),
        "counts": {
            version: {
                key: sum(pair[version][key] for pair in comparisons.values())
                for key in ("wins", "ties", "losses")
            }
            for version in ("original", "revised")
        },
        "currencies": comparisons,
        "method": "Prior M2 prices observed before planning, one hour before commit. "
        "V1 prices observed before the checkpoint. Require exact agreement with M2 profit "
        "for the original forecast until the first revised operating date or commitment.",
        "scope": "Modeled public load comparisons. Matching profit does not verify an identical "
        "schedule. Replay results cannot establish future performance or customer savings.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("status", type=argparse.FileType("r"), help="Public status.json or -")
    parser.add_argument("--miner-archive", required=True, help="M2 market archive snapshot")
    parser.add_argument("--validator-archive", required=True, help="V1 market archive snapshot")
    parser.add_argument("--since", type=as_day, help="First operating date, inclusive")
    parser.add_argument("--through", type=as_day, help="Last operating date, inclusive")
    parser.add_argument(
        "--revised-from",
        type=activation,
        help="First revised operating date or ISO commitment time",
    )
    args = parser.parse_args()
    try:
        result = report(
            json.load(args.status),
            Archive(args.miner_archive, snapshot=True),
            Archive(args.validator_archive, snapshot=True),
            since=args.since,
            through=args.through,
            revised_from=args.revised_from,
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ArithmeticError) as error:
        parser.error(f"Invalid snapshot or selection ({error})")
    print(json.dumps(result, indent=2))

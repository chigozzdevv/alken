"""Replay proposed incentives locally against two public settlement journals."""

import argparse
import json
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from statistics import median

from alken.markets import Archive
from alken.scoring import rank
from alken.scoring.incentives import RULE, evaluate, multiplier, prepare
from alken.scoring.window import ranking_plan
from alken.simulator import project, settle
from alken.simulator.model import D, fixed_context, wire

from deploy.testnet.comparison import observations
from deploy.testnet.dashboard import standings
from deploy.testnet.defences import verified_records, without
from deploy.testnet.value import participants


def _summary(board, miner):
    result = board["stats"][miner]
    return {**result, "credit": board["credits"][miner], "weight": board["weights"][miner]}


def _live(rows, miner, since, kw):
    board = rank(rows, since, **kw)
    return {"score": board["scores"][miner], "weight": board["weights"][miner]}


def _omissions(cases, since, kw, original, miner):
    rows = [c.row for c in cases]
    submitted = [r for r in rows if miner in r.profits]
    by_round = defaultdict(set)
    for row in submitted:
        by_round[row.scenario["round"]].add(row.scenario["id"])
    if not submitted:
        return None
    reference = original["stats"][miner]["score"]
    live_kw = {k: v for k, v in kw.items() if k != "per_market"}
    live = _live(rows, miner, since, live_kw)
    tests = {"live": live}
    for kind, sets in (
        ("single", [{r.scenario["id"]} for r in submitted]),
        ("round", list(by_round.values())),
    ):
        score_gains, weight_gains, shares = [], [], []
        for ids in sets:
            result = evaluate(cases, since, omit={miner: ids}, **kw)
            shares.append(result["weights"][miner])
            if reference is not None and result["stats"][miner]["score"] > reference:
                score_gains.append(sorted(ids))
            if result["weights"][miner] > original["weights"][miner]:
                weight_gains.append(sorted(ids))
        tests[kind] = {
            "tested": len(sets),
            "score_gains": score_gains,
            "weight_gains": weight_gains,
            "zero_after_positive": shares.count(0) if original["weights"][miner] > 0 else 0,
            "median_weight": median(shares),
        }
    # Changing one miner cannot change the other miners' pre-sharing economic scores.
    live_gains = 0
    if live["score"] is not None:
        for row in submitted:
            if row.profits[miner] - row.baseline >= row.baseline - row.hindsight:
                continue
            removed = [without(r, miner) if r is row else r for r in rows]
            score = rank(removed, {miner: since[miner]}, **live_kw)["scores"][miner]
            live_gains += score > live["score"]
    latest = max(by_round)
    ids = by_round[latest]
    missing = [without(r, miner) if r.scenario["id"] in ids else r for r in rows]
    tests["live_single_score_gains"] = live_gains
    tests["latest_round_removed"] = {
        "round": latest,
        "live": _live(missing, miner, since, live_kw),
        "hard": _summary(evaluate(cases, since, omit={miner: ids}, graduated=False, **kw), miner),
        "graduated": _summary(evaluate(cases, since, omit={miner: ids}, **kw), miner),
    }
    return tests


def _variant(row, source, target, prices, output):
    s = row.scenario
    proposal = {}
    for field in ("net_mw", "load_mw", "battery_mw", "output_share"):
        if field in row.plans[source]:
            proposal[field] = [
                wire((D(x) * D("0.999")).quantize(D("0.001"))) for x in row.plans[source][field]
            ]
    plan = project(s, proposal)
    result = settle(s, plan, prices, output)
    return replace(
        row,
        profits={**row.profits, target: result["profit"]},
        plans={**row.plans, target: ranking_plan(s, plan, result)},
    )


def _copies(cases, inputs, since, kw, source, target, original):
    def totals(board):
        return {
            "combined_credit": sum(board["credits"][k] for k in (source, target)),
            "strongest_raw": max(board["stats"][k]["raw"] for k in (source, target)),
            "combined_weight": sum(board["weights"][k] for k in (source, target)),
        }

    changed = []
    modified = paired = identical = 0
    for case in cases:
        row = case.row
        if not {source, target} <= row.plans.keys():
            changed.append(case)
            continue
        paired += 1
        identical += row.plans[source] == row.plans[target]
        prices, output = inputs[row.scenario["id"]]
        variant = _variant(row, source, target, prices, output)
        modified += variant.plans[target] != row.plans[source]
        changed.append(prepare(variant, prices, output))
    return {
        "paired": paired,
        "identical_plans": identical,
        "original": totals(original),
        "perturbed_plans": modified,
        "scaled_to_99_9_percent": totals(evaluate(changed, since, **kw)),
    }


@fixed_context
def report(status, left, right, archive, *, per_market=False):
    nodes, registered = participants(status, ("m2", "m4"))
    keys = {p["hotkey"]: p["uid"] for p in nodes.values()}
    since = {key: registered[str(uid)] for key, uid in keys.items()}
    rows = list(verified_records(status, left, right, keys, registered))
    day = datetime.fromtimestamp(status["blockTime"], UTC).date()
    if not rows or standings(rows, keys, status["registrations"], day) != status["leaderboard"]:
        raise ValueError("No matching public standings")
    window = [r for r in rows if str(day - timedelta(days=13)) <= r.scenario["day"] <= str(day)]
    inputs = {r.scenario["id"]: observations(r.scenario, archive) for r in window}
    cases = [prepare(r, *inputs[r.scenario["id"]]) for r in window]
    result = {
        "rule": RULE,
        "per_market": per_market,
        "scope": "Offline comparison on matched public scenarios. Every accepted profit and "
        "physical action must reproduce. Tests remove one submission or one submitted round "
        "for one miner at a time. Weights are hypothetical and precede chain consensus.",
        "height": status["height"],
        "as_of": str(day),
        "matched": len(rows),
        "window": len(window),
        "accepted": sum(len(r.profits) for r in window),
        "reliability_factors": {str(i): multiplier(D(i) / 100) for i in (80, 85, 90, 94, 95, 100)},
        "mechanisms": {},
    }
    for mechanism, product in (("day-ahead", "da"), ("real-time", "rt")):
        subset = [c for c in cases if c.row.scenario["product"] == product]
        kw = dict(as_of=day, mechanism=mechanism, owner="owner", per_market=per_market)
        base = evaluate(subset, since, **kw)
        data = {}
        for name, node in sorted(nodes.items()):
            miner = node["hotkey"]
            data[name] = {
                "candidate": _summary(base, miner),
                "tests": _omissions(subset, since, kw, base, miner),
            }
        result["mechanisms"][mechanism] = {
            "miners": data,
            "forecast_and_clone": _copies(
                subset, inputs, since, kw, nodes["m2"]["hotkey"], nodes["m4"]["hotkey"], base
            ),
        }
    checks = [
        info["tests"]
        for data in result["mechanisms"].values()
        for info in data["miners"].values()
        if info["tests"]
    ]
    result["live_single_score_gains"] = sum(t["live_single_score_gains"] for t in checks)
    for kind in ("single", "round"):
        result[kind] = {
            "tested": sum(t[kind]["tested"] for t in checks),
            "score_gains": sum(len(t[kind]["score_gains"]) for t in checks),
            "weight_gains": sum(len(t[kind]["weight_gains"]) for t in checks),
        }
    return result


def _decimal(value):
    if isinstance(value, Decimal):
        return float(value)
    raise TypeError("Unexpected report value")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for path in ("status", "left", "right"):
        parser.add_argument(path, type=Path)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument(
        "--per-market",
        action="store_true",
        help="Calculate positive reward credit separately in each market",
    )
    args = parser.parse_args()
    try:
        if args.left.samefile(args.right):
            raise ValueError("Supply both validator reports")
        data = report(
            *(json.loads(path.read_text()) for path in (args.status, args.left, args.right)),
            Archive(args.archive, snapshot=True),
            per_market=args.per_market,
        )
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as exc:
        parser.error(f"Invalid evidence ({exc})")
    print(json.dumps(data, default=_decimal, indent=2, allow_nan=False))

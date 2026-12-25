"""Replay public planner selection against fixed strategies at each original cutoff."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import UTC, datetime
from functools import cache
from pathlib import Path

from alken.chain.signing import public_key
from alken.rounds import as_day, get
from alken.scoring import rank
from alken.simulator.model import fixed_context
from alken_api.selection import CHECK_TTL, POLICY, _value, candidates

from deploy.testnet.dashboard import archive_identity
from deploy.testnet.insights import STRATEGIES
from deploy.testnet.trial import campaign, planned_slots
from deploy.testnet.value import matched, money, outcomes, participants
from deploy.testnet.verify_delivery import registry_reader


def archived_history(root, status):
    paths = sorted((root / str(as_day(status["firstDay"]))).glob("*.json"))
    if not paths:
        raise ValueError("No snapshots for this campaign")
    for path in paths:
        prior = json.loads(path.read_text())
        at = prior["observedAt"]
        stamp, key = archive_identity(prior, at)
        if path.name != f"{stamp}-{key}.json":
            raise ValueError(f"Snapshot time or evidence changed in {path.name}")
        if at < status["updated"] and prior["height"] < status["height"]:
            yield prior


def evidence(status, history, nodes, registered):
    archives = {}
    for prior in history:
        at = prior.get("observedAt", prior["updated"])
        if not (
            prior["firstDay"] == status["firstDay"]
            and prior["height"] < status["height"]
            and prior["blockTime"] <= prior["updated"] <= at < status["updated"]
            and at not in archives
        ):
            raise ValueError("Expected distinct earlier snapshots from the same campaign")
        old, since = participants(prior)
        if any(
            node not in nodes
            or nodes[node]["hotkey"] != p["hotkey"]
            or nodes[node]["uid"] != p["uid"]
            or registered[str(p["uid"])] != since[str(p["uid"])]
            for node, p in old.items()
        ) or any(status["roundSeeds"].get(k) != seed for k, seed in prior["roundSeeds"].items()):
            raise ValueError("Campaign identities or seeds changed")
        archives[at] = matched(prior, since), since
    return archives


def selector(archives, nodes, cohort):
    @cache
    def ranking(at, mechanism):
        rows, registrations = archives[at]
        return rank(
            rows,
            registrations,
            as_of=datetime.fromtimestamp(at, UTC).date(),
            mechanism=mechanism,
            owner="owner",
        )

    @cache
    def order(round_id, market, template):
        r = get(round_id)
        cutoff = r.commit_at.timestamp()
        at = max((t for t in archives if t < cutoff), default=None)
        if at is None:
            return None
        board = ranking(at, r.mechanism)
        pair = market, template
        qualified = []
        for node, uid in cohort.items():
            if uid not in board["eligible"] or pair not in board["pairs"][uid]:
                continue
            row = {
                "eligible": True,
                "rule": board["rule"],
                "score": board["pairs"][uid][pair],
                "metrics": board["metrics"][uid][pair],
            }
            score = _value(row, (r.mechanism, *pair), cutoff, "balanced", None, None)
            if score is not None:
                qualified.append((-score, public_key(nodes[node]["hotkey"]), node))
        return tuple(node for _, _, node in sorted(qualified))

    return order


def recorded_orders(registry, rows, nodes, cohort):
    by_key = {nodes[node]["hotkey"]: node for node in cohort}
    orders = {}
    with registry_reader(registry) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        for row in rows:
            s = row.scenario
            key = s["round"], s["market"], s["template"]
            if key in orders:
                continue
            group = get(key[0]).mechanism, *key[1:]
            cutoff = int(row.commit_time.timestamp())
            ranked, decision = candidates(db, group, cutoff, {}, private=False, freeze=True)
            checked = decision.get("checked_at")
            orders[key] = (
                tuple(by_key[r["hotkey"]] for r in ranked if r["hotkey"] in by_key)
                if checked is not None and cutoff - checked <= CHECK_TTL
                else None
            )

    def order(*key):
        return orders[key]

    return order


def compare(rows, cohort, orders):
    def evaluate(choices):
        profits = [
            r.baseline if node is None else r.profits[cohort[node]]
            for r, node in zip(rows, choices, strict=True)
        ]
        result = outcomes(rows, profits)
        result["profit"] = result.pop("miner")
        result["baseline_fallbacks"] = choices.count(None)
        result["submitted_days"] = len(
            {r.scenario["day"] for r, node in zip(rows, choices, strict=True) if node}
        )
        result["selected"] = dict(Counter(node for node in choices if node))
        return sum(profits), result

    def replay(drop=None):
        return evaluate(
            [
                next((n for n in order or () if n != drop and cohort[n] in r.profits), None)
                for r, order in zip(rows, orders, strict=True)
            ]
        )

    totals, fixed = {}, {}
    for node, uid in cohort.items():
        total, fixed[node] = evaluate([node if uid in r.profits else None for r in rows])
        if fixed[node]["submitted_days"]:
            totals[node] = total
    best = min(totals, key=lambda n: (-totals[n], n), default=None)
    network, result = replay()
    baseline = sum(r.baseline for r in rows)
    strongest = best if best and totals[best] > baseline else "baseline"
    return {
        "cases": len(rows),
        "no_prior_snapshot": orders.count(None),
        "no_qualified_strategy": orders.count(()),
        "multiple_qualified": sum(len(order or ()) > 1 for order in orders),
        "balanced_minus_fixed": {name: money(network - amount) for name, amount in totals.items()},
        "fixed": fixed,
        "best_fixed": best,
        "best_standalone": strongest,
        "balanced_minus_best_standalone": money(network - totals.get(strongest, baseline)),
        "balanced": result,
        "balanced_minus_best_fixed": money(network - totals[best]) if best else None,
        "balanced_without_best_fixed": replay(best)[1] if best else None,
    }


@fixed_context
def report(status, miners=STRATEGIES, history=(), *, registry=None):
    if len(miners) < 2:
        raise ValueError("Compare at least two fixed strategies")
    nodes, registered = participants(status, miners)
    cohort = {node: str(nodes[node]["uid"]) for node in sorted(miners)}
    cutoff = max(registered[uid] for uid in cohort.values())
    records = matched(status, registered)
    history = tuple(history)
    if registry is not None and history:
        raise ValueError("Use either recorded rankings or dashboard snapshots")
    now = datetime.fromtimestamp(status["blockTime"], UTC)
    due = sum(
        r.checkpoint(template) <= now
        for r in campaign(as_day(status["firstDay"]))
        if r.commit_at > cutoff
        for _, _, template in planned_slots(r)
    )
    groups = defaultdict(list)
    for r in records:
        if r.commit_time > cutoff:
            groups[r.scenario["currency"]].append(r)
    if registry is not None:
        order = recorded_orders(
            registry, (r for rows in groups.values() for r in rows), nodes, cohort
        )
    else:
        order = selector(evidence(status, history, nodes, registered), nodes, cohort)
    comparisons = {}
    for currency, rows in sorted(groups.items()):
        orders = [order(s["round"], s["market"], s["template"]) for s in (r.scenario for r in rows)]
        comparison = compare(rows, cohort, orders)
        eligible = [(r, o) for r, o in zip(rows, orders, strict=True) if o]
        comparison["with_qualifier"] = (
            compare([r for r, _ in eligible], cohort, [o for _, o in eligible])
            if eligible
            else None
        )
        comparisons[currency] = comparison
    return {
        "height": status["height"],
        "prior_heights": sorted(p["height"] for p in history),
        "policy": POLICY,
        "ranking_source": "verified-registry" if registry is not None else "dashboard",
        "strategies": {n: nodes[n]["role"] for n in cohort},
        "committed_after": cutoff.isoformat(),
        "campaign": {"due": status["scores"]["due"], "matched": len(records)},
        "cohort": {"due": due, "matched": sum(map(len, groups.values()))},
        "method": "All matched cases after common registration. Only evidence available "
        "strictly before commit sets the balanced public order. Use the first accepted plan. "
        "No evidence, no qualifier or missing plan falls back to baseline. Fixed strategies "
        "also fall back on misses. Best fixed by total profit per currency is retrospective "
        "and only used for comparison and removal, with ties broken by node name.",
        "scope": "Modeled public benchmarks only. Assumes baseline availability. Dashboard "
        "replay assumes ranking refresh. No private approvals, customer history or delivery evidence. "
        "Unmatched cases are unpriced. Operating days can be partial.",
        "currencies": comparisons,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("status", type=argparse.FileType("r"), help="Latest status.json or -")
    parser.add_argument("--miners", nargs="+", default=STRATEGIES)
    parser.add_argument("--history", nargs="+", type=argparse.FileType("r"), default=[])
    parser.add_argument("--archive", type=Path, help="Dashboard history root")
    parser.add_argument("--registry", type=Path, help="Read verified public ranking history")
    args = parser.parse_args()
    try:
        status = json.load(args.status)
        history = [json.load(f) for f in args.history]
        if args.archive:
            history.extend(archived_history(args.archive, status))
        data = report(status, args.miners, history, registry=args.registry)
    except (
        OSError,
        sqlite3.Error,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        ArithmeticError,
    ) as error:
        parser.error(f"Invalid dashboard snapshot or selection ({error})")
    print(json.dumps(data, indent=2))

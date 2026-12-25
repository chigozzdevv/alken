"""Reconcile a downloaded public snapshot without validator databases or signing keys."""

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from alken.chain.evidence import hash32
from alken.scoring import rank
from alken.simulator.model import ZERO, fixed_context, number
from alken_api.selection import POLICY

from deploy.testnet.insights import STRATEGIES, calculation, comparisons
from deploy.testnet.value import matched, participants


def _weights(rows, details, raw):
    rounds = defaultdict(set)
    for row in rows:
        for uid in row.profits:
            rounds[uid].add(row.scenario["round"])
    groups = {k: {k} for k in raw}
    for uid in raw:
        peers = details[uid]["overlap"]
        if set(peers) != raw.keys() - {uid}:
            raise ValueError("Incomplete duplicate comparisons")
        for other, pair in peers.items():
            total = len(rounds[uid] & rounds[other])
            count = pair["matching"]
            if (
                pair != details[other]["overlap"][uid]
                or pair["rounds"] != total
                or type(count) is not int
                or not 0 <= count <= total
            ):
                raise ValueError("Inconsistent shared round counts")
            if count * 2 > total:
                combined = groups[uid] | groups[other]
                for key in combined:
                    groups[key] = combined
    credits = {}
    for uid, item in details.items():
        members = groups.get(uid, {uid})
        credit = max(raw.get(k, ZERO) for k in members) / len(members)
        if sorted(int(k) for k in members - {uid}) != item["shared"] or credit != number(
            item["credit"]
        ):
            raise ValueError(f"Incorrect duplicate allocation for UID {uid}")
        credits[uid] = credit
    total = sum(credits.values())
    return {k: float(value / total) if total else 0 for k, value in credits.items()}


def _ranking(status, records, registered, day, mechanism):
    product = {"day-ahead": "da", "real-time": "rt"}[mechanism]
    rows = [
        r
        for r in records
        if r.scenario["product"] == product
        and str(day - timedelta(days=13)) <= r.scenario["day"] <= str(day)
    ]
    # Published profit records omit physical actions. Apply the reported pair counts separately.
    ranking = rank(rows, registered, as_of=day, mechanism=mechanism, owner="owner")
    parts = calculation(ranking, {k: k for k in registered})
    details = status["calculations"][mechanism]
    board = status["leaderboard"][mechanism]
    if (
        len(board["rows"]) != len(registered)
        or set(details) != set(registered)
        or {str(r["uid"]) for r in board["rows"]} != set(registered)
        or board["rule"] != ranking["rule"]
        or board["total"] != len(rows)
    ):
        raise ValueError("Incomplete ranking")
    weights = _weights(rows, details, ranking["raw"])
    for row in board["rows"]:
        uid = str(row["uid"])
        coverage = ranking["reliability"][uid]
        score = ranking["scores"][uid]
        if (
            row["score"] != (float(score) if score is not None else None)
            or row["eligible"] != (uid in ranking["eligible"])
            or row["due"] != coverage["due"]
            or row["valid"] != coverage["valid"]
            or row["weight"] != weights[uid]
            or parts[uid]["parts"] != details[uid]["parts"]
            or parts[uid]["raw"] != details[uid]["raw"]
        ):
            raise ValueError(f"Inconsistent {mechanism} score or weight for UID {uid}")
    return len(board["rows"])


def _selection(status, records, nodes):
    keys = {str(p["uid"]): p["hotkey"] for p in nodes.values()}
    comparison = status["comparison"]
    orders, rows = {}, []
    for row in records:
        s = row.scenario
        rows.append(replace(row, profits={keys[k]: v for k, v in row.profits.items()}))
        decision = comparison["decisions"].get(s["id"])
        if not decision:
            continue
        group = f"{s['round']}/{s['market']}/{s['template']}"
        basis = decision["basis"]
        if set(basis) != {str(k) for k in decision["order"]}:
            raise ValueError("Missing eligibility evidence")
        previous = None
        for uid in decision["order"]:
            info = basis[str(uid)]
            days, valid, due = (info[k] for k in ("days", "valid", "due"))
            value = number(info["adjusted"])
            if not (
                7 <= days <= 14
                and days <= valid <= due
                and valid * 100 >= due * 95
                and value == (number(info["sumDaily"]) - number(info["worst"])) / days
                and value > 0
                and (previous is None or value <= previous)
            ):
                raise ValueError("Invalid balanced selection evidence")
            previous = value
        order = {
            "order": [keys[str(k)] for k in decision["order"]],
            "basis": {keys[k]: v for k, v in basis.items()},
            "checked": decision["checked"],
            "policy": POLICY,
        }
        if orders.setdefault(group, order) != order:
            raise ValueError("Inconsistent eligibility at the same deadline")
    replay = comparisons(rows, status["participants"], status["registrations"], orders)
    if not replay or json.loads(json.dumps(replay)) != comparison:
        raise ValueError("Inconsistent automatic decisions or modeled returns")
    if sum(r.commit_time > datetime.fromisoformat(replay["after"]) for r in rows) != len(
        replay["decisions"]
    ):
        raise ValueError("Incomplete decision history")
    return len(replay["decisions"])


@fixed_context
def verify(status):
    nodes, registered = participants(status, STRATEGIES)
    records = matched(status, registered)
    now = datetime.fromtimestamp(status["blockTime"], UTC)
    reasons = Counter()
    for case in status["evaluations"]:
        if case["result"] or datetime.fromisoformat(case["checkpoint"]) > now:
            continue
        reason = case["reason"]
        if reason in ("missing-data", "receipt-outage"):
            if not hash32(case["certificate"]):
                raise ValueError("Missing void certificate identifier")
        elif reason not in ("disagreement", "pending", "benchmark", "quorum"):
            raise ValueError("Unknown settlement status")
        reasons[reason] += 1
    return {
        "block": status["height"],
        "matched": len(records),
        "unmatched": dict(reasons),
        "miner_scores": sum(
            _ranking(status, records, registered, now.date(), m) for m in ("day-ahead", "real-time")
        ),
        "decisions": _selection(status, records, nodes),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(verify(json.loads(args.snapshot.read_text())), indent=2))
    except (OSError, KeyError, TypeError, ValueError, ArithmeticError) as exc:
        parser.error(f"Cannot reconcile snapshot ({exc})")

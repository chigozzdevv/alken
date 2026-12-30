"""Compare portfolio limits on matched public benchmarks at the recorded decision cutoffs."""

import argparse
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from alken.rounds import get
from alken.scoring.performance import rated_mw
from alken.simulator.model import ZERO, fixed_context, number
from alken_api.private_history import SETTLEMENT_GRACE, SUSPENSION, _summary

from deploy.testnet.benchmark import archived_history
from deploy.testnet.insights import STRATEGIES
from deploy.testnet.value import matched, outcomes, participants
from deploy.testnet.verify_snapshot import verify


def observations(status, history):
    if status["updated"] < status["blockTime"]:
        raise ValueError("Invalid snapshot time")
    cases = {c["id"]: c for c in status["evaluations"] if c["result"]}
    seen = {}
    for snapshot in history:
        at = snapshot["observedAt"]
        if not (
            snapshot["firstDay"] == status["firstDay"]
            and snapshot["blockTime"] <= snapshot["updated"] <= at < status["updated"]
        ):
            raise ValueError("Invalid public observation time or campaign")
        for case in snapshot["evaluations"]:
            sid = case["id"]
            if sid not in cases or not case["result"]:
                continue
            latest = cases[sid]
            if (
                case["result"] != latest["result"]
                or case["seedBlock"] != latest["seedBlock"]
                or datetime.fromisoformat(latest["checkpoint"]).timestamp() > snapshot["blockTime"]
            ):
                raise ValueError(f"Inconsistent historical evidence for {sid}")
            seen[sid] = min(seen.get(sid, at), at)
    return seen


def priority(basis, history, policy, same_day):
    pending = history["outstanding"]
    limit = history["limit"]
    if policy not in ("current", "graduated", "earned"):
        raise ValueError("Unknown exposure policy")
    if limit == 1 and not same_day and not history["adverse_days_last_three"]:
        if policy == "graduated":
            limit = 3
        elif policy == "earned" and history["net"] > 0 and history["sum_daily_per_mw"] > 0:
            limit = 2
    if pending >= limit:
        return None
    total = number(basis["sumDaily"]) + history["sum_daily_per_mw"]
    worst = max(number(basis["worst"]), history["worst_loss_per_mw"])
    reserve = worst * (1 + pending if policy != "current" else 1)
    if total <= reserve:
        return None
    return (total - reserve) / (basis["days"] + history["compared_days"])


def release(entries, cutoff):
    for entry in sorted(entries, key=lambda e: e["observed"]):
        at = entry["observed"]
        if at >= cutoff or entry["processed"]:
            continue
        entry["processed"] = True
        if entry["kind"] == "missed" or entry["change"] < 0:
            known = [e for e in entries if e["processed"]]
            history = _summary(known, at, False)
            if history["adverse_days_last_three"] >= 2 and history["suspended_until"] is None:
                entry["suspended_until"] = at + SUSPENSION


def choose(rows, decisions, seen, *, policy, only=None):
    """Model one organization, reserving one job at a time in stable scenario order."""
    records = defaultdict(list)
    choices = {}
    for row in sorted(rows, key=lambda r: (r.commit_time, r.scenario["id"])):
        s = row.scenario
        sid = s["id"]
        r = get(s["round"])
        at = row.commit_time.timestamp()
        decision = decisions[sid]
        if at != decision["deadline"] or seen[sid] <= at:
            raise ValueError("Invalid selection or settlement time")
        group = (r.mechanism, s["market"], s["template"])
        selected = best = None
        for uid in map(str, decision["order"]):
            if only is not None and uid != only:
                continue
            entries = records[group, uid]
            release(entries, at)
            history = _summary(entries, at, True)
            value = priority(
                decision["basis"][uid],
                history,
                policy,
                any(e["day"] == s["day"] for e in entries),
            )
            if value is not None and (best is None or value > best):
                selected, best = uid, value
        choices[sid] = selected
        if selected is None:
            continue
        change = row.profits.get(selected, row.baseline) - row.baseline
        records[group, selected].append(
            {
                "day": s["day"],
                "committed": at,
                "observed": seen[sid],
                "processed": False,
                "expires": r.checkpoint(s["template"]).timestamp() + SETTLEMENT_GRACE,
                "suspended_until": None,
                "kind": "compared" if selected in row.profits else "missed",
                "change": change,
                "per_mw": change / rated_mw(s),
            }
        )
    return choices


def evaluate(rows, picks):
    choices = [picks[r.scenario["id"]] for r in rows]
    values = [r.profits.get(uid, r.baseline) for r, uid in zip(rows, choices, strict=True)]
    return {
        **outcomes(rows, values),
        "assigned": len(rows) - choices.count(None),
        "delivered": sum(uid in r.profits for r, uid in zip(rows, choices, strict=True)),
    }


@fixed_context
def report(status, history):
    evidence = verify(status)
    roster, registered = participants(status, STRATEGIES)
    decisions = status["comparison"]["decisions"]
    rows = [r for r in matched(status, registered) if r.scenario["id"] in decisions]
    seen = observations(status, history)
    if not decisions:
        raise ValueError("No comparable decisions")
    # No earlier receipt means a result can only become available at the current snapshot.
    first = {sid: seen.get(sid, status["updated"]) for sid in decisions}
    policies = {
        **{
            name: choose(rows, decisions, first, policy=name)
            for name in ("current", "graduated", "earned")
        },
        "published": {
            sid: str(d["selected"]) if d["selected"] is not None else None
            for sid, d in decisions.items()
        },
    }
    fixed = {n: dict.fromkeys(decisions, str(roster[n]["uid"])) for n in STRATEGIES}
    eligible = {
        n: {sid: uid if int(uid) in decisions[sid]["order"] else None for sid, uid in picks.items()}
        for n, picks in fixed.items()
    }
    limited = {
        name: choose(rows, decisions, first, policy="current", only=str(roster[name]["uid"]))
        for name in STRATEGIES
    }
    by_currency = defaultdict(list)
    for row in rows:
        by_currency[row.scenario["currency"]].append(row)
    currencies = {}
    for currency, group in by_currency.items():
        standalone = {name: evaluate(group, picks) for name, picks in fixed.items()}
        gains = {
            name: sum(
                r.profits.get(str(roster[name]["uid"]), r.baseline) - r.baseline for r in group
            )
            for name in STRATEGIES
        }
        currencies[currency] = {
            "cases": len(group),
            **{name: evaluate(group, picks) for name, picks in policies.items()},
            "fixed": standalone,
            "qualified_fixed": {n: evaluate(group, picks) for n, picks in eligible.items()},
            "limited_fixed": {n: evaluate(group, picks) for n, picks in limited.items()},
            "best_fixed_in_hindsight": max(
                {"baseline": ZERO, **gains}, key=lambda name: gains.get(name, ZERO)
            ),
        }
    return {
        "scope": "matched public scenarios, one modeled portfolio",
        "evidence": evidence,
        "first_seen_in_current_snapshot": len(decisions.keys() - seen.keys()),
        "missing_check": sum(d["checked"] is None for d in decisions.values()),
        "without_qualified_planner": sum(
            not d["order"] and d["checked"] is not None for d in decisions.values()
        ),
        "multiple_qualified": sum(len(d["order"]) > 1 for d in decisions.values()),
        "currencies": currencies,
        "choices": policies,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--history", required=True, type=Path)
    args = parser.parse_args()
    status = json.loads(args.snapshot.read_text())
    print(json.dumps(report(status, archived_history(args.history, status)), indent=2))

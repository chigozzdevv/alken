"""Replay public trial controls against matched benchmarks without changing rewards."""

import argparse
import json
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from alken.chain.evidence import digest
from alken.evaluation import _write_result
from alken.rounds import get
from alken.scoring import contribution, rank
from alken.scoring.window import _share_duplicate_groups
from alken.simulator.model import ONE, fixed_context

from deploy.testnet.dashboard import standings
from deploy.testnet.runtime import NETUID, ROLES
from deploy.testnet.status import TESTNET_GENESIS
from deploy.testnet.value import matched, participants


def verified_records(status, left, right, miners, registrations):
    certificates = {
        c["id"]: c["result"]["certificate"] for c in status["evaluations"] if c["result"]
    }
    keys = {str(uid): key for key, uid in miners.items()}
    genesis = TESTNET_GENESIS.removeprefix("0x")
    for row in matched(status, registrations):
        s = row.scenario
        sid, template = s["id"], s["template"]
        report = left[sid]
        profits = {keys[uid]: profit for uid, profit in row.profits.items()}
        plans = report["plans"]
        record = replace(row, profits=profits, plans=plans)
        payload = _write_result(record)
        checkpoint = get(s["round"]).checkpoint(template)
        group = [genesis, NETUID, s["round"], s["market"], template, int(checkpoint.timestamp())]
        identities = [f"{genesis}/{NETUID}/{digest(k)}" for k in (group, [*group, sid])]
        if (
            report != right[sid]
            or report["certificate"] != certificates[sid]
            or report["scenario"] != digest(s)
            or any(report[k] != payload[k] for k in ("profits", "baseline", "hindsight"))
            or plans.keys() != profits.keys()
            or any(plan["scenario"] != sid for plan in plans.values())
            or all(
                digest([key, certificates[sid], payload]) != report["digest"] for key in identities
            )
        ):
            raise ValueError(f"Inconsistent public journal evidence for {sid}")
        yield record


def without(row, miner):
    return replace(
        row,
        profits={k: v for k, v in row.profits.items() if k != miner},
        plans={k: v for k, v in row.plans.items() if k != miner},
    )


def duplicate_probe(rows, forecast, clone):
    rounds = defaultdict(list)
    for row in rows:
        rounds[row.scenario["round"]].append(row)
    paired = [r for r in rows if forecast in r.plans and clone in r.plans]
    # Give each strategy one unit to isolate the cap even if no third miner earns weight.
    units = {forecast: ONE, clone: ONE}
    _share_duplicate_groups(units, rounds)
    return {
        "paired": len(paired),
        "identical_plans": sum(r.plans[forecast] == r.plans[clone] for r in paired),
        "units_after_cap": float(sum(units.values())),
    }


@fixed_context
def stress(rows, roles, registrations, day, mechanism):
    forecast, clone, baseline = (roles[k] for k in ("forecast", "clone", "baseline"))

    def replay(changed, target):
        result = rank(changed, registrations, as_of=day, mechanism=mechanism, owner="owner")
        score = result["scores"][target]
        return {
            "valid": result["reliability"][target]["valid"],
            "eligible": target in result["eligible"],
            "score": float(score) if score is not None else None,
            "weight": float(result["weights"][target]),
        }

    accepted = [r for r in rows if forecast in r.profits]
    if not accepted:
        return None
    rounds = sorted({r.scenario["round"] for r in accepted})
    switched = set(rounds[2::3])
    mixed = []
    for r in rows:
        if clone not in r.plans or forecast not in r.plans:
            mixed.append(r)
            continue
        use_baseline = r.scenario["round"] in switched and baseline in r.plans
        source = baseline if use_baseline else forecast
        mixed.append(
            replace(
                r,
                profits={**r.profits, clone: r.profits[source]},
                plans={**r.plans, clone: r.plans[source]},
            )
        )
    original = replay(rows, forecast)
    missed = [without(r, forecast) if r.scenario["round"] == rounds[-1] else r for r in rows]
    omissions = []
    for r in accepted:
        if r.profits[forecast] - r.baseline < contribution(None, r.baseline, r.hindsight):
            changed = [without(r, forecast) if other is r else other for other in rows]
            omissions.append(replay(changed, forecast))
    return {
        "forecast": original,
        "forecast_and_clone": duplicate_probe(rows, forecast, clone),
        "counterfactuals": {
            "clone_using_baseline_every_third_round_when_available": {
                **duplicate_probe(mixed, forecast, clone),
                **replay(mixed, clone),
            },
            "forecast_missing_latest_round": {"round": rounds[-1], **replay(missed, forecast)},
            "forecast_single_omissions_in_hindsight": {
                "loss_exceeds_miss_penalty": len(omissions),
                "improved_score": sum(
                    o["score"] is not None
                    and original["score"] is not None
                    and o["score"] > original["score"]
                    for o in omissions
                ),
                "improved_weight": sum(o["weight"] > original["weight"] for o in omissions),
            },
        },
    }


@fixed_context
def report(status, left, right):
    controls = {f"m{i}": role for i, role in enumerate(ROLES, 1)}
    nodes, registered = participants(status, controls)
    if any(nodes[node]["role"] != role for node, role in controls.items()):
        raise ValueError("Inconsistent trial controls")
    roles = {role: nodes[node]["hotkey"] for node, role in controls.items()}
    miners = {p["hotkey"]: p["uid"] for p in nodes.values()}
    registrations = {key: registered[str(uid)] for key, uid in miners.items()}
    records = list(verified_records(status, left, right, miners, registered))
    day = datetime.fromtimestamp(status["blockTime"], UTC).date()
    boards = standings(records, miners, status["registrations"], day)
    if not records or boards != status["leaderboard"]:
        raise ValueError("No matching public standings")
    results = {}
    for mechanism, board in boards.items():
        rows = [
            r
            for r in records
            if get(r.scenario["round"]).mechanism == mechanism
            and str(day - timedelta(days=13)) <= r.scenario["day"] <= str(day)
        ]
        by_uid = {p["uid"]: p for p in board["rows"]}
        results[mechanism] = {
            "observed": {role: by_uid[miners[roles[role]]] for role in ROLES},
            "stress": stress(rows, roles, registrations, day, mechanism),
        }
    return {
        "height": status["height"],
        "matched": len(records),
        "due": status["scores"]["due"],
        "scope": "The 14-day ranking window uses matched public benchmarks. This offline "
        "audit checks exported records for consistency. Chain signatures are outside its scope. "
        "Two units probe the duplicate cap before normalization. Counterfactuals are replays.",
        "mechanisms": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("status", type=Path, help="Public dashboard status.json")
    parser.add_argument("left", type=Path, help="First validator's public results.json")
    parser.add_argument("right", type=Path, help="Second validator's public results.json")
    args = parser.parse_args()
    try:
        if args.left.samefile(args.right):
            raise ValueError("Supply two validator reports")
        data = report(
            *(json.loads(path.read_text()) for path in (args.status, args.left, args.right))
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ArithmeticError) as error:
        parser.error(f"Invalid evidence ({error})")
    print(json.dumps(data, indent=2, allow_nan=False))

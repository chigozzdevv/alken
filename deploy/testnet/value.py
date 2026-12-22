"""Compare miners with the baseline on matched public testnet benchmarks."""

import argparse
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from statistics import median

from alken.chain.evidence import hash32
from alken.rounds import as_day, get
from alken.scenarios import derive
from alken.scoring import ScenarioResult, contribution
from alken.scoring.performance import rated_mw
from alken.simulator.model import ZERO, fixed_context, number

from deploy.testnet.runtime import NETUID
from deploy.testnet.trial import campaign, planned_slots

CENT = number("0.01")


def matched(status, registered):
    if status["netuid"] != NETUID or not status["scores"]:
        raise ValueError("Expected public testnet scores")
    now = datetime.fromtimestamp(status["blockTime"], UTC)
    cases = {case["id"]: case for case in status["evaluations"]}
    if len(cases) != len(status["evaluations"]):
        raise ValueError("Duplicate scenario")
    records = []
    expected = due = 0
    for r in campaign(as_day(status["firstDay"])):
        expected += len(list(planned_slots(r)))
        if r.seed_at > now:
            continue
        seed = status["roundSeeds"][r.seed_at.isoformat()]
        if not hash32(seed["hash"]) or not 0 < seed["height"] <= status["height"]:
            raise ValueError(f"Invalid seed for {r.id}")
        for s in derive(r, seed["hash"]):
            sid = s["id"]
            case = cases.pop(sid, None)
            checkpoint = r.checkpoint(s["template"])
            if (
                not case
                or case["seedBlock"] != seed["height"]
                or case["checkpoint"] != checkpoint.isoformat()
                or any(case[k] != s[k] for k in ("currency", "template", "asset"))
            ):
                raise ValueError(f"Missing or inconsistent benchmark {sid}")
            due += checkpoint <= now
            result = case["result"]
            if result is None:
                continue
            if checkpoint > now or not hash32(result["certificate"]):
                raise ValueError(f"Uncertified or premature result for {sid}")
            base, best = number(result["baseline"]), number(result["hindsight"])
            profits = {uid: number(value) for uid, value in result["profits"].items()}
            if not profits or any(
                uid not in registered or registered[uid] >= r.commit_at for uid in profits
            ):
                raise ValueError(f"Unexpected miner participation in {sid}")
            for profit in profits.values():
                contribution(profit, base, best)
            records.append(ScenarioResult(s, r.commit_at, base, best, profits))
    scores = status["scores"]
    if (
        cases
        or expected != scores["expected"]
        or due != scores["due"]
        or len(records) != scores["matched"]
        or Counter(r.scenario["market"] for r in records) != Counter(scores["markets"])
    ):
        raise ValueError("Inconsistent benchmark coverage")
    return records


def money(value):
    return format(value.quantize(CENT) or ZERO, ".2f")


def summary(rows, uid, cohort):
    submitted = [r for r in rows if uid in r.profits]
    paired = [r for r in submitted if cohort <= r.profits.keys()]
    counts = {"matched": len(rows), "submitted": len(submitted), "paired": len(paired)}
    if not paired:
        return counts
    return {**counts, **outcomes(paired, [r.profits[uid] for r in paired])}


def outcomes(paired, profits):
    changes = [p - r.baseline for r, p in zip(paired, profits, strict=True)]
    daily = defaultdict(int)
    for r, change in zip(paired, changes, strict=True):
        daily[r.scenario["day"]] += change
    worst_loss = max(
        -delta / rated_mw(r.scenario) for delta, r in zip(changes, paired, strict=True)
    )
    return {
        "days": len(daily),
        "positive_days": sum(value > 0 for value in daily.values()),
        "wins": sum(delta > 0 for delta in changes),
        "ties": changes.count(ZERO),
        "losses": sum(delta < 0 for delta in changes),
        "baseline": money(sum(r.baseline for r in paired)),
        "miner": money(sum(profits)),
        "change": money(sum(changes)),
        "median_change": money(median(changes)),
        "total_losses": money(-sum((delta for delta in changes if delta < 0), ZERO)),
        "worst_loss": money(max(ZERO, -min(changes))),
        "worst_loss_per_mw": money(max(ZERO, worst_loss)),
        "change_without_best_day": money(sum(changes) - max(daily.values()))
        if len(daily) > 1
        else None,
    }


def participants(status, miners=()):
    nodes, registered = {}, {}
    hotkeys = set()
    for p in status["participants"]:
        if p["role"] == "validator" or p["uid"] is None:
            continue
        node, uid = p["node"], str(p["uid"])
        if node in nodes or uid in registered or p["hotkey"] in hotkeys:
            raise ValueError("Ambiguous miner identity")
        nodes[node] = p
        hotkeys.add(p["hotkey"])
        entry = status["registrations"][p["hotkey"]]
        registered[uid] = datetime.fromisoformat(entry["at"])
    if not nodes or not set(miners) <= nodes.keys() or len(miners) != len(set(miners)):
        raise ValueError("Select distinct registered miner names")
    return nodes, registered


@fixed_context
def report(status, miners=(), breakdown=False):
    nodes, registered = participants(status, miners)
    records = matched(status, registered)
    cohort = {str(nodes[node]["uid"]) for node in miners}
    results = {}
    for node in miners or nodes:
        p = nodes[node]
        uid = str(p["uid"])
        cutoff = max(registered[k] for k in cohort or {uid})
        groups = defaultdict(list)
        for r in records:
            if r.commit_time <= cutoff:
                continue
            s = r.scenario
            groups[s["currency"]].append(r)
            if breakdown:
                key = "/".join(
                    [s["currency"], get(s["round"]).mechanism, s["market"], s["template"]]
                )
                groups[key].append(r)
        comparisons = {k: summary(v, uid, cohort) for k, v in sorted(groups.items())}
        totals = [row for key, row in comparisons.items() if "/" not in key]
        results[node] = {
            "role": p["role"],
            "uid": p["uid"],
            "committed_after": cutoff.isoformat(),
            "counts": {
                k: sum(row.get(k, 0) for row in totals)
                for k in ("matched", "submitted", "paired", "wins", "ties", "losses")
            },
            "comparisons": comparisons,
        }
    return {
        "height": status["height"],
        "due": status["scores"]["due"],
        "matched": len(records),
        "sample": "shared submissions" if len(cohort) > 1 else "individual submissions",
        "scope": "Modeled benchmarks for assets of varying sizes. Operating dates may be partial. "
        "These results cannot establish customer savings.",
        "method": "Miner minus baseline on paired cases only. Only accepted plans count as "
        "submissions. Counts use unrounded values. Currency totals include their breakdowns. "
        "Keep currencies and miners separate.",
        "miners": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("status", type=argparse.FileType("r"), help="status.json or - for stdin")
    parser.add_argument("--miners", nargs="+", help="Compare only cases shared by e.g. m2 m6")
    parser.add_argument("--breakdown", action="store_true", help="Include market and asset groups")
    args = parser.parse_args()
    try:
        data = report(json.load(args.status), args.miners or (), args.breakdown)
    except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError) as error:
        parser.error(f"Invalid dashboard snapshot or selection ({error})")
    print(json.dumps(data, indent=2))

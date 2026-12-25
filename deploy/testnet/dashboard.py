"""Publish public chain observations and paired scenario counts without a signing key."""

import argparse
import asyncio
import json
import logging
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import SimpleNamespace

import bittensor as bt
from alken.chain.committee import ENROLLED, FIRST_SEED, LAST_SEED, SUBNET
from alken.chain.evidence import digest, hash32
from alken.chain.subtensor import Subtensor
from alken.rounds import ACTIVE_LOCATIONS, as_day
from alken.scenarios import derive
from alken.scoring import ScenarioResult, rank

from deploy.testnet.insights import calculation, comparisons, unresolved
from deploy.testnet.runtime import (
    EXTRA_ROLES,
    NETUID,
    NODES,
    ROLES,
    extra_participants,
    publish,
    verify_network,
)
from deploy.testnet.status import TESTNET, TESTNET_ALIAS
from deploy.testnet.trial import campaign, campaign_starts, closes_at, planned_slots


async def round_activity(chain, rounds, now, height, miners):
    deadlines = sorted({r.commit_at for r in rounds})
    close = next((t for t in deadlines if t > now), None)
    group = [r for r in rounds if r.commit_at == close and r.seed_at <= now]
    revealing = [r for r in rounds if r.commit_at <= now < r.reveal_at]
    result = {
        "nextSeed": min((r.seed_at.isoformat() for r in rounds if r.seed_at > now), default=None),
        "revealing": [r.id for r in revealing],
        "revealEnds": revealing[0].reveal_at.isoformat() if revealing else None,
        "open": None,
    }
    if not group:
        return result
    # A hotkey retains its last vector until replaced, including across deadlines.
    start = max([group[0].seed_at, *(t for t in deadlines if t < close)])
    ids = tuple(sorted(r.id for r in group))
    scope = SimpleNamespace(netuid=NETUID, miners=tuple(miners), rounds=ids)
    blocks = None
    try:
        events = await asyncio.wait_for(chain.commitments(scope, height), timeout=12)
        blocks = {}
        for event in events:
            hashes = event.data["hashes"]
            if (
                event.signer in miners
                and start.timestamp() <= event.time < close.timestamp()
                and len(hashes) == len(ids)
                and all(hash32(value) for value in hashes)
            ):
                blocks[str(miners[event.signer])] = event.height
    except Exception:
        logging.getLogger(__name__).exception("Commitment observations unavailable")
        blocks = None
    result["open"] = {
        "rounds": list(ids),
        "markets": [m for r in group for m in r.markets],
        "deadline": close.isoformat(),
        "blocks": blocks,
    }
    return result


def mining_only(person, snapshot):
    if person["role"] == "validator" or person.get("dividends") != 0:
        return False
    uid = str(person["uid"])
    return not any(any(matrix.get(uid, {}).values()) for matrix in snapshot["weights"].values())


def credit_evidence(previous, current):
    if not previous or previous["firstDay"] != current["firstDay"]:
        return {}
    if previous["height"] >= current["height"]:
        return previous.get("credits", {})
    credits = previous.get("credits", {}).copy()
    before = {p["hotkey"]: p for p in previous["participants"]}
    scores = current["scores"]
    activation = current["firstEmission"]
    if not scores or not scores["matched"] or not activation or current["height"] < activation:
        return credits
    voters = [p for p in current["participants"] if p["role"] == "validator" and p["permit"]]
    if len(voters) != 2:
        return credits
    for miner in current["participants"]:
        old = before.get(miner["hotkey"])
        if not old or old["uid"] != miner["uid"] or miner["uid"] is None:
            continue
        if (
            miner["hotkey"] in credits
            or not mining_only(miner, current)
            or not mining_only(old, previous)
        ):
            continue
        if miner["incentive"] <= 0 or miner["emissionRao"] <= 0:
            continue
        if miner["alphaRao"] <= old["alphaRao"]:
            continue
        rows = {}
        for mechanism, matrix in current["weights"].items():
            votes = [matrix.get(str(p["uid"]), {}).get(str(miner["uid"]), 0) for p in voters]
            if all(x > 0 for x in votes):
                rows[mechanism] = votes
        if rows:
            credits[miner["hotkey"]] = {
                "previousBlock": previous["height"],
                "block": current["height"],
                "beforeRao": old["alphaRao"],
                "afterRao": miner["alphaRao"],
                "emissionRao": miner["emissionRao"],
                "incentive": miner["incentive"],
                "permit": miner["permit"],
                "dividends": miner.get("dividends"),
                "weights": rows,
            }
    return credits


def observed_scores(rounds, left, right, now, certified):
    if left is None or right is None:
        return None
    markets = {market: 0 for market in ACTIVE_LOCATIONS}
    mismatches = 0
    expected = 0
    due = 0
    next_check = None
    for r in rounds:
        for sid, market, template in planned_slots(r):
            expected += 1
            cutoff = r.checkpoint(template)
            if cutoff > now:
                if next_check is None or cutoff < next_check:
                    next_check = cutoff
                continue
            due += 1
            a, b = left.get(sid), right.get(sid)
            if hash32(a) and hash32(b):
                if a != b:
                    mismatches += 1
                elif sid in certified:
                    markets[market] += 1
    return {
        "markets": markets,
        "matched": sum(markets.values()),
        "expected": expected,
        "due": due,
        "nextCheckpoint": next_check.isoformat() if next_check else None,
        "disagreements": mismatches,
    }


def worker_report(base, node):
    try:
        path = base / node / "status.json"
        if path.is_symlink() or path.stat().st_size > 250_000:
            return {}
        info = json.loads(path.read_text())
        if info["node"] == node and info["phase"] in (
            "scheduled",
            "running",
            "retrying",
            "finished",
        ):
            return info
    except (OSError, KeyError, ValueError, TypeError):
        pass
    return {}


def result_report(path):
    try:
        if not path.is_symlink() and path.stat().st_size <= 24_000_000:
            data = json.loads(path.read_text())
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {}


async def round_seeds(chain, rounds, now, height, previous):
    seeds = {}
    for r in rounds:
        if r.seed_at > now:
            break
        key = r.seed_at.isoformat()
        if key in seeds:
            continue
        cached = previous.get(key)
        if cached and cached["height"] <= height and hash32(cached["hash"]):
            seeds[key] = cached
            continue
        block = await chain.block_at_or_after(r.seed_at.timestamp())
        if block > height:
            continue
        seed = (await chain.client._substrate.block_hash(block)).removeprefix("0x")
        if not hash32(seed):
            raise ValueError("Invalid finalized round seed")
        seeds[key] = {"height": block, "hash": seed}
    return seeds


def evaluations(rounds, seeds, now, workers, reports, miners, records=None, *, folder=""):
    left, right = (result_report(reports / k / folder / "results.json") for k in ("v1", "v2"))
    cases = []
    for r in rounds:
        seed = seeds.get(r.seed_at.isoformat())
        if not seed:
            continue
        for scenario in derive(r, seed["hash"]):
            sid = scenario["id"]
            deadline = r.checkpoint(scenario["template"])
            case = {
                "id": sid,
                "seedBlock": seed["height"],
                "template": scenario["template"],
                "asset": scenario["asset"],
                "currency": scenario["currency"],
                "checkpoint": deadline.isoformat(),
                "result": None,
            }
            cases.append(case)
            a, b = left.get(sid), right.get(sid)
            if now >= deadline:
                case.update(unresolved(workers, sid))
            if now < deadline or not a or a != b or a.get("scenario") != digest(scenario):
                continue
            if not hash32(a.get("certificate")) or not hash32(a.get("digest")):
                continue
            if any((workers[k].get("scores") or {}).get(sid) != a["digest"] for k in ("v1", "v2")):
                continue
            if records is not None and "plans" in a:
                records.append(
                    ScenarioResult(
                        scenario,
                        r.commit_at,
                        Decimal(a["baseline"]),
                        Decimal(a["hindsight"]),
                        {k: Decimal(v) for k, v in a["profits"].items()},
                        a["plans"],
                    )
                )
            case.pop("reason", None)
            case.pop("certificate", None)
            case["result"] = {
                "certificate": a["certificate"],
                "baseline": a["baseline"],
                "hindsight": a["hindsight"],
                "profits": {str(miners[k]): v for k, v in a["profits"].items() if k in miners},
            }
    return cases


async def registration_times(client, graph, miners, previous):
    cached = (previous or {}).get("registrations", {})
    entries = {}
    for key in miners:
        height = graph.by_hotkey(key).block_at_registration
        if cached.get(key, {}).get("height") == height:
            entries[key] = cached[key]
        else:
            when = await client.timestamp(block=height)
            entries[key] = {"height": height, "at": when.isoformat()}
    return entries


def standings(records, miners, registrations, day, *, details=None):
    since = day - timedelta(days=13)
    registered = {k: datetime.fromisoformat(v["at"]) for k, v in registrations.items()}
    boards = {}
    for mechanism, product in (("day-ahead", "da"), ("real-time", "rt")):
        window = [
            r
            for r in records
            if r.scenario["source"] == "synthetic"
            and r.scenario["product"] == product
            and since <= as_day(r.scenario["day"]) <= day
        ]
        ranking = rank(window, registered, as_of=day, mechanism=mechanism, owner="owner")
        if details is not None:
            details[mechanism] = calculation(ranking, miners)
        gaps = [r for r in window if r.hindsight > r.baseline]
        rows = []
        for key, uid in miners.items():
            valid = [r for r in window if key in r.profits and r.commit_time > registered[key]]
            score = ranking["scores"][key]
            coverage = ranking["reliability"][key]
            factor = coverage["factor"]
            rows.append(
                {
                    "uid": uid,
                    "valid": coverage["valid"],
                    "due": coverage["due"],
                    "reliability": float(factor) if factor is not None else None,
                    "wins": sum(r.profits[key] > r.baseline for r in valid),
                    "days": len({r.scenario["day"] for r in valid if r.hindsight > r.baseline}),
                    "eligible": key in ranking["eligible"],
                    "score": float(score) if score is not None else None,
                    "weight": float(ranking["weights"][key]),
                }
            )
        rows.sort(
            key=lambda x: (not x["eligible"], x["score"] is None, -(x["score"] or 0), x["uid"])
        )
        groups = {}
        for r in window:
            group = r.scenario["market"] + "/" + r.scenario["template"]
            groups[group] = groups.get(group, 0) + int(r.hindsight > r.baseline)
        boards[mechanism] = {
            "rule": ranking["rule"],
            "scope": "matched-benchmarks",
            "rows": rows,
            "groups": groups,
            "total": len(window),
            "opportunities": len(gaps),
        }
    return boards


def roster(graph, keys, extra_keys):
    members = {node: keys[node] for node in NODES}
    for node in EXTRA_ROLES:
        if node in extra_keys and graph.by_hotkey(extra_keys[node]) is not None:
            members[node] = extra_keys[node]
    return members


async def snapshot(client, keys, first, reports, previous=None, *, extra_keys=None, folder=""):
    height, graph = await verify_network(client, keys)
    subnets = client.subnets
    block_time, count, split, activation, da, rt = await asyncio.gather(
        client.timestamp(block=height),
        subnets.mechanism_count(NETUID, block=height),
        subnets.mechanism_emission_split(NETUID, block=height),
        client.query(bt.storage.SubtensorModule.FirstEmissionBlockNumber, [NETUID], block=height),
        client.weights.weights(NETUID, 0, block=height),
        client.weights.weights(NETUID, 1, block=height),
    )
    rounds = campaign(first)
    members = roster(graph, keys, extra_keys or {})
    workers = {node: worker_report(reports, node) for node in members}
    dividends = graph.raw.get("dividends") or []
    participants = []
    for node, hotkey in members.items():
        n = graph.by_hotkey(hotkey)
        stats = workers[node]
        if node in EXTRA_ROLES:
            role = EXTRA_ROLES[node]
        else:
            role = "validator" if node.startswith("v") else ROLES[int(node[1:]) - 1]
        participants.append(
            {
                "node": node,
                "role": role,
                "uid": n.uid if n else None,
                "hotkey": hotkey,
                "permit": bool(n and n.validator_permit),
                "phase": stats.get("phase", "unknown"),
                "heartbeat": int(stats.get("updated", 0)),
                "incentive": n.incentive if n else None,
                "dividends": n.dividends
                if n and n.uid < len(dividends) and dividends[n.uid] is not None
                else None,
                "emissionRao": n.emission.rao if n else None,
                "alphaRao": n.alpha_stake.rao if n else None,
            }
        )
    miners = {
        p["hotkey"]: p["uid"]
        for p in participants
        if p["role"] != "validator" and p["uid"] is not None
    }
    chain = Subtensor(client)
    activity = await round_activity(chain, rounds, block_time, height, miners)
    cached = (previous or {}).get("roundSeeds", {})
    seeds = await round_seeds(chain, rounds, block_time, height, cached)
    records = []
    cases = evaluations(rounds, seeds, block_time, workers, reports, miners, records, folder=folder)
    registrations, boards, details, comparison = {}, None, {}, None
    if len(records) == sum(bool(c["result"]) for c in cases) and all(
        hotkey in miners for node, hotkey in members.items() if node.startswith("m")
    ):
        try:
            registrations = await registration_times(client, graph, miners, previous)
            boards = standings(records, miners, registrations, block_time.date(), details=details)
        except Exception:
            logging.getLogger(__name__).exception("Benchmark standings unavailable")
    if boards:
        try:
            orders = result_report(reports / "v1" / folder / "orders.json")
            comparison = comparisons(records, participants, registrations, orders)
        except (TypeError, ValueError, KeyError, ArithmeticError, AttributeError, ImportError):
            logging.getLogger(__name__).exception("Comparison unavailable")
    return {
        "calculations": details if boards else {},
        "comparison": comparison,
        "netuid": NETUID,
        "voterEnrollment": {
            "genesis": SUBNET[0],
            "registeredAt": SUBNET[2],
            "firstSeed": datetime.fromtimestamp(FIRST_SEED, UTC).isoformat(),
            "lastSeed": datetime.fromtimestamp(LAST_SEED, UTC).isoformat(),
            "requiredPermits": list(ENROLLED),
            "requiredSignatures": len(ENROLLED),
            "outsideWindow": "all seed permits, strictly more than two thirds",
        },
        "height": height,
        "blockTime": int(block_time.timestamp()),
        "updated": int(time.time()),
        "firstEmission": activation,
        "mechanisms": count,
        "split": [1 / count] * count if not split else [x / sum(split) for x in split],
        "weights": {
            name: {str(uid): {str(k): v for k, v in row.items()} for uid, row in matrix.items()}
            for name, matrix in (("dayAhead", da), ("realTime", rt))
        },
        "participants": participants,
        "registrations": registrations,
        "leaderboard": boards,
        "activity": activity,
        "roundSeeds": seeds,
        "evaluations": cases,
        "firstSeed": rounds[0].seed_at.isoformat(),
        "firstDay": str(first),
        "lastDay": str(rounds[-1].day),
        "rounds": len(rounds),
        "scores": observed_scores(
            rounds,
            workers["v1"].get("scores"),
            workers["v2"].get("scores"),
            block_time,
            {case["id"] for case in cases if case["result"] is not None},
        ),
    }


def archive_identity(data, captured):
    stamp = datetime.fromtimestamp(captured, UTC).strftime("%Y%m%dT%H%M%SZ")
    key = digest([data["registrations"], data["roundSeeds"], data["evaluations"]])
    return stamp, key


def archive(root, data):
    """Keep each change in public evidence at its actual observation time."""
    if not data["scores"] or not data["registrations"] or not data["leaderboard"]:
        return
    captured = int(time.time())
    rounds = campaign(as_day(data["firstDay"]))
    final = rounds[-1].checkpoint("storage") + timedelta(hours=1)
    if not rounds[0].seed_at.timestamp() <= captured < final.timestamp():
        return
    if not data["blockTime"] <= data["updated"] <= captured:
        raise ValueError("Invalid publication time")
    folder = root / data["firstDay"]
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp, key = archive_identity(data, captured)
    latest = max(folder.glob("*.json"), default=None)
    if latest and latest.stem.endswith(key):
        return
    if latest and latest.stem.split("-")[0] >= stamp:
        raise ValueError("Snapshot timestamps must advance")
    path = folder / f"{stamp}-{key}.json"
    with NamedTemporaryFile(mode="w", dir=folder) as temp:
        temp.write(
            json.dumps({**data, "observedAt": captured}, separators=(",", ":"), allow_nan=False)
        )
        temp.flush()
        path.hardlink_to(temp.name)


def reporting_days(first, now):
    starts = campaign_starts(first)
    if len(starts) == 1 or now < campaign(starts[-1])[0].seed_at:
        return (first,)
    return starts if now < closes_at(first) else starts[1:]


async def publish_campaign(args, first, *, primary):
    dated = args.output.with_name(f"{args.output.stem}-{first}.json")
    cache = dated if dated.exists() else args.output
    previous = json.loads(cache.read_text()) if cache.exists() else None
    if previous and previous["firstDay"] != str(first):
        previous = None
    keys = json.loads(args.keys.read_text())
    extras = extra_participants(keys, args.extra_keys)
    async with bt.Client(TESTNET, fallback_endpoints=[TESTNET_ALIAS], archive_endpoints=[]) as c:
        data = await snapshot(
            c,
            keys,
            first,
            args.reports,
            previous,
            extra_keys=extras,
            folder="" if first == args.first_day else str(first),
        )
    if previous and previous["height"] > data["height"]:
        raise ValueError("RPC returned an older finalized height")
    data["credits"] = credit_evidence(previous, data)
    if len(campaign_starts(args.first_day)) > 1:
        publish(dated, data)
    if primary:
        publish(args.output, data)
    if args.history:
        try:
            archive(args.history, data)
        except (OSError, ValueError):
            logging.getLogger(__name__).exception("Could not archive public observations")
    print(json.dumps({k: data[k] for k in ("height", "firstEmission", "scores")}))
    for p in data["participants"]:
        if p["role"] != "validator":
            print(p["node"], p["uid"], p["incentive"], p["emissionRao"], p["alphaRao"])


async def update(args):
    for i, first in enumerate(reporting_days(args.first_day, datetime.now(UTC))):
        await asyncio.wait_for(publish_campaign(args, first, primary=i == 0), 65)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keys", type=Path, required=True)
    parser.add_argument("--extra-keys", type=Path, help="Public hotkeys for additional miners")
    parser.add_argument("--first-day", type=as_day, required=True)
    parser.add_argument("--reports", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--history", type=Path, help="Store changed public snapshots by campaign")
    asyncio.run(update(parser.parse_args()))

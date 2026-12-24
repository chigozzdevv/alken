"""Plan a 14-day campaign and compare the two validators' scored journals."""

import argparse
import asyncio
import json
import os
import sqlite3
from collections import defaultdict
from contextlib import AsyncExitStack, closing
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

import bittensor as bt
from alken.chain.evidence import digest, hash32
from alken.chain.signing import verify
from alken.chain.subtensor import Subtensor
from alken.rounds import as_day, on
from alken.scenarios import derive, verify_public_assets
from alken.scoring import contribution

from deploy.testnet.status import TESTNET, TESTNET_ALIAS, TESTNET_GENESIS


def campaign(first_day):
    return [r for i in range(14) for r in on(first_day + timedelta(days=i))]


def campaign_starts(first_day):
    following = os.getenv("ALKEN_NEXT_TRIAL")
    if not following:
        return (first_day,)
    second = as_day(following)
    if second != first_day + timedelta(days=14):
        raise ValueError("The second trial must follow the first 14 operating days")
    return first_day, second


def closes_at(first_day):
    return campaign(first_day)[-1].checkpoint("producer") + timedelta(days=1)


def planned_slots(r):
    for market in r.markets:
        middle = (
            ("producer", "producer") if market in ("caiso", "ercot") else ("storage", "consumer")
        )
        for i, template in enumerate(("storage", "storage", *middle, "consumer", "consumer")):
            yield f"{r.id}/{market}/{i:02}", market, template


def schedule(rounds):
    rows = []
    for r in rounds:
        slots = list(planned_slots(r))
        rows.append(
            {
                "round": r.id,
                "seed_utc": r.seed_at.isoformat(),
                "commit_utc": r.commit_at.isoformat(),
                "reveal_utc": r.reveal_at.isoformat(),
                "checkpoints_utc": {
                    template: r.checkpoint(template).isoformat()
                    for template in sorted({template for _, _, template in slots})
                },
                "synthetic_scenarios": len(slots),
            }
        )
    return rows


def journal(path, first_day, last_day, genesis, netuid):
    with closing(sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)) as db:
        return {
            key: (cert, json.loads(outcomes))
            for key, cert, outcomes in db.execute(
                "SELECT identity, certificate, outcomes FROM groups "
                "WHERE day BETWEEN ? AND ? AND identity LIKE ?",
                (first_day.isoformat(), last_day.isoformat(), f"{genesis}/{netuid}/%"),
            )
        }


def compare_round(r, scenarios, genesis, netuid, journals):
    groups = defaultdict(dict)
    for s in scenarios:
        groups[s["market"], s["template"]][s["id"]] = s
    result = {
        "round": r.id,
        "expected": len(scenarios),
        "matched_scores": 0,
        "without_miner_scores": 0,
        "groups": {},
    }
    entries = []
    for (market, template), expected in groups.items():
        key = [genesis, netuid, r.id, market, template, int(r.checkpoint(template).timestamp())]
        identity = f"{genesis}/{netuid}/{digest(key)}"
        single = {sid: f"{genesis}/{netuid}/{digest([*key, sid])}" for sid in expected}
        if any(identity in journal for journal in journals):
            if any(ref in journal for ref in single.values() for journal in journals):
                raise ValueError("overlapping scenario and group certificates")
            entries.append((f"{market}/{template}", identity, expected))
        else:
            entries.extend((sid, ref, {sid: expected[sid]}) for sid, ref in single.items())
    for name, identity, expected in entries:
        left, right = (j.get(identity) for j in journals)
        if left is None or right is None:
            status = "missing journal entry"
        elif not hash32(left[0]) or left[0] != right[0]:
            status = "certificate mismatch"
        else:
            indexed = []
            for _, records in (left, right):
                by_id = {}
                for record in records:
                    scenario = record["scenario"]
                    sid = scenario["id"]
                    if sid in by_id or expected.get(sid) != scenario:
                        raise ValueError(f"duplicate or unexpected journal scenario: {sid}")
                    if not isinstance(record["profits"], dict) or set(record["profits"]) != set(
                        record["plans"]
                    ):
                        raise ValueError(f"inconsistent miner scores and plans: {sid}")
                    if record["commit_time"] != r.commit_at.isoformat():
                        raise ValueError(f"incorrect commitment cutoff: {sid}")
                    contribution(None, record["baseline"], record["hindsight"])
                    for miner, profit in record["profits"].items():
                        if record["plans"][miner].get("scenario") != sid or profit is None:
                            raise ValueError(f"score has no matching plan: {sid}")
                        contribution(profit, record["baseline"], record["hindsight"])
                    by_id[sid] = record
                indexed.append(by_id)
            if indexed[0] != indexed[1]:
                status = "score mismatch"
            else:
                scored = sum(bool(row["profits"]) for row in indexed[0].values())
                result["matched_scores"] += scored
                result["without_miner_scores"] += len(indexed[0]) - scored
                status = "journals agree"
        result["groups"][name] = status
    return result


async def coverage(args, rounds):
    if args.journal_a.samefile(args.journal_b):
        raise ValueError("supply the two independently produced journal files")
    async with AsyncExitStack() as stack:
        client = await stack.enter_async_context(
            bt.Client(TESTNET, fallback_endpoints=[TESTNET_ALIAS], archive_endpoints=[])
        )
        height = await client.finalized_block()
        genesis = (await client._substrate.block_hash(0)).removeprefix("0x")
        if genesis != TESTNET_GENESIS.removeprefix("0x"):
            raise ValueError("unexpected public testnet genesis")
        if args.archive_endpoint:
            if urlsplit(args.archive_endpoint).scheme != "wss":
                raise ValueError("use a secure WebSocket URL for the testnet archive")
            archive = await stack.enter_async_context(
                bt.Client(args.archive_endpoint, fallback_endpoints=[], archive_endpoints=[])
            )
            common = min(height, await archive.finalized_block())
            if (await client._substrate.block_hash(common)) != (
                await archive._substrate.block_hash(common)
            ):
                raise ValueError("archive and public testnet disagree on the finalized chain")
            if (await archive._substrate.block_hash(0)).removeprefix("0x") != genesis:
                raise ValueError("archive belongs to another network")
            client = archive
        chain = Subtensor(client)
        journals = [
            journal(path, rounds[0].day, rounds[-1].day, genesis, args.netuid)
            for path in (args.journal_a, args.journal_b)
        ]
        results = []
        seeds = {}
        for r in rounds:
            if r.seed_at not in seeds:
                block = await chain.block_at_or_after(r.seed_at.timestamp())
                graph = await client.subnets.metagraph(args.netuid, block=block, commitments=False)
                if graph is None:
                    raise ValueError(f"subnet did not exist at seed for {r.id}")
                seeds[r.seed_at] = (await client._substrate.block_hash(block), graph.owner_hotkey)
            seed, owner = seeds[r.seed_at]
            envelope = json.loads((args.registries / (r.id + ".json")).read_text())
            assets = verify_public_assets(
                r, envelope, owner, lambda a, m, s: verify(a, m, s.hex(), 1)
            )
            results.append(
                compare_round(r, derive(r, seed, assets), genesis, args.netuid, journals)
            )
        expected = sum(row["expected"] for row in results)
        matched = sum(row["matched_scores"] for row in results)
        disagreements = sum(
            status in {"certificate mismatch", "score mismatch"}
            for row in results
            for status in row["groups"].values()
        )
        return {
            "genesis": genesis,
            "netuid": args.netuid,
            "initial_finalized_block": height,
            "expected_scenarios": expected,
            "matching_scores": matched,
            "percent": round(100 * matched / expected, 2),
            "coverage_target_met": 100 * matched >= 95 * expected,
            "disagreeing_groups": disagreements,
            "rounds": results,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--first-day", required=True, type=as_day, help="first operating day in UTC"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("schedule")
    check = commands.add_parser("coverage")
    check.add_argument("--netuid", type=int, required=True)
    check.add_argument("--archive-endpoint", help="optional historical public-testnet WSS endpoint")
    check.add_argument("--registries", type=Path, required=True)
    check.add_argument("--journal-a", type=Path, required=True)
    check.add_argument("--journal-b", type=Path, required=True)
    check.add_argument(
        "--summary", type=Path, help="publish aggregate coverage without customer identifiers"
    )
    args = parser.parse_args()
    rounds = campaign(args.first_day)
    report = schedule(rounds) if args.command == "schedule" else asyncio.run(coverage(args, rounds))
    if args.command == "coverage" and args.summary:
        summary = {k: v for k, v in report.items() if k != "rounds"}
        summary.update(
            first_day=str(args.first_day),
            last_day=str(rounds[-1].day),
            rounds_checked=len(report["rounds"]),
        )
        partial = args.summary.with_suffix(".partial")
        partial.write_text(json.dumps(summary))
        partial.chmod(0o644)
        partial.replace(args.summary)
        print(json.dumps(summary))
    else:
        print(json.dumps(report, indent=2))
    if args.command == "coverage" and (
        not report["coverage_target_met"] or report["disagreeing_groups"]
    ):
        raise SystemExit(1)

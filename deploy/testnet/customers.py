"""Drive the customer operator commands independently of validator scoring."""

import argparse
import asyncio
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import bittensor as bt
from alken.chain.subtensor import Subtensor
from alken.rounds import as_day
from alken_api import CustomerService
from alken_api.operator import run_connected

from deploy.testnet.runtime import NETUID, verify_network
from deploy.testnet.status import TESTNET, TESTNET_ALIAS
from deploy.testnet.trial import campaign, campaign_starts, closes_at

INTERVAL = {"rank": 900, "observe": 12, "settle": 120}
log = logging.getLogger(__name__)


def due(service, rounds, role):
    now = service.now()
    if role == "rank":
        seeded = {r.mechanism: r.id for r in rounds if r.seed_at.timestamp() <= now}
        for rid in seeded.values():
            yield dict(
                command="publish-window", round=rid, as_of=datetime.fromtimestamp(now, UTC).date()
            )
        return
    with service.store.connection() as db:
        rows = db.execute(
            """SELECT round,asset,commit_at,close_at,checkpoint,delivery,result
               FROM jobs WHERE visibility='public' AND day BETWEEN ? AND ? AND commit_at<=?
               ORDER BY checkpoint,round,asset""",
            (str(rounds[0].day), str(rounds[-1].day), now),
        ).fetchall()
    if role == "observe":
        for rid in sorted({row["round"] for row in rows if now < row["close_at"]}):
            yield dict(command="observe-public", round=rid, follow=False)
        return
    if role != "settle":
        raise ValueError("unknown customer worker")
    for row in rows:
        if row["checkpoint"] > now or not row["delivery"]:
            continue
        if json.loads(row["delivery"])["status"] != "delivered":
            continue
        if row["result"]:
            status = json.loads(row["result"]).get("comparison_status", {})
            if "pending" not in status.values():
                continue
        yield dict(
            command="settle-public",
            round=row["round"],
            asset=row["asset"],
            solver_seconds=300 if row["result"] else 150,
        )


async def process(service, chain, tasks):
    for task in tasks:
        args = SimpleNamespace(
            **task,
            netuid=NETUID,
            state="state.sqlite",
            journal="journal.sqlite",
            archive="markets.sqlite",
        )
        try:
            await run_connected(service, args, chain)
        except Exception as exc:
            log.warning("%s pending for %s (%s)", args.command, args.round, type(exc).__name__)
        else:
            log.info("%s checked %s", args.command, args.round)


async def run(role, first_day, keys):
    starts = campaign_starts(first_day)
    rounds = [r for first in starts for r in campaign(first)]
    stop = closes_at(starts[-1])
    service = CustomerService(Path("registry.sqlite").resolve(strict=True))
    while datetime.now(UTC) < stop:
        try:
            tasks = list(due(service, rounds, role))
            if tasks:
                async with bt.Client(
                    TESTNET, fallback_endpoints=[TESTNET_ALIAS], archive_endpoints=[]
                ) as client:
                    await verify_network(client, keys)
                    await process(service, Subtensor(client), tasks)
        except Exception as exc:
            log.warning("Customer %s cycle pending (%s)", role, type(exc).__name__)
        await asyncio.sleep(INTERVAL[role])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=INTERVAL)
    parser.add_argument("--first-day", required=True, type=as_day)
    parser.add_argument("--keys", required=True, type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run(args.role, args.first_day, json.loads(args.keys.read_text())))

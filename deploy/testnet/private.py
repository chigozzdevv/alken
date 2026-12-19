"""Serve only authorized assignments with the same planner as the public worker."""

import argparse
import asyncio
import json
from pathlib import Path

import bittensor as bt
from miner.private import run

from deploy.testnet.runtime import (
    EXTRA_ROLES,
    REGISTRY,
    extra_participants,
    planner_spec,
    registered,
    verify_network,
)
from deploy.testnet.status import TESTNET, TESTNET_ALIAS


async def wait_for_miner(node):
    keys = json.loads(Path("/etc/alken/participants.json").read_text())
    address = extra_participants(keys, Path("/etc/alken/extra-participants.json"))[node]
    while True:
        async with bt.Client(
            TESTNET, fallback_endpoints=[TESTNET_ALIAS], archive_endpoints=[]
        ) as client:
            _, graph = await verify_network(client, keys)
            if registered(graph, address):
                return
        await asyncio.sleep(180)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("node", choices=EXTRA_ROLES)
    parser.add_argument("--key-file", type=Path, required=True)
    parser.set_defaults(
        interval=15,
        once=False,
        archive="/var/lib/alken-reports/v1/prices.sqlite",
        snapshot=True,
        customer_api=REGISTRY,
    )
    args = parser.parse_args()
    args.planner = planner_spec(args.node)
    asyncio.run(wait_for_miner(args.node))
    run(args)

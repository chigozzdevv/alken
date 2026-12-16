"""Run public competition and private planning workers."""

import argparse
import asyncio
import json
import time

import bittensor as bt
from alken.chain.evidence import Pending, Store, last_commitments
from alken.chain.node import (
    add_node_options,
    context,
    identity,
    prepare,
    read_json,
    receipt_history,
    released,
)
from alken.chain.subtensor import Subtensor
from alken.protocol import bundle_hash


async def _commit(args, store):
    wallet, signer = identity(args)
    async with bt.Subtensor(args.network) as client:
        chain = Subtensor(client)
        ctx = await context(chain, args)
        if signer.ss58_address not in ctx.miners:
            raise ValueError("miner is not registered at this subnet")
        fields = {}
        for round_id in ctx.rounds:
            reveal = store.choice(["miner", signer.ss58_address, round_id])
            if reveal is None:
                raise ValueError(f"prepare {round_id} before committing this deadline")
            fields[round_id] = bundle_hash(reveal["bundle"], bytes.fromhex(reveal["salt"])).hex()
        events, _ = await receipt_history(chain, ctx)
        previous = last_commitments(ctx, events)
        if all(previous.get((signer.ss58_address, r)) == h for r, h in fields.items()):
            return {"status": "already finalized", "hashes": fields}
        result = await chain.commit(ctx, fields, wallet)
        return {"transaction": result.extrinsic_id, "hashes": fields}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    from . import private
    from .runner import add_run_command, run

    private.add_command(commands)
    add_run_command(commands)
    p = commands.add_parser(
        "prepare", help="Persist a canonical public schedule list and secret salt"
    )
    for option in ("state", "round", "address", "schedules"):
        p.add_argument("--" + option, required=True)
    p = commands.add_parser("commit", help="Post the prepared hashes for a single deadline")
    add_node_options(p, wallet=True)
    p = commands.add_parser("reveal", help="Print the stored reveal after its commit cutoff")
    for option in ("state", "round", "address"):
        p.add_argument("--" + option, required=True)
    p = commands.add_parser("serve", help="Run the authenticated HTTP reveal service behind HTTPS")
    for option in ("state", "wallet"):
        p.add_argument("--" + option, required=True)
    p.add_argument("--hotkey", default="default")
    p.add_argument("--bind", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8091)
    p = commands.add_parser(
        "push", help="Deliver the opened bundle to a validator over signed HTTP"
    )
    for option in ("state", "wallet", "round", "endpoint", "recipient"):
        p.add_argument("--" + option, required=True)
    p.add_argument("--hotkey", default="default")
    args = parser.parse_args()
    try:
        if args.command == "private":
            print(json.dumps(private.run(args)))
            return
        store = Store(args.state)
        if args.command == "run":
            result = asyncio.run(run(args, store))
        elif args.command == "prepare":
            result = {"hash": prepare(store, args.round, args.address, read_json(args.schedules))}
        elif args.command == "commit":
            result = asyncio.run(_commit(args, store))
        elif args.command == "push":
            from alken.chain.peer import request

            _, signer = identity(args)
            reveal = released(store, args.round, signer.ss58_address, time.time())
            result = request(args.endpoint, "/v1/reveal", signer, args.recipient, body=reveal)
        elif args.command == "serve":
            from alken.chain.peer import serve

            _, signer = identity(args)

            def dispatch(method, path, body, caller):
                if method == "GET" and path.startswith("/v1/reveal/"):
                    return released(
                        store, path[len("/v1/reveal/") :], signer.ss58_address, time.time()
                    )
                raise LookupError("unknown route")

            serve(args.bind, args.port, signer, dispatch, store)
            return
        else:
            result = released(store, args.round, args.address, time.time())
        print(json.dumps(result, sort_keys=True))
    except (OSError, ValueError, Pending) as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()

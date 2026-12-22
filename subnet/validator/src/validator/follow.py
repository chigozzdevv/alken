"""Drive one settlement group from its scheduled checkpoint through a verified journal entry."""

import asyncio
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from alken.chain.evidence import Pending, Store, digest, encode
from alken.chain.node import context, history, identity
from alken.chain.settlement import proposal_in_attempt, verified_manifest, vote, vote_payload
from alken.chain.signing import public_key, quorum, verify
from alken.chain.subtensor import Subtensor
from alken.evaluation import Journal
from alken.rounds import get


def exchange_vote(directory, signer, ctx, payload, signature):
    # Peers exchange only signed public votes. Each receiver verifies identities
    # and signatures against its own independently reconstructed manifest.
    path = Path(directory) / digest(payload)
    path.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=path, delete=False) as f:
        json.dump({"signer": signer.ss58_address, "payload": payload, "signature": signature}, f)
        tmp = Path(f.name)
    tmp.replace(path / signer.ss58_address)
    result = {}
    for address in ctx.permits:
        try:
            fname = path / address
            with fname.open("rb") as stream:
                raw = stream.read(32_769)
            if len(raw) > 32_768:
                continue
            entry = json.loads(raw)
            if (
                entry["signer"] == address
                and entry["payload"] == payload
                and verify(address, encode(payload), entry["signature"])
            ):
                result[address] = entry["signature"]
        except (FileNotFoundError, KeyError, TypeError, ValueError):
            continue
    return result


async def can_anchor(chain, end, stop):
    # A previous transaction in the same pass may have consumed the remaining blocks.
    height = await chain.client.finalized_block()
    return end <= height and height + 1 < stop


async def advance(
    chain, ctx, events, store, wallet, signer, expected, first, end, directory, *, batch=None
):
    key = expected["key"]
    if signer.ss58_address not in ctx.permits:
        raise ValueError("validator lacked a permit at the round seed")
    if verified_manifest(ctx, events, store, key, first, expected) is not None:
        return "certified"
    elapsed = end - first
    if elapsed < 0:
        return "waiting for checkpoint"
    attempt, offset = divmod(elapsed, ctx.tempo)
    start = first + attempt * ctx.tempo
    proposer = sorted(ctx.permits, key=public_key)[attempt % len(ctx.permits)]
    current = proposal_in_attempt(ctx, events, key, first, attempt)
    local = store.put(expected)
    if not current:
        if proposer != signer.ss58_address or offset >= (ctx.tempo + 1) // 2:
            return "waiting for proposer"
        store.bind(["served-manifest", local], True)
        stop = start + (ctx.tempo + 1) // 2
        proposal = {"key": key, "attempt": attempt, "digest": local}
        if batch is not None:
            return batch.propose(stop, proposal)
        if not await can_anchor(chain, end, stop):
            return "proposal window closed"
        await chain.anchor("proposal", proposal, wallet)
        return "proposed"
    if current.data["digest"] != local:
        return "waiting for matching proposal"
    payload = vote_payload(key, attempt, current)
    signature = vote(ctx, events, store, key, first, attempt, signer, expected)
    publish = proposer == signer.ss58_address or offset >= (ctx.tempo + 1) // 2
    if batch is not None:
        return batch.vote(ctx, payload, signature, start + ctx.tempo, publish)
    if callable(directory):
        signatures = await directory(ctx, payload, signature)
    else:
        signatures = exchange_vote(directory, signer, ctx, payload, signature)
    if not quorum(ctx.permits, encode(payload), signatures, scheme=ctx.signature_scheme):
        return "waiting for quorum"
    if not publish:
        return "waiting for proposer to anchor quorum"
    if not await can_anchor(chain, end, start + ctx.tempo):
        return "certificate window closed"
    await chain.anchor(
        "certificate",
        {"key": key, "attempt": attempt, "proposal": current.ref, "signatures": signatures},
        wallet,
    )
    return "anchored quorum"


async def follow(args):
    import bittensor as bt

    from .cli import _view

    state = Store(args.state)
    wallet, signer = identity(args)
    r = get(args.round)
    last_status = None
    async with bt.Subtensor(args.network) as client:
        chain = Subtensor(client)
        while True:
            try:
                height = await chain.block_at_or_after(r.checkpoint(args.template).timestamp())
                ctx = await context(chain, args)
                events, end = await history(chain, ctx, state, r.seed_at.timestamp())
                seed = await chain.block_at_or_after(r.seed_at.timestamp())
                graph = await client.subnets.metagraph(ctx.netuid, block=seed, commitments=False)
                scenarios, expected = _view(args, ctx, events, state, graph.owner_hotkey)
                status = await advance(
                    chain, ctx, events, state, wallet, signer, expected, height, end, args.exchange
                )
                if status == "certified":
                    records = Journal(args.journal).record(
                        ctx,
                        events,
                        state,
                        expected,
                        height,
                        scenarios,
                        solver_seconds=args.solver_seconds,
                    )
                    return {
                        "status": "settled",
                        "scenarios": len(records),
                        "manifest": digest(expected),
                    }
            except (Pending, OSError, TimeoutError) as exc:
                status = str(exc)
            if args.once:
                return {"status": status}
            if status != last_status:
                print(json.dumps({"status": status}), flush=True)
                last_status = status
            await asyncio.sleep(args.poll_seconds)

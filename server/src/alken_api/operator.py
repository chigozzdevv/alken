"""Read-only network operations for customer delivery and settlement."""

import asyncio
import json
from datetime import UTC, datetime

from alken.catalog import from_snapshots
from alken.chain.evidence import Pending, Store, digest
from alken.chain.node import add_node_options, context, history, receipt_history
from alken.chain.settlement import certified_digest, settlement_key
from alken.chain.signing import verify
from alken.chain.subtensor import Subtensor
from alken.evaluation import Journal, prove_scenario
from alken.markets import Archive
from alken.rounds import as_day, get
from alken.scenarios import derive, verify_public_assets


def add_commands(sub):
    for name in ("observe-public", "settle-public", "publish-window"):
        p = sub.add_parser(name)
        add_node_options(p)
        if name == "observe-public":
            p.add_argument(
                "--follow", action="store_true", help="keep reading finality until delivery closes"
            )
        if name == "settle-public":
            p.add_argument(
                "--solver-seconds",
                type=int,
                default=90,
                help="time limit per comparative optimization",
            )
            p.add_argument("--asset", required=True)
            p.add_argument("--archive", required=True, help="local operator market archive")
        if name == "publish-window":
            p.add_argument(
                "--journal", required=True, help="local certificate-verified scoring journal"
            )
            p.add_argument("--as-of", required=True, help="last operating date of the score window")


async def run(service, args):
    import bittensor as bt

    async with bt.Subtensor(args.network) as client:
        return await run_connected(service, args, Subtensor(client))


async def run_connected(service, args, chain):
    r = get(args.round)
    state = Store(args.state)
    if args.command == "observe-public":
        added = 0
        missing = []
        while service.now() < r.reveal_at.timestamp():
            if args.follow and service.now() < r.commit_at.timestamp():
                await asyncio.sleep(min(60, r.commit_at.timestamp() - service.now()))
                continue
            ctx = await context(chain, args)
            events, _ = await receipt_history(chain, ctx)
            report = service.ingest_public(ctx, events, state, r.id)
            added += report["new_candidates"]
            missing = report["missing_batches"]
            if not args.follow:
                break
            await asyncio.sleep(max(0, min(6, r.reveal_at.timestamp() - service.now())))
        return {
            "round": r.id,
            "new_candidates": added,
            "missing_batches": missing,
            "observed_at": datetime.fromtimestamp(service.now(), UTC).isoformat(),
        }
    ctx = await context(chain, args)
    if args.command == "publish-window":
        day = as_day(args.as_of)
        if day > datetime.fromtimestamp(service.now(), UTC).date():
            raise ValueError("the score window cannot end in the future")
        from alken.chain.ledger import reconcile_window

        journal = Journal(args.journal)
        certificates = await reconcile_window(
            chain, state, journal, args.netuid, as_of=day.isoformat(), mechanism=r.mechanism
        )
        graph, registrations = await chain.registrations(args.netuid)
        return service.publish_window(
            journal,
            registrations,
            as_of=day,
            mechanism=r.mechanism,
            owner=graph.owner_hotkey,
            genesis=ctx.genesis,
            certificates=certificates,
            netuid=ctx.netuid,
        )

    with service.store.connection() as db:
        row = db.execute(
            "SELECT scenario FROM jobs WHERE asset=? AND round=? AND visibility='public'",
            (args.asset, r.id),
        ).fetchone()
    if not row:
        raise ValueError("public customer job not found")
    s = json.loads(row[0])
    checkpoint_height = await chain.block_at_or_after(r.checkpoint(s["template"]).timestamp())
    seed_height = await chain.block_at_or_after(r.seed_at.timestamp())
    graph = await chain.client.subnets.metagraph(args.netuid, block=seed_height, commitments=False)
    if graph is None:
        raise Pending("seed metagraph unavailable")
    public = verify_public_assets(
        r,
        service.public_assets(r.id),
        graph.owner_hotkey,
        lambda address, body, sig: verify(address, body, sig.hex(), ctx.signature_scheme),
    )
    scenarios = derive(r, ctx.seed, public)
    events, _ = await history(chain, ctx, state, r.seed_at.timestamp())
    if [item for item in scenarios if item["id"] == s["id"]] != [s]:
        raise ValueError("customer job differs from the signed public registry")
    key = settlement_key(
        ctx, r.id, s["market"], s["template"], int(r.checkpoint(s["template"]).timestamp())
    )
    single = certified_digest(ctx, events, [*key, s["id"]], checkpoint_height)
    grouped = certified_digest(ctx, events, key, checkpoint_height)
    if single and grouped:
        raise Pending("overlapping scenario and group certificates")
    if not (single or grouped):
        raise Pending("waiting for a certified public result")
    expected = from_snapshots(
        ctx,
        events,
        state,
        Archive(args.archive),
        r.id,
        s["market"],
        s["template"],
        [s] if single else scenarios,
    )
    if single:
        expected = prove_scenario(
            ctx, events, state, expected, s, solver_seconds=args.solver_seconds
        )
        if digest(expected) != single:
            raise Pending("local scenario proof differs from the finalized certificate")
    return service.settle_public(
        args.asset,
        s["day"],
        r.mechanism,
        ctx,
        events,
        state,
        expected,
        checkpoint_height,
        solver_seconds=args.solver_seconds,
    )

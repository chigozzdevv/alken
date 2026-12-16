"""Verify receipts, certify settlement inputs and submit mechanism weights."""

import argparse
import asyncio
import json
import time

import bittensor as bt
from alken.chain.evidence import (
    Pending,
    Store,
    digest,
    eligible_batches,
    encode,
    last_commitments,
    prepare_batch,
    sign_batch,
    verify_receipt_batches,
)
from alken.chain.node import (
    add_node_options,
    context,
    history,
    identity,
    pack_batch,
    read_json,
    receipt_history,
    received,
    retain_reveal,
)
from alken.chain.peer import request, serve
from alken.chain.replay import certify_fixture_round
from alken.chain.settlement import (
    proposal_in_attempt,
    snapshot_header,
    verified_manifest,
    vote,
    vote_payload,
)
from alken.chain.signing import public_key, quorum, sign, verify
from alken.chain.subtensor import Subtensor
from alken.markets import Archive
from alken.rounds import get


def _signatures(files, payload, permits, field):
    signatures = {}
    for filename in files:
        entry = read_json(filename)
        if entry.get(field) != payload:
            raise ValueError(f"{filename} covers a different payload")
        signatures[entry["signer"]] = entry["signature"]
    if not quorum(permits, encode(payload), signatures, scheme=1):
        raise ValueError("the collected signatures do not reach the round quorum")
    return signatures


def _view(args, ctx, events, store, owner):
    from alken.catalog import from_snapshots
    from alken.scenarios import derive, verify_public_assets

    r = get(args.round)
    envelope = read_json(args.public_assets)
    assets = verify_public_assets(
        r,
        envelope,
        owner,
        lambda address, msg, sig: verify(address, msg, sig.hex(), ctx.signature_scheme),
    )
    scenarios = derive(r, ctx.seed, assets)
    expected = from_snapshots(
        ctx, events, store, Archive(args.archive), r.id, args.market, args.template, scenarios
    )
    return scenarios, expected


async def run(args):
    async with bt.Subtensor(args.network) as client:
        chain = Subtensor(client)
        store = Store(args.state)
        ctx = await context(chain, args)
        r = get(args.round)
        command = args.command
        if command in ("receipt", "pull", "serve", "observe", "recover", "anchor-receipt"):
            events, end = await receipt_history(chain, ctx)
        elif command in ("propose", "vote", "certify", "settle"):
            events, end = await history(chain, ctx, store, r.seed_at.timestamp())
        if command == "observe":
            if args.headers_only:
                return [
                    {
                        "ref": e.ref,
                        "header_digest": digest(e.data["header"]),
                        "signers": sorted(set(e.data["signatures"]) & set(ctx.permits)),
                    }
                    for e in eligible_batches(ctx, events, args.round)
                ]
            accepted, refs = verify_receipt_batches(ctx, events, store, args.round)
            return {
                "finalized_height": end,
                "round": args.round,
                "accepted": sorted(accepted),
                "anchors": refs,
            }
        wallet, signer = identity(args)
        actor = signer.ss58_address
        if command in ("serve", "receipt", "pull", "snapshot", "vote") and actor not in ctx.permits:
            raise ValueError("wallet did not hold a validator permit at the seed block")
        if command in ("serve", "pull", "receipt", "anchor-receipt", "recover"):
            now = (await client.timestamp(block=end)).timestamp()
            if now < ctx.commit_at:
                raise Pending("commit cutoff is not finalized")
            if command in ("receipt", "anchor-receipt", "pull") and now >= ctx.reveal_at:
                raise Pending("receipt window has closed")
            commitments = last_commitments(ctx, events)
            if command == "serve":

                def dispatch(method, path, body, caller):
                    if method == "POST" and path == "/v1/reveal":
                        if time.time() >= ctx.reveal_at:
                            raise Pending("reveal window has closed")
                        if caller not in ctx.permits and caller != body["hotkey"]:
                            raise ValueError("unexpected relay")
                        return {"digest": retain_reveal(store, ctx, commitments, body)}
                    if method == "GET" and path.startswith("/v1/batch/"):
                        ref = path.removeprefix("/v1/batch/")
                        header = store.choice(["served-receipt", ref])
                        if header is not None:
                            return pack_batch(store, header)
                    if method == "GET" and path.startswith("/v1/manifest/"):
                        ref = path.removeprefix("/v1/manifest/")
                        if store.choice(["served-manifest", ref]):
                            return store.get(ref)
                    raise LookupError("unknown resource")

                await asyncio.to_thread(serve, args.bind, args.port, signer, dispatch, store)
                return
            if command == "pull":
                reveal = await asyncio.to_thread(
                    request, args.endpoint, "/v1/reveal/" + args.round, signer, args.peer
                )
                if reveal["hotkey"] != args.peer or reveal["round"] != args.round:
                    raise ValueError("peer returned another miner's reveal")
                return {"digest": retain_reveal(store, ctx, commitments, reveal)}
            if command == "recover":
                if args.batch:
                    packet = read_json(args.batch)
                else:
                    if not args.peer or not args.header_digest:
                        raise ValueError("provide a signer hotkey and the qualifying header digest")
                    packet = await asyncio.to_thread(
                        request, args.endpoint, "/v1/batch/" + args.header_digest, signer, args.peer
                    )
                eligible = [e.data["header"] for e in eligible_batches(ctx, events, args.round)]
                if packet["header"] not in eligible:
                    raise ValueError("the batch has no timely quorum anchor for this round")
                if args.header_digest and digest(packet["header"]) != args.header_digest:
                    raise ValueError("peer returned a different header")
                header = prepare_batch(ctx, events, store, packet["reveals"], packet["header"][4])
                if header != packet["header"]:
                    raise ValueError("recovered batch does not match header")
                return {"header_digest": digest(header)}
            if command == "receipt":
                reveals = read_json(args.reveals) if args.reveals else received(store, ctx)
                header, signature = sign_batch(ctx, events, store, reveals, signer)
                store.bind(["served-receipt", digest(header)], header)
                return {"header": header, "signer": actor, "signature": signature}
            header = read_json(args.signatures[0])["header"]
            if header[:4] != ["alken/receipts/1", ctx.genesis, ctx.netuid, ctx.seed] or header[
                4
            ] != list(ctx.rounds):
                raise ValueError("wrong receipt scope")
            signatures = _signatures(args.signatures, header, ctx.permits, "header")
            data = {"header": header, "signatures": signatures}
            for event in events:
                if event.kind == "receipt" and event.data == data:
                    return {"already_anchored": event.ref}
            return (await chain.anchor("receipt", data, wallet)).to_dict()
        if command == "snapshot":
            market, mechanism, location, kind, day = args.series.split("/")
            result = Archive(args.archive).fetch(
                market, mechanism, day, location=location, series=kind
            )
            source = {
                "series": args.series,
                "source": kind,
                "market": market,
                "mechanism": mechanism,
                "location": location,
                "day": day,
                "revision": result["digest"],
                "digest": result["digest"],
                "edition": 0,
                "complete": True,
                "intervals": result["intervals"],
            }
            header = snapshot_header(ctx, source)
            return {"header": header, "signer": actor, "signature": sign(signer, encode(header))}
        if command == "anchor-snapshot":
            header = read_json(args.signatures[0])["header"]
            if len(header) != 5 or snapshot_header(ctx, header[-1]) != header:
                raise ValueError("wrong snapshot scope")
            signatures = _signatures(args.signatures, header, ctx.permits, "header")
            return (
                await chain.anchor(
                    "snapshot",
                    {"snapshots": [{"source": header[-1], "signatures": signatures}]},
                    wallet,
                )
            ).to_dict()
        from alken.evaluation import Journal

        if command == "weights":
            from alken.chain.ledger import reconcile_window

            journal = Journal(args.journal)
            certificates = await reconcile_window(
                chain, store, journal, ctx.netuid, as_of=args.as_of, mechanism=r.mechanism
            )
            graph, registrations = await chain.registrations(args.netuid)
            ranking = journal.ranking(
                registrations,
                as_of=args.as_of,
                mechanism=r.mechanism,
                owner=graph.owner_hotkey,
                genesis=ctx.genesis,
                certificates=certificates,
                netuid=ctx.netuid,
            )
            weights = {n.uid: float(ranking["weights"].get(n.hotkey, 0)) for n in graph.neurons}
            if not args.submit:
                return {"mechanism": r.mechanism, "weights": weights}
            return (
                await chain.weights(ctx.netuid, int(r.mechanism == "real-time"), weights, wallet)
            ).to_dict()
        height = await chain.block_at_or_after(r.checkpoint(args.template).timestamp())
        seed = await chain.block_at_or_after(r.seed_at.timestamp())
        graph = await client.subnets.metagraph(ctx.netuid, block=seed, commitments=False)
        scenarios, expected = _view(args, ctx, events, store, graph.owner_hotkey)
        key = expected["key"]
        ref = store.put(expected)
        store.bind(["served-manifest", ref], True)
        already = verified_manifest(ctx, events, store, key, height, expected)
        if command == "settle":
            records = Journal(args.journal).record(
                ctx, events, store, expected, height, scenarios, solver_seconds=args.solver_seconds
            )
            return {"certificate": ref, "scored_scenarios": len(records)}
        if already is not None:
            return {"already_certified": ref}
        # A long historical scan may finish after another attempt has begun.
        # All choices are derived from the same finalized prefix.
        attempt = (end - height) // ctx.tempo
        if attempt < 0:
            raise Pending("settlement checkpoint has not finalized")
        proposal = proposal_in_attempt(ctx, events, key, height, attempt)
        if command == "propose":
            if proposal:
                return {"proposal": proposal.ref, "digest": proposal.data["digest"]}
            if (
                actor != sorted(ctx.permits, key=public_key)[attempt % len(ctx.permits)]
                or (end - height) % ctx.tempo >= (ctx.tempo + 1) // 2
            ):
                raise Pending("outside this validator's proposal slot")
            return (
                await chain.anchor(
                    "proposal", {"key": key, "attempt": attempt, "digest": ref}, wallet
                )
            ).to_dict()
        if proposal is None or proposal.data["digest"] != ref:
            raise Pending("waiting for an eligible matching proposal")
        payload = vote_payload(key, attempt, proposal)
        if command == "vote":
            signature = vote(ctx, events, store, key, height, attempt, signer, expected)
            return {"payload": payload, "signer": actor, "signature": signature}
        signatures = _signatures(args.signatures, payload, ctx.permits, "payload")
        data = {"key": key, "attempt": attempt, "proposal": proposal.ref, "signatures": signatures}
        return (await chain.anchor("certificate", data, wallet)).to_dict()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in (
        "observe",
        "serve",
        "pull",
        "receipt",
        "recover",
        "anchor-receipt",
        "snapshot",
        "anchor-snapshot",
        "propose",
        "vote",
        "certify",
        "settle",
        "weights",
    ):
        p = commands.add_parser(name)
        add_node_options(p, wallet=name != "observe")
        if name == "serve":
            p.add_argument("--bind", default="127.0.0.1")
            p.add_argument("--port", type=int, default=8092)
        if name == "pull":
            p.add_argument("--endpoint", required=True)
            p.add_argument("--peer", required=True, help="Miner's SS58 hotkey")
        if name == "observe":
            p.add_argument(
                "--headers-only",
                action="store_true",
                help="List timely signed roots, including those awaiting recovery",
            )
        if name == "recover":
            source = p.add_mutually_exclusive_group(required=True)
            source.add_argument("--batch", help="Public header and reveals JSON from a signer")
            source.add_argument("--endpoint", help="HTTPS origin of a signer serving the batch")
            p.add_argument("--peer", help="Expected signer SS58 hotkey")
            p.add_argument(
                "--header-digest", help="Root header identifier from observe --headers-only"
            )
        if name == "receipt":
            p.add_argument(
                "--reveals", help="List of public reveals shared by the batch coordinator"
            )
        if name in ("anchor-receipt", "anchor-snapshot", "certify"):
            p.add_argument(
                "--signatures",
                required=True,
                nargs="+",
                help="Signature response files from distinct validators",
            )
        if name == "snapshot":
            p.add_argument(
                "--series", required=True, help="market/mechanism/location/series/ISO-day"
            )
        if name in ("snapshot", "propose", "vote", "certify", "settle"):
            p.add_argument(
                "--archive", required=True, help="Independent local market archive SQLite file"
            )
        if name in ("propose", "vote", "certify", "settle"):
            p.add_argument("--market", required=True)
            p.add_argument("--template", required=True, choices=["storage", "producer", "consumer"])
            p.add_argument(
                "--public-assets",
                required=True,
                help="Owner-signed frozen public opt-in list, including empty lists",
            )
        if name in ("settle", "weights"):
            p.add_argument(
                "--journal",
                required=True,
                help="Local journal populated from verified certificates",
            )
        if name == "settle":
            p.add_argument(
                "--solver-seconds", type=float, default=90, help="Maximum solve time per scenario"
            )
        if name == "weights":
            p.add_argument(
                "--as-of", required=True, help="Last operating day in the ranking window"
            )
            p.add_argument(
                "--submit", action="store_true", help="Publish the calculated mechanism weights"
            )
    p = commands.add_parser(
        "follow", help="Automatically propose, vote, anchor and settle one group"
    )
    add_node_options(p, wallet=True)
    for option in ("market", "public-assets", "archive", "journal", "exchange"):
        p.add_argument("--" + option, required=True)
    p.add_argument("--template", required=True, choices=("storage", "consumer", "producer"))
    p.add_argument(
        "--once", action="store_true", help="Perform one cycle for an external supervisor"
    )
    p.add_argument(
        "--poll-seconds", type=int, default=6, help="Delay between finalized-state checks"
    )
    p.add_argument("--solver-seconds", type=int, default=90, help="Proof budget per optimization")
    p = commands.add_parser(
        "replay", help="Execute a synthetic round offline with two independent validators"
    )
    p.add_argument(
        "--fixture",
        required=True,
        help="JSON with scenarios, bundles, commit_at, checkpoint_at and sources",
    )
    p.add_argument("--directory", required=True)
    from . import runner

    runner.add_run_command(commands)
    args = parser.parse_args()
    try:
        if args.command == "replay":
            result = certify_fixture_round(directory=args.directory, **read_json(args.fixture))
        elif args.command == "run":
            result = asyncio.run(runner.run(args))
        elif args.command == "follow":
            from .follow import follow

            if args.solver_seconds <= 0 or args.poll_seconds <= 0:
                parser.error("poll and solver budgets must be positive")
            result = asyncio.run(follow(args))
        else:
            result = asyncio.run(run(args))
        if result is not None:
            print(json.dumps(result, sort_keys=True))
    except (OSError, KeyError, ValueError, Pending) as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()

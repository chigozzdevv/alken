"""Integration check for the pinned disposable Subtensor development image."""

import argparse
import asyncio
import json
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlsplit

import bittensor as bt
from bittensor.keyfiles import Keypair


async def run(args):
    url = urlsplit(args.endpoint)
    if url.scheme != "ws" or url.hostname != "127.0.0.1":
        raise ValueError("the integration exercise requires an IPv4 loopback endpoint")
    alice = Keypair.create_from_uri("//Alice")
    async with bt.Client(args.endpoint, fallback_endpoints=[], archive_endpoints=[]) as client:
        sudo = await client.query(("Sudo", "Key"))
        if sudo != alice.ss58_address or not await client.is_fast_blocks():
            raise ValueError("expected the public Alice development genesis and fast runtime")
        if args.weights_status:
            print(json.dumps(await weight_status(client, 2)))
            return
        graph = await client.subnets.metagraph(1, commitments=False)
        if args.inspect:
            print(
                json.dumps(
                    {
                        "finalized": await client.finalized_block(),
                        "tempo": graph.tempo,
                        "owner": graph.owner_hotkey,
                        "permits": [n.hotkey for n in graph.validators],
                        "registered": graph.hotkeys,
                        "commit_reveal": await client.subnets.commit_reveal_enabled(1),
                        "mechanisms": await client.query(
                            ("SubtensorModule", "MechanismCountCurrent"), [1]
                        ),
                    }
                )
            )
            return
        await exercise(client, args, alice)


async def exercise(client, args, alice):
    bob = Keypair.create_from_uri("//Bob")
    charlie = Keypair.create_from_uri("//Charlie")
    netuid = 2
    if args.round_only:
        return await certified_round(client, args, netuid, [alice, bob], charlie)
    calls = bt.calls
    st, admin = calls.SubtensorModule, calls.AdminUtils

    async def dispatch(call, signer=alice, *, sudo=False):
        if sudo:
            call = calls.Sudo.sudo({call.module: {call.function: call.params}})
        deadline = monotonic() + 120
        while True:
            tx = await client.submit_call(call, signer, wait_for_finalization=True)
            if tx.success:
                break
            if "protected weights window" not in tx.message or monotonic() >= deadline:
                tx.raise_for_failure()
            await asyncio.sleep(2)
        print(call.function, tx.extrinsic_id, flush=True)
        for record in tx.events:
            e = record.get("event", record)
            if e.get("module_id") == "Sudo" and "Err" in str(e.get("attributes", {})):
                raise RuntimeError(f"local setup call failed: {e}")
        return tx

    existing = await client.subnets.metagraph(netuid, commitments=False)
    if existing is None:
        await dispatch(st.register_network(alice.ss58_address))
    graph = await client.subnets.metagraph(netuid, commitments=False)
    if graph is None or graph.owner_hotkey != alice.ss58_address:
        raise ValueError(
            "expected an unused development subnet 2 or the existing Alice exercise subnet"
        )
    await dispatch(admin.sudo_set_start_call_delay(0), sudo=True)
    if not await client.query(("SubtensorModule", "SubtokenEnabled"), [netuid]):
        await dispatch(st.start_call(netuid))
    for node in (bob, charlie):
        if node.ss58_address not in graph.hotkeys:
            await dispatch(st.burned_register(netuid, node.ss58_address))
    if await client.query(bt.storage.SubtensorModule.MechanismCountCurrent, [netuid]) != 2:
        for call in (
            admin.sudo_set_tempo(netuid, 100),
            admin.sudo_set_stake_threshold(0),
            admin.sudo_set_max_allowed_validators(netuid, 2),
            admin.sudo_set_min_allowed_weights(netuid, 1),
            admin.sudo_set_weights_set_rate_limit(netuid, 0),
            admin.sudo_set_commit_reveal_weights_enabled(netuid, True),
            admin.sudo_set_max_allowed_uids(netuid, 128),
            admin.sudo_set_max_mechanism_count(2),
            admin.sudo_set_mechanism_count(netuid, 2),
        ):
            await dispatch(call, sudo=True)
    graph = await client.subnets.metagraph(netuid, commitments=False)
    for node in (bob, charlie):
        account = await client.query(bt.storage.System.Account, [node.ss58_address])
        if account["data"]["free"] < 1_000_000_000:
            await dispatch(
                calls.Balances.transfer_keep_alive({"Id": node.ss58_address}, 2_000_000_000)
            )
    for node in (alice, bob):
        if graph.by_hotkey(node.ss58_address).alpha_stake.alpha < 1:
            await dispatch(st.add_stake(node.ss58_address, netuid, 10_000_000_000))
    deadline = monotonic() + 180
    actors = {alice.ss58_address, bob.ss58_address}
    while monotonic() < deadline:
        end = await client.finalized_block()
        graph = await client.subnets.metagraph(netuid, block=end, commitments=False)
        if {v.hotkey for v in graph.validators} == actors:
            break
        await asyncio.sleep(2)
    else:
        raise RuntimeError("two registered validators did not obtain permits before timeout")
    print("verified two finalized permits at", end, flush=True)
    if not args.setup_only:
        await certified_round(client, args, netuid, [alice, bob], charlie)


async def weight_status(client, netuid):
    height = await client.finalized_block()
    snapshot = await client.at(height)
    rows = {}
    for i in (0, 1):
        active = await snapshot.read("weights", netuid=netuid, mechid=i)
        pending = await snapshot.read("timelocked_weight_commits", netuid=netuid, mechid=i)
        rows[i] = {"active": active, "pending_count": sum(map(len, pending.values()))}
    return {
        "finalized_height": height,
        "mechanisms": rows,
        "last_drand_round": await client.query(bt.storage.Drand.LastStoredRound, block=height),
        "consensus": await client.query(
            bt.storage.SubtensorModule.SubnetEpochConsensus, [netuid], block=height
        ),
        "reveal_epochs": await client.query(
            bt.storage.SubtensorModule.RevealPeriodEpochs, [netuid], block=height
        ),
    }


async def certified_round(client, args, netuid, validators, miner):
    from alken.chain.evidence import Store, digest, encode, sign_batch, verify_receipt_batches
    from alken.chain.node import receipt_history
    from alken.chain.settlement import (
        make_manifest,
        select_snapshot,
        settlement_key,
        snapshot_header,
        verified_manifest,
        vote,
    )
    from alken.chain.signing import public_key, sign
    from alken.chain.subtensor import Subtensor
    from alken.protocol import bundle_hash

    chain = Subtensor(client)
    seed_height = await client.finalized_block()
    seed_at = (await client.timestamp(block=seed_height)).timestamp()
    commit_at = int((await client.timestamp()).timestamp()) + 15
    reveal_at = commit_at + 15
    # Deliberately accelerated times only for this isolated transport exercise.
    r = "local-chain/deadline-" + str(seed_height)
    ctx = await chain.context(netuid, [r], commit_at, reveal_at, seed_at)
    txs = []

    async def measure(name, awaitable):
        start = monotonic()
        response = await awaitable
        raw = await client._substrate.raw.rpc_request("chain_getBlock", [response.block_hash])
        index = int(response.extrinsic_id.split("-")[1])
        wire = bytes.fromhex(raw["block"]["extrinsics"][index].removeprefix("0x"))
        txs.append(
            {
                "operation": name,
                "encoded_bytes": len(wire),
                "extrinsic": response.extrinsic_id,
                "fee_local_tao": str(response.fee),
                "reveal_round": response.data.get("reveal_round"),
                "seconds_to_finality": round(monotonic() - start, 3),
            }
        )
        print(name, response.extrinsic_id, flush=True)
        return response

    async def after(when):
        while (await client.timestamp(block=await client.finalized_block())).timestamp() < when:
            await asyncio.sleep(0.5)
        return await chain.block_at_or_after(when)

    salt = secrets.token_bytes(32)
    reveal = {
        "round": r,
        "hotkey": miner.ss58_address,
        "salt": salt.hex(),
        "bundle": {"round": r, "hotkey": miner.ss58_address, "schedules": []},
    }
    original = bundle_hash(reveal["bundle"], salt).hex()
    await measure("miner commitment", chain.commit(ctx, {r: original}, miner))
    await after(commit_at)
    validators = sorted(validators, key=lambda v: public_key(v.ss58_address))
    with TemporaryDirectory() as directory:
        stores = [Store(Path(directory) / f"{i}.sqlite") for i in range(2)]
        signatures = {}
        for db, v in zip(stores, validators, strict=True):
            events, _ = await receipt_history(chain, ctx)
            header, signatures[v.ss58_address] = sign_batch(ctx, events, db, [reveal], v)
        await measure(
            "reveal receipt",
            chain.anchor("receipt", {"header": header, "signatures": signatures}, validators[0]),
        )
        source = {
            "series": "local",
            "revision": "simulation",
            "complete": True,
            "intervals": 1,
            "digest": digest(["9.75"]),
        }
        snapshot_votes = {
            v.ss58_address: sign(v, encode(snapshot_header(ctx, source))) for v in validators
        }
        await measure(
            "source snapshot",
            chain.anchor(
                "snapshot",
                {"snapshots": [{"source": source, "signatures": snapshot_votes}]},
                validators[1],
            ),
        )
        checkpoint_height = await after(reveal_at)
        key = settlement_key(ctx, r, "nyiso", "storage", reveal_at)
        manifests = []
        for db in stores:
            events, _ = await receipt_history(chain, ctx)
            accepted, refs = verify_receipt_batches(ctx, events, db)
            if accepted != {miner.ss58_address: reveal} or len(refs) != 1:
                raise ValueError("the on-chain receipt did not verify")
            # Exercise certifies synthetic test input. The calendar CLI uses
            # independently archived operator inputs and alken.catalog.
            snapshots = await chain.events(ctx, seed_height, checkpoint_height)
            if (
                select_snapshot(ctx, snapshots, "local", reveal_at) != source
                or db.put(["9.75"]) != source["digest"]
            ):
                raise ValueError("the signed local input snapshot did not verify")
            sources = {"local": source}
            manifests.append(
                make_manifest(
                    ctx,
                    events,
                    db,
                    key,
                    {"case": {"prices": "local"}},
                    sources,
                    adapter_version="local-test",
                    scoring_version="local-test",
                    frozen_scenarios={
                        "case": {
                            "id": "case",
                            "source": "synthetic",
                            "round": r,
                            "market": "nyiso",
                            "template": "storage",
                        }
                    },
                )
            )
        ref = digest(manifests[0])
        await measure(
            "settlement proposal",
            chain.anchor("proposal", {"key": key, "attempt": 0, "digest": ref}, validators[0]),
        )
        events = await chain.events(ctx, checkpoint_height, await client.finalized_block())
        (proposal,) = [e for e in events if e.kind == "proposal" and e.data.get("key") == key]
        signatures = {
            v.ss58_address: vote(ctx, events, db, key, checkpoint_height, 0, v, m)
            for v, db, m in zip(validators, stores, manifests, strict=True)
        }
        await measure(
            "settlement certificate",
            chain.anchor(
                "certificate",
                {"key": key, "attempt": 0, "proposal": proposal.ref, "signatures": signatures},
                validators[1],
            ),
        )
        for db, m in zip(stores, manifests, strict=True):
            events = await chain.events(ctx, checkpoint_height, await client.finalized_block())
            if verified_manifest(ctx, events, db, key, checkpoint_height, m) != m:
                raise ValueError("the on-chain settlement certificate did not verify")
        # A single synthetic result has no eligible two-day miner. Exercise both
        # mechanism routes using the documented insufficient-history fallback.
        graph = await client.subnets.metagraph(
            netuid, block=await client.finalized_block(), commitments=False
        )
        # The isolated node prunes old registration state. These participants
        # were just verified as registered at the fixture seed.
        from datetime import UTC, datetime

        registrations = {n.hotkey: datetime.fromtimestamp(seed_at, UTC) for n in graph.neurons}
        from alken.scoring import rank

        for mechanism, product in enumerate(("day-ahead", "real-time")):
            ranking = rank(
                [], registrations, as_of="2026-12-11", mechanism=product, owner=graph.owner_hotkey
            )
            weights = {n.uid: float(ranking["weights"].get(n.hotkey, 0)) for n in graph.neurons}
            for validator in validators:
                await measure(
                    f"mechanism {mechanism} weights",
                    chain.weights(netuid, mechanism, weights, validator),
                )
    print(
        json.dumps(
            {
                "kind": "isolated-local-subtensor",
                "seed_block": seed_height,
                "genesis": ctx.genesis,
                "validators": list(ctx.permits),
                "certified_manifest": ref,
                "transactions": txs,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", default="ws://127.0.0.1:19944")
    parser.add_argument(
        "--weights-status", action="store_true", help="Read active rows and pending commitments"
    )
    parser.add_argument(
        "--round-only", action="store_true", help="Reuse already prepared development subnet"
    )
    parser.add_argument("--setup-only", action="store_true")
    parser.add_argument("--inspect", action="store_true")
    asyncio.run(run(parser.parse_args()))

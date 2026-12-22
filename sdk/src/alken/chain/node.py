"""Shared round operations for the miner and validator commands."""

from __future__ import annotations

import json
import secrets
import sqlite3
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from bittensor import Wallet, WalletSigner

from alken.protocol import bundle_hash
from alken.rounds import get, on

from .evidence import Event, Pending, digest
from .signing import public_key
from .subtensor import expand_settlement


def read_json(path):
    return json.loads(Path(path).read_text())


def add_node_options(parser, *, wallet=False):
    parser.add_argument(
        "--round", required=True, help="Operating day/round name, such as 2026-12-23/day-ahead-2"
    )
    parser.add_argument(
        "--state", required=True, help="Path to this participant's private SQLite database"
    )
    parser.add_argument(
        "--network", default="local", help="Bittensor network name or WebSocket endpoint"
    )
    parser.add_argument("--netuid", required=True, type=int)
    if wallet:
        parser.add_argument("--wallet", required=True, help="Existing wallet name or wallet/hotkey")
        parser.add_argument(
            "--hotkey", default="default", help="Existing hotkey name in the wallet"
        )


def identity(args):
    wallet = Wallet(args.wallet, args.hotkey)
    return wallet, WalletSigner(wallet, "hotkey")


async def context(chain, args):
    round_ = get(args.round)
    group = [r.id for r in on(round_.day) if r.commit_at == round_.commit_at]
    return await chain.context(
        args.netuid,
        group,
        round_.commit_at.timestamp(),
        round_.reveal_at.timestamp(),
        round_.seed_at.timestamp(),
    )


def prepare(store, round_id, address, schedules):
    """Retrying identical input reuses the same salt, even across a process restart."""
    get(round_id)
    public_key(address)
    bundle = {"round": round_id, "hotkey": address, "schedules": schedules}
    scope = ["miner", address, round_id]
    reveal = store.choice(scope)
    if reveal is None:
        candidate = {
            "round": round_id,
            "hotkey": address,
            "bundle": bundle,
            "salt": secrets.token_hex(32),
        }
        bundle_hash(bundle, bytes.fromhex(candidate["salt"]))
        try:
            reveal = store.bind(scope, candidate)
        except ValueError:
            reveal = store.choice(scope)
    if reveal is None or reveal["bundle"] != bundle:
        raise ValueError("this round already holds a different prepared bundle")
    return bundle_hash(bundle, bytes.fromhex(reveal["salt"])).hex()


def released(store, round_id, address, now):
    if now < get(round_id).commit_at.timestamp():
        raise Pending("commit window is still open")
    reveal = store.choice(["miner", address, round_id])
    if reveal is None:
        raise Pending("no persisted bundle for this round")
    return reveal


async def remarks(chain, ctx, store, start, end):
    """Reuse finalized public remarks across rounds, including a growing final chunk."""
    with closing(sqlite3.connect(store.path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS remarks(
            genesis TEXT, first INTEGER, last INTEGER, events TEXT, PRIMARY KEY(genesis,first)
        )""")
        events = []
        while start <= end:
            stop = min(end, start | 127)
            row = db.execute(
                "SELECT last, events FROM remarks WHERE genesis=? AND first=?", (ctx.genesis, start)
            ).fetchone()
            last, rows = (row[0], json.loads(row[1])) if row else (start - 1, [])
            if last < stop:
                block = await chain.events(ctx, last + 1, stop)
                rows.extend(asdict(e) for e in block if e.kind != "commit")
                db.execute(
                    """INSERT INTO remarks VALUES (?,?,?,?)
                    ON CONFLICT(genesis,first) DO UPDATE SET last=excluded.last,events=excluded.events
                    WHERE excluded.last > remarks.last""",
                    (ctx.genesis, start, stop, json.dumps(rows)),
                )
                db.commit()
            for row in rows:
                if row["height"] <= stop:
                    events.extend(expand_settlement(Event(**row)))
            start = stop + 1
        return events


async def history(chain, ctx, store, seed_at):
    """Only the commitment storage at the finalized cutoff is authoritative."""
    start = await chain.block_at_or_after(seed_at)
    end = await chain.client.finalized_block()
    events = await remarks(chain, ctx, store, start, end)
    cutoff = (
        min(end, (await chain.block_at_or_after(ctx.commit_at)) - 1)
        if (await chain.client.timestamp(block=end)).timestamp() >= ctx.commit_at
        else end
    )
    authoritative = await chain.commitments(ctx, cutoff)
    return authoritative + events, end


async def receipt_history(chain, ctx):
    """Read final precommit storage and only the finalized reveal-window blocks."""
    last = await chain.client.finalized_block()
    when = (await chain.client.timestamp(block=last)).timestamp()
    if when < ctx.commit_at:
        return await chain.commitments(ctx, last), last
    first = await chain.block_at_or_after(ctx.commit_at)
    close = await chain.block_at_or_after(ctx.reveal_at) if when >= ctx.reveal_at else last + 1
    commitments = await chain.commitments(ctx, first - 1)
    events = await chain.events(ctx, first, close - 1)
    return commitments + [e for e in events if e.kind == "receipt"], last


def retain_reveal(store, ctx, commitments, reveal):
    from .evidence import verify_reveal

    verify_reveal(ctx, commitments, reveal)
    key = store.put(reveal)
    store.bind(
        ["received", ctx.genesis, ctx.netuid, ctx.seed, reveal["round"], reveal["hotkey"]], key
    )
    return key


def received(store, ctx):
    result = []
    for r in ctx.rounds:
        for miner in ctx.miners:
            ref = store.choice(["received", ctx.genesis, ctx.netuid, ctx.seed, r, miner])
            if ref:
                result.append(store.get(ref))
    return result


def pack_batch(store, header):
    index = store.choice(["batch", digest(header)])
    if index is None:
        raise Pending("no such retained index")
    return {"header": header, "reveals": [store.get(index[h]) for h in sorted(index)]}

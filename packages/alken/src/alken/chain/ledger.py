"""Compare the local score journal against all certificates in a ranking window."""

import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import asdict
from datetime import timedelta

from alken.rounds import as_day, on

from .evidence import Event, Pending, digest
from .settlement import certified_digest, settlement_key


async def anchors(chain, store, ctx, first, end):
    """Cache ranges of finalized settlement anchors across every market and round."""
    hits = []
    start = first
    while start <= end:
        stop = min(end, ((start // 128) + 1) * 128 - 1)
        scope = ["public-anchors", ctx.genesis, start, stop]
        rows = store.choice(scope)
        if rows is None:
            events = await chain.events(ctx, start, stop)
            rows = [asdict(e) for e in events if e.kind in ("proposal", "certificate")]
            store.bind(scope, rows)
        hits.extend(Event(**e) for e in rows)
        start = stop + 1
    return hits


async def reconcile_window(chain, store, journal, netuid, *, as_of, mechanism):
    day = as_day(as_of)
    if mechanism not in ("day-ahead", "real-time"):
        raise ValueError("unknown mechanism")
    end = await chain.client.finalized_block()
    final_time = (await chain.client.timestamp(block=end)).timestamp()
    graph = await chain.client.subnets.metagraph(netuid, block=end, commitments=False)
    if graph is None:
        raise ValueError("unknown subnet")
    birth = (await chain.client.timestamp(block=max(graph.network_registered_at, 1))).timestamp()
    genesis = (await chain.client._substrate.block_hash(0)).removeprefix("0x")
    groups = {}
    starts = {}
    for offset in range(13, -1, -1):
        rounds = on(day - timedelta(days=offset))
        for r in rounds:
            if r.mechanism != mechanism or not birth <= r.seed_at.timestamp() <= final_time:
                continue
            if r.checkpoint("storage").timestamp() > final_time:
                continue
            shared = [other.id for other in rounds if other.commit_at == r.commit_at]
            ctx = await chain.context(
                netuid,
                shared,
                r.commit_at.timestamp(),
                r.reveal_at.timestamp(),
                r.seed_at.timestamp(),
            )
            for template in ("storage", "consumer", "producer"):
                cutoff = int(r.checkpoint(template).timestamp())
                if cutoff > final_time:
                    continue
                if cutoff not in starts:
                    starts[cutoff] = await chain.block_at_or_after(cutoff)
                for market in r.markets:
                    if template == "producer" and market not in ("caiso", "ercot"):
                        continue
                    key = settlement_key(ctx, r.id, market, template, cutoff)
                    groups[digest(key)] = (ctx, key, starts[cutoff])
    certificates = {}
    if groups:
        by_key = defaultdict(list)
        for e in await anchors(chain, store, ctx, min(starts.values()), end):
            key = e.data.get("key")
            if key and digest(key) in groups:
                by_key[digest(key)].append(e)
        for key_id, (ctx, key, height) in groups.items():
            cert = certified_digest(ctx, by_key[key_id], key, height)
            if cert is not None:
                certificates[f"{genesis}/{netuid}/{key_id}"] = cert
    with closing(sqlite3.connect(journal.path)) as db:
        local = dict(
            db.execute(
                "SELECT identity, certificate FROM groups WHERE mechanism=? AND day BETWEEN ? AND ? AND identity LIKE ?",
                (
                    mechanism,
                    (day - timedelta(days=13)).isoformat(),
                    day.isoformat(),
                    f"{genesis}/{netuid}/%",
                ),
            )
        )
    if certificates != local:
        raise Pending(
            "ranking is waiting for the local journal to match every finalized certificate"
        )
    return certificates

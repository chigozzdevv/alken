"""Collect independent settlement votes and publish bounded, deadline-ordered remarks."""

import asyncio
import logging
from collections import defaultdict

from alken.chain.evidence import digest, encode
from alken.chain.signing import quorum
from alken.chain.subtensor import settlement_packets

log = logging.getLogger(__name__)


async def near_commit(chain, height, next_commit, *, margin):
    if next_commit is None:
        return False
    now = await chain.client.timestamp(block=height)
    return (next_commit - now).total_seconds() <= margin


class SettlementBatch:
    def __init__(self):
        self.votes = defaultdict(list)
        self.pending = defaultdict(list)
        self.status = {}

    def propose(self, stop, data):
        self.pending[stop, "proposal"].append(data)
        return "proposal queued"

    def vote(self, ctx, payload, signature, stop, publish):
        self.votes[ctx].append((payload, signature, stop, publish))
        return "vote queued"

    async def collect(self, exchange):
        for ctx, votes in self.votes.items():
            for i in range(0, len(votes), 128):
                group = votes[i : i + 128]
                try:
                    signatures = await exchange.signatures(ctx, [(p, s) for p, s, *_ in group])
                except Exception:
                    log.exception("Settlement signatures pending")
                    for payload, *_ in group:
                        self.status[payload[1][-1]] = "signature exchange pending"
                    continue
                for payload, _, stop, publish in group:
                    _, key, attempt, ref, _ = payload
                    votes_for_key = signatures[digest(payload)]
                    if not quorum(
                        ctx.permits, encode(payload), votes_for_key, ctx.signature_scheme
                    ):
                        self.status[key[-1]] = "waiting for quorum"
                    elif not publish:
                        self.status[key[-1]] = "waiting for proposer to anchor quorum"
                    else:
                        self.pending[stop, "certificate"].append(
                            {
                                "key": key,
                                "attempt": attempt,
                                "proposal": ref,
                                "signatures": votes_for_key,
                            }
                        )

    def packets(self):
        for (stop, kind), items in sorted(self.pending.items()):
            offset = 0
            try:
                for data, size in settlement_packets(kind, items):
                    yield stop, kind, data, items[offset : offset + size]
                    offset += size
            except ValueError as exc:
                log.warning("Isolating invalid settlement %s: %s", kind, exc)
                valid = []
                seen = set()
                for item in items[offset:]:
                    sid = item["key"][-1]
                    if sid in seen:
                        continue
                    try:
                        next(settlement_packets(kind, [item]))
                    except ValueError:
                        self.status[sid] = "invalid settlement packet"
                        continue
                    valid.append(item)
                    seen.add(sid)
                offset = 0
                for data, size in settlement_packets(kind, valid):
                    yield stop, kind, data, valid[offset : offset + size]
                    offset += size

    async def flush(self, chain, wallet, exchange, report, progress, next_commit):
        await self.collect(exchange)
        for stop, kind, data, chunk in self.packets():
            try:
                async with asyncio.timeout(90):
                    head = await chain.client.block()
                    if head < report["height"] or head + 1 >= stop:
                        status = f"{kind} window closed"
                    elif await near_commit(chain, head, next_commit, margin=90):
                        status = "deferred for live receipts"
                    else:
                        await chain.anchor(kind, data, wallet)
                        status = "proposed" if kind == "proposal" else "anchored quorum"
                        report["height"] = await chain.client.finalized_block()
                        if progress:
                            progress(report["height"])
            except Exception:
                log.exception("Settlement %s pending", kind)
                status = f"{kind} pending finalized scan"
            for item in chunk:
                self.status[item["key"][-1]] = status
        for group in report["groups"]:
            for sid in group.keys() & self.status.keys():
                group[sid] = self.status[sid]

"""Drive seeded deadlines, independently prove settlements and update each mechanism."""

import asyncio
import json
import logging
import time
from collections import defaultdict
from contextlib import nullcontext
from datetime import UTC, timedelta
from functools import partial

from alken.catalog import MissingRevision, from_snapshots
from alken.chain.evidence import Pending, Store, digest, eligible_batches, encode, sign_batch
from alken.chain.ledger import reconcile_window
from alken.chain.node import history, identity, read_json, received, remarks
from alken.chain.settlement import certified_digest, settlement_key
from alken.chain.signing import public_key, quorum, verify
from alken.chain.subtensor import Subtensor
from alken.chain.worker import fetch_registry, origin, run_lock, validators
from alken.evaluation import Journal, prove_scenario
from alken.execution import bounded
from alken.markets import Archive
from alken.rounds import as_day, on
from alken.scenarios import derive, verify_public_assets

from .exchange import Exchange
from .follow import advance
from .observations import maintain, publish
from .settlements import SettlementBatch, near_commit

log = logging.getLogger(__name__)


def deadlines(first_day, now):
    groups = defaultdict(list)
    for offset in range(-13, 3):
        day = now.date() + timedelta(days=offset)
        if day < first_day:
            continue
        for r in on(day):
            if r.seed_at <= now:
                groups[r.commit_at].append(r)

    def priority(rounds):
        r = rounds[0]
        if r.commit_at <= now < r.reveal_at:
            return 0, r.commit_at
        if now < r.commit_at:
            return 1, r.commit_at
        return 2, r.commit_at

    return sorted(groups.values(), key=priority)


async def receipt(chain, ctx, events, now, exchange, wallet):
    exchange.open(ctx, events)
    reveals = received(exchange.store, ctx)
    if not reveals and ctx.reveal_at - now.timestamp() > 300:
        return "listening for reveals"
    header, sig = sign_batch(ctx, events, exchange.store, reveals, exchange.signer)
    if any(e.data["header"] == header for e in eligible_batches(ctx, events, ctx.rounds[0])):
        return "receipt finalized"
    exchange.store.bind(["served-receipt", digest(header)], header)
    votes = await exchange.collect(ctx, header, sig)
    if exchange.address != min(ctx.permits, key=public_key) or not quorum(
        ctx.permits, encode(header), votes, ctx.signature_scheme
    ):
        return "collecting receipts"
    await chain.anchor("receipt", {"header": header, "signatures": votes}, wallet)
    return "receipt anchored"


class Validator:
    fixed_directory = False

    def __init__(self, args, wallet, exchange):
        self.args = args
        self.wallet = wallet
        self.exchange = exchange
        self.address = exchange.address
        self.store = exchange.store
        self.journal = Journal(args.journal)
        self.endpoint = origin(args.customer_api)
        self.proofs = {}
        self.retry_after = {}
        self.capacity = asyncio.Semaphore(args.workers)
        self.finished = set()
        self.resumed = set()
        self.progress = None
        self.registries = {}
        self.prefetch = {}

    def quorum_possible(self, ctx):
        if not self.fixed_directory:
            return True
        available = set(ctx.permits).intersection(self.exchange.peers)
        return 3 * len(available) > 2 * len(ctx.permits)

    async def registry(self, chain, ctx, r):
        if r.id in self.registries:
            return self.registries[r.id]
        scope = ["registry", ctx.genesis, ctx.netuid, ctx.seed, r.id]
        envelope = self.store.choice(scope)
        seed = await chain.block_at_or_after(r.seed_at.timestamp())
        graph = await chain.client.subnets.metagraph(ctx.netuid, block=seed, commitments=False)
        if graph is None:
            raise Pending("seed owner unavailable")
        if envelope is None:
            envelope = await asyncio.to_thread(fetch_registry, self.endpoint, r.id)
        public = verify_public_assets(
            r,
            envelope,
            graph.owner_hotkey,
            lambda a, m, s: verify(a, m, s.hex(), ctx.signature_scheme),
        )
        self.store.bind(scope, envelope)
        self.registries[r.id] = derive(r, ctx.seed, public)
        return self.registries[r.id]

    async def prove(self, ctx, events, manifest, scenario):
        async with self.capacity:
            seconds = self.args.solver_seconds
            return await asyncio.to_thread(
                bounded,
                2 * seconds + 10,
                prove_scenario,
                ctx,
                events,
                self.store,
                manifest,
                scenario,
                solver_seconds=seconds,
            )

    def queue_proof(self, ctx, events, source, scenario, reference):
        if reference not in self.proofs:
            receipts = [e for e in events if e.kind in ("commit", "receipt")]
            self.proofs[reference] = asyncio.create_task(
                self.prove(ctx, receipts, source, scenario)
            )
        return self.proofs[reference]

    def manifest(self, ctx, events, scenario):
        return from_snapshots(
            ctx,
            events,
            self.store,
            self.exchange.archive,
            scenario["round"],
            scenario["market"],
            scenario["template"],
            [scenario],
        )

    def backoff(self, reference):
        _, previous = self.retry_after.get(reference, (0, 0))
        delay = min(max(300, 2 * previous), 3600)
        self.retry_after[reference] = time.monotonic() + delay, delay

    def finish_prefetch(self, reference, sid, task):
        if self.proofs.get(reference) is not task:
            return
        self.proofs.pop(reference)
        if task.cancelled():
            return
        if error := task.exception():
            self.backoff(reference)
            log.warning("Precomputation pending %s: %s", sid, error)
            return
        try:
            self.store.bind(["proved", reference], self.store.put(task.result()))
            self.retry_after.pop(reference, None)
        except Exception:
            log.exception("Cannot cache precomputed proof for %s", sid)

    async def precompute(self, chain, groups, checkpoint, first):
        """Start at most one local proof after serving the current reveal window."""
        if self.capacity.locked():
            return
        for rounds in groups:
            key = checkpoint, rounds[0].id
            if rounds[0].reveal_at > checkpoint:
                continue
            if key not in self.prefetch:
                cases = [
                    s
                    for r in rounds
                    for s in self.registries.get(r.id, ())
                    if s["id"] not in self.finished and r.checkpoint(s["template"]) == checkpoint
                ]
                if not cases:
                    continue
                # Skip unavailable history until ordinary settlement instead of retrying each tick.
                self.prefetch[key] = None
                ctx = await self.context(chain, rounds)
                if not self.quorum_possible(ctx):
                    continue
                events, end = await history(chain, ctx, self.store, rounds[0].seed_at.timestamp())
                if end < first:
                    raise Pending("proof history predates the checkpoint")
                self.prefetch[key] = ctx, events, cases
            if self.prefetch[key] is None:
                continue
            ctx, events, cases = self.prefetch[key]
            if not cases:
                continue
            scenario = cases.pop()
            source = await asyncio.to_thread(self.manifest, ctx, events, scenario)
            reference = digest(source)
            scope = ["proved", reference]
            retry_at, _ = self.retry_after.get(reference, (0, 0))
            if reference in self.proofs or time.monotonic() < retry_at or self.store.choice(scope):
                return

            task = self.queue_proof(ctx, events, source, scenario, reference)
            task.add_done_callback(partial(self.finish_prefetch, reference, scenario["id"]))
            return

    async def settlement(self, chain, ctx, events, end, scenario, first, *, batch=None):
        while True:
            try:
                source = self.manifest(ctx, events, scenario)
                break
            except MissingRevision as missing:
                await self.exchange.recover_source(ctx, missing.reference)

        reference = digest(source)
        scope = ["proved", reference]
        ref = self.store.choice(scope)
        try:
            expected = self.store.get(ref) if ref is not None else None
        except Pending:
            expected = None
        if expected is None:
            retry_at, _ = self.retry_after.get(reference, (0, 0))
            if time.monotonic() < retry_at:
                return "proof retry scheduled"
            task = self.queue_proof(ctx, events, source, scenario, reference)
            if not task.done() and not self.args.once:
                return "proving"
            try:
                expected = await task
            except Exception:
                if not self.args.once:
                    self.backoff(reference)
                raise
            finally:
                self.proofs.pop(reference, None)
            self.retry_after.pop(reference, None)
            self.store.bind(scope, self.store.put(expected))

        if certified_digest(ctx, events, source["key"], first) is not None:
            raise Pending("an existing group certificate requires group settlement")
        status = await advance(
            chain,
            ctx,
            events,
            self.store,
            self.wallet,
            self.exchange.signer,
            expected,
            first,
            end,
            self.exchange.collect,
            batch=batch,
        )
        if status == "certified":
            records = await asyncio.to_thread(
                self.journal.record,
                ctx,
                events,
                self.store,
                expected,
                first,
                [scenario],
                solver_seconds=self.args.solver_seconds,
            )
            self.finished.add(scenario["id"])
            return "scored" if records else "void"
        return status

    async def context(self, chain, rounds):
        r = rounds[0]
        ids = [x.id for x in rounds]
        ctx = await chain.context(
            self.args.netuid,
            ids,
            r.commit_at.timestamp(),
            r.reveal_at.timestamp(),
            r.seed_at.timestamp(),
        )
        self.store.bind(["validator-network", self.address], [ctx.genesis, ctx.netuid])
        if self.address not in ctx.permits:
            raise Pending("hotkey lacks a seed-block permit")
        return ctx

    async def resume(self, chain, ctx, r, now):
        if r.id in self.resumed:
            return
        cases = await self.registry(chain, ctx, r)
        due = [s for s in cases if r.checkpoint(s["template"]) <= now]
        completed = await asyncio.to_thread(self.journal.completed, ctx, due, self.store)
        self.finished.update(completed)
        self.resumed.add(r.id)
        if cases and all(s["id"] in self.finished for s in cases):
            self.finished.add(r.id)

    async def group(self, chain, rounds, now, *, batch=None):
        r = rounds[0]
        ids = [x.id for x in rounds]
        ctx = await self.context(chain, rounds)
        if not self.args.submit:
            return {"rounds": ids, "status": "permit verified, publication disabled"}
        if r.commit_at <= now < r.reveal_at:
            first = await chain.block_at_or_after(ctx.commit_at)
            end = await chain.client.finalized_block()
            commits = await chain.commitments(ctx, first - 1)
            self.exchange.open(ctx, commits)
            events = await remarks(chain, ctx, self.store, first, end)
            return {
                "rounds": ids,
                "status": await receipt(
                    chain, ctx, commits + events, now, self.exchange, self.wallet
                ),
            }

        report = {"rounds": ids}
        for active in rounds:
            if active.id in self.finished:
                continue
            try:
                if now >= active.checkpoint("storage"):
                    await self.resume(chain, ctx, active, now)
                elif active.id not in self.registries:
                    scope = ["registry", ctx.genesis, ctx.netuid, ctx.seed, active.id]
                    if now < r.commit_at or self.store.choice(scope) is not None:
                        await self.registry(chain, ctx, active)
            except (OSError, ValueError, Pending) as exc:
                report[active.id] = str(exc)
        if all(r.id in self.finished for r in rounds):
            return report
        events, end = await history(chain, ctx, self.store, r.seed_at.timestamp())
        if now < max(x.checkpoint("producer") for x in rounds):
            report["published"] = await publish(
                chain, ctx, events, rounds, now, self.exchange, self.wallet
            )
        heights = {}
        for r in rounds:
            if r.id in self.finished or now < r.checkpoint("storage"):
                continue
            try:
                scenarios = await self.registry(chain, ctx, r)
                await self.exchange.recover_batches(ctx, events, r.id)
            except (OSError, ValueError, Pending) as exc:
                report[r.id] = str(exc)
                continue
            for s in scenarios:
                sid = s["id"]
                due = r.checkpoint(s["template"])
                if due > now or sid in self.finished:
                    continue
                try:
                    if due not in heights:
                        heights[due] = await chain.block_at_or_after(due.timestamp())
                    first = heights[due]
                    if not self.quorum_possible(ctx):
                        key = settlement_key(
                            ctx, r.id, s["market"], s["template"], int(due.timestamp())
                        ) + [sid]
                        if certified_digest(ctx, events, key, first) is None:
                            report[sid] = "insufficient configured validators for seed quorum"
                            continue
                    report[sid] = await self.settlement(
                        chain, ctx, events, end, s, first, batch=batch
                    )
                except Exception as exc:
                    report[sid] = {"pending": str(exc)}
                    log.warning(
                        "Settlement pending %s: %s",
                        sid,
                        exc,
                        exc_info=log.isEnabledFor(logging.DEBUG),
                    )
            if all(s["id"] in self.finished for s in scenarios):
                self.finished.add(r.id)
        return report

    async def weights(self, chain, now, end):
        netuid = self.args.netuid
        graph = await chain.client.subnets.metagraph(netuid, block=end, commitments=False)
        if graph is None or self.address not in {v.hotkey for v in graph.validators}:
            raise Pending("current validator permit required")
        genesis = (await chain.client._substrate.block_hash(0)).removeprefix("0x")
        self.store.bind(["validator-network", self.address], [genesis, netuid])
        epoch = graph.last_step
        result = {}
        for index, mechanism in enumerate(("day-ahead", "real-time")):
            scope = ["submitted", genesis, netuid, self.address, index, epoch]
            if self.store.choice(scope) is not None:
                continue
            try:
                certificates = await reconcile_window(
                    chain, self.store, self.journal, netuid, as_of=now.date(), mechanism=mechanism
                )
                current, registrations = await chain.registrations(netuid)
                ranking = self.journal.ranking(
                    registrations,
                    as_of=now.date(),
                    mechanism=mechanism,
                    owner=current.owner_hotkey,
                    genesis=genesis,
                    netuid=netuid,
                    certificates=certificates,
                )
                weights = {
                    n.uid: float(ranking["weights"].get(n.hotkey, 0)) for n in current.neurons
                }
                if not any(weights.values()):
                    raise Pending("no registered destination for the mechanism weights")
                tx = await chain.weights(netuid, index, weights, self.wallet)
                if not tx.extrinsic_id:
                    raise Pending("weight submission has no finalized reference")
                result[mechanism] = self.store.bind(scope, tx.extrinsic_id)
            except Exception as exc:
                log.debug("Weight submission pending for %s", mechanism, exc_info=True)
                result[mechanism] = {"pending": str(exc)}
        return result

    async def once(self, chain, *, last_day=None):
        end = await chain.client.finalized_block()
        now = (await chain.client.timestamp(block=end)).astimezone(UTC)
        report = {"height": end, "groups": []}
        groups = [
            rounds
            for rounds in deadlines(self.args.first_day, now)
            if not last_day or rounds[0].day <= last_day
        ]
        batch = SettlementBatch()
        for rounds in groups:
            if all(r.id in self.finished for r in rounds):
                continue
            try:
                entry = await self.group(chain, rounds, now, batch=batch)
                if self.progress:
                    report["height"] = await chain.client.finalized_block()
                    self.progress(report["height"])
            except Exception as exc:
                log.debug("Round group pending at %s", rounds[0].commit_at, exc_info=True)
                entry = {"rounds": [r.id for r in rounds], "pending": str(exc)}
            report["groups"].append(entry)
            if rounds[0].commit_at <= now < rounds[0].reveal_at:
                if (
                    entry.get("status") == "receipt finalized"
                    and not self.args.once
                    and now < rounds[0].reveal_at - timedelta(minutes=5)
                ):
                    try:
                        async with asyncio.timeout(5):
                            await self.precompute(chain, groups, rounds[0].commit_at, end)
                    except Exception:
                        log.info("Deferring proof preparation to settlement", exc_info=True)
                return report
        self.prefetch.clear()
        if self.args.submit and now >= on(self.args.first_day)[0].seed_at:
            next_commit = min(
                (rs[0].commit_at for rs in groups if rs[0].commit_at > now), default=None
            )
            await batch.flush(chain, self.wallet, self.exchange, report, self.progress, next_commit)
            head = await chain.client.finalized_block()
            report["height"] = head
            if not await near_commit(chain, head, next_commit, margin=180):
                report["weights"] = await self.weights(chain, now, head)
        return report


def add_run_command(commands):
    p = commands.add_parser(
        "run", help="operate a validator continuously across all configured rounds"
    )
    for option in ("state", "journal", "archive", "wallet", "validators", "customer-api"):
        p.add_argument("--" + option, required=True)
    p.add_argument("--first-day", required=True, type=as_day)
    p.add_argument("--netuid", required=True, type=int)
    p.add_argument("--network", default="local")
    p.add_argument("--hotkey", default="default")
    p.add_argument("--bind", default="127.0.0.1")
    p.add_argument("--port", default=8092, type=int)
    p.add_argument("--workers", default=1, type=int)
    p.add_argument("--interval", default=12, type=int)
    p.add_argument("--solver-seconds", default=90, type=int)
    p.add_argument("--once", action="store_true")
    p.add_argument(
        "--submit", action="store_true", help="serve peers, sign evidence and publish transactions"
    )


async def run(args):
    import bittensor as bt

    if not 1 <= args.interval <= 300 or args.workers < 1 or args.solver_seconds < 1:
        raise ValueError("use positive worker and proof budgets and a 1–300 second interval")
    wallet, signer = identity(args)
    peers = validators(read_json(args.validators))
    if signer.ss58_address not in peers:
        raise ValueError("include this validator in the peer directory")
    state = Store(args.state)
    exchange = Exchange(signer, peers, state, Archive(args.archive))
    worker = Validator(args, wallet, exchange)
    server = exchange.serve(args.bind, args.port) if args.submit else nullcontext()
    with run_lock(state.path), server:
        async with asyncio.TaskGroup() as tasks:
            if args.submit and not args.once:
                tasks.create_task(maintain(exchange.archive))
            while True:
                try:
                    async with bt.Subtensor(args.network) as client:
                        chain = Subtensor(client)
                        while True:
                            result = await worker.once(chain)
                            if args.once:
                                return result
                            print(json.dumps(result, sort_keys=True), flush=True)
                            await asyncio.sleep(args.interval)
                except Exception:
                    if args.once:
                        raise
                    log.exception("Validator cycle failed")
                await asyncio.sleep(args.interval)

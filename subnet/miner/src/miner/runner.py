"""Reference miner orchestration against one subnet and explicitly configured validators."""

import asyncio
import json
import logging
import time
from datetime import UTC, datetime, timedelta

from alken.chain.evidence import Pending, digest, last_commitments
from alken.chain.node import identity, prepare
from alken.chain.peer import request
from alken.chain.signing import verify
from alken.chain.subtensor import Subtensor
from alken.chain.worker import fetch_registry, origin, run_lock, validators
from alken.markets import Archive
from alken.protocol import bundle_hash
from alken.reference import plan_from_archive
from alken.rounds import get, on
from alken.scenarios import derive, verify_public_assets


def load_planner(spec):
    from importlib import import_module

    if not spec:
        return plan_from_archive
    module, separator, name = spec.partition(":")
    if not separator or not module or not name.isidentifier():
        raise ValueError("use --planner module:function")
    try:
        planner = getattr(import_module(module), name)
    except (ImportError, AttributeError) as exc:
        raise ValueError(f"cannot load miner planner {spec}") from exc
    if not callable(planner):
        raise ValueError("planner must be callable")
    return planner


def validate_plans(scenarios, plans):
    from alken.simulator import project

    if not isinstance(plans, list):
        raise ValueError("planner must return a list of schedules")
    available = {s["id"]: s for s in scenarios}
    for plan in plans:
        sid = plan.get("scenario") if isinstance(plan, dict) else None
        if not isinstance(sid, str) or sid not in available:
            raise ValueError("planner returned an unknown or duplicate scenario")
        project(available.pop(sid), plan)


def groups_at(now):
    """All seeded, live UTC deadlines, with simultaneous rounds in commitment order."""
    instant = datetime.fromtimestamp(now, UTC)
    groups = {}
    for offset in range(3):
        for r in on(instant.date() + timedelta(days=offset)):
            if r.seed_at <= instant < r.reveal_at:
                groups.setdefault(r.commit_at.timestamp(), []).append(r)
    return [tuple(sorted(rounds, key=lambda r: r.id)) for _, rounds in sorted(groups.items())]


class Miner:
    def __init__(
        self,
        store,
        archive,
        netuid,
        wallet,
        signer,
        peers,
        registry,
        *,
        clock=time.time,
        planner=plan_from_archive,
        send=request,
        lead_minutes=60,
    ):
        if not 1 <= lead_minutes <= 1440:
            raise ValueError("planning lead must be between 1 and 1440 minutes")
        self.lead_seconds = lead_minutes * 60
        self.store = store
        self.archive = archive
        self.netuid = netuid
        self.wallet = wallet
        self.signer = signer
        self.address = signer.ss58_address
        self.peers = validators(peers)
        self.registry = registry
        self.clock = clock
        self.planner = planner
        self.send = send

    def scope(self, ctx):
        return ["reference-miner", ctx.genesis, ctx.netuid, ctx.seed, self.address]

    async def context(self, chain, rounds):
        r = rounds[0]
        ctx = await chain.context(
            self.netuid,
            [x.id for x in rounds],
            r.commit_at.timestamp(),
            r.reveal_at.timestamp(),
            r.seed_at.timestamp(),
        )
        self.store.bind(["reference-miner-network", self.address], [ctx.genesis, ctx.netuid])
        if self.address not in ctx.miners:
            raise Pending("miner is not registered for this deadline")
        return ctx

    async def drafts(self, chain, ctx):
        group = [*self.scope(ctx), "drafts", list(ctx.rounds)]
        stored = self.store.choice(group)
        if stored is not None:
            return {rid: item["schedules"] for rid, item in stored.items()}
        seed_block = await chain.block_at_or_after(get(ctx.rounds[0]).seed_at.timestamp())
        graph = await chain.client.subnets.metagraph(
            ctx.netuid, block=seed_block, commitments=False
        )
        if graph is None:
            raise Pending("subnet owner unavailable at the seed block")
        drafts = {}
        registry = {}
        for rid in ctx.rounds:
            r = get(rid)
            envelope = await asyncio.to_thread(self.registry, rid)
            try:
                public = verify_public_assets(
                    r,
                    envelope,
                    graph.owner_hotkey,
                    lambda a, m, s: verify(a, m, s.hex(), ctx.signature_scheme),
                )
                registry[rid] = derive(r, ctx.seed, public)
            except (ValueError, TypeError, ArithmeticError, KeyError) as exc:
                raise ValueError(f"invalid owner-signed public registry for {rid}") from exc
            drafts[rid] = {"registry": envelope}
        plans = {}
        for rid, scenarios in registry.items():
            plans[rid] = await asyncio.to_thread(self.planner, scenarios, self.archive)
            validate_plans(scenarios, plans[rid])
            drafts[rid]["schedules"] = plans[rid]
        if not any(plans.values()):
            raise Pending("no complete precommit history in the market archive")
        # Capture every schedule in one transaction before generating any salts.
        # A restart between preparations can then finish the same commitment vector.
        self.store.bind(group, drafts)
        return plans

    async def commit(self, chain, rounds):
        ctx = await self.context(chain, rounds)
        plans = await self.drafts(chain, ctx)
        hashes = {rid: prepare(self.store, rid, self.address, plans[rid]) for rid in ctx.rounds}
        last = await chain.client.finalized_block()
        commits = last_commitments(ctx, await chain.commitments(ctx, last))
        if all(commits.get((self.address, rid)) == h for rid, h in hashes.items()):
            return "already-finalized"
        if self.clock() >= ctx.commit_at:
            raise Pending("commit deadline passed while preparing schedules")
        await chain.commit(ctx, hashes, self.wallet)
        return "committed"

    async def push(self, chain, rounds):
        ctx = await self.context(chain, rounds)
        drafts = self.store.choice([*self.scope(ctx), "drafts", list(ctx.rounds)])
        if drafts is None:
            return {rid: "no-reference-miner-draft" for rid in ctx.rounds}
        height = await chain.block_at_or_after(ctx.commit_at)
        commits = last_commitments(ctx, await chain.commitments(ctx, height - 1))
        peers = {h: url for h, url in self.peers.items() if h in ctx.permits}
        if not peers:
            raise Pending("none of the configured receivers held a seed-block permit")
        report = {}
        for rid in ctx.rounds:
            reveal = self.store.choice(["miner", self.address, rid])
            expected = {"round": rid, "hotkey": self.address, "schedules": drafts[rid]["schedules"]}
            if (
                reveal is None
                or reveal["bundle"] != expected
                or bundle_hash(expected, bytes.fromhex(reveal["salt"])).hex()
                != commits.get((self.address, rid))
            ):
                report[rid] = "no-matching-finalized-commitment"
                continue
            report[rid] = {}
            for peer, url in peers.items():
                ack = [*self.scope(ctx), "validator-ack", rid, peer]
                if self.store.choice(ack) is not None:
                    report[rid][peer] = "already-delivered"
                    continue
                if not ctx.commit_at <= self.clock() < ctx.reveal_at:
                    report[rid][peer] = "outside-reveal-window"
                    continue
                try:
                    receipt = await asyncio.to_thread(
                        self.send, url, "/v1/reveal", self.signer, peer, body=reveal
                    )
                    if receipt != {"digest": digest(reveal)}:
                        raise ValueError("signed receiver response did not match the reveal")
                    self.store.bind(ack, receipt)
                    report[rid][peer] = "delivered"
                except (OSError, Pending, ValueError) as exc:
                    report[rid][peer] = f"pending: {exc}"
        return report

    async def once(self, chain, *, first_day=None, last_day=None):
        last = await chain.client.finalized_block()
        chain_time = (await chain.client.timestamp(block=last)).timestamp()
        # A local clock running ahead of finality must never reveal early or
        # replace a still-active commitment with hashes for the next deadline.
        now = min(self.clock(), chain_time)
        reports = []
        for rounds in groups_at(now):
            r = rounds[0]
            if (first_day and r.day < first_day) or (last_day and r.day > last_day):
                continue
            committing = now < r.commit_at.timestamp()
            if committing and self.clock() >= r.commit_at.timestamp():
                break
            if committing and now < r.commit_at.timestamp() - self.lead_seconds:
                reports.append(
                    {"rounds": [x.id for x in rounds], "result": "waiting-for-planning-window"}
                )
                break
            try:
                outcome = await (
                    self.commit(chain, rounds) if committing else self.push(chain, rounds)
                )
            except (ValueError, Pending, OSError) as exc:
                outcome = {"pending": str(exc)}
            reports.append({"rounds": [x.id for x in rounds], "result": outcome})
            # Commitment storage holds just one vector per hotkey. A later
            # seeded group must wait for the preceding cutoff to finalize.
            if committing:
                break
        return reports


def add_run_command(commands):
    p = commands.add_parser("run", help="plan, commit and reveal upcoming rounds continuously")
    p.add_argument("--state", required=True, help="one private state database per miner and subnet")
    p.add_argument(
        "--archive", required=True, help="local archive of precommit market observations"
    )
    p.add_argument("--network", default="local")
    p.add_argument("--netuid", required=True, type=int)
    p.add_argument("--wallet", required=True)
    p.add_argument("--hotkey", default="default")
    p.add_argument(
        "--customer-api", required=True, help="origin serving the signed public customer lists"
    )
    p.add_argument(
        "--validators",
        required=True,
        help="local JSON map of validator SS58 hotkeys to HTTPS origins",
    )
    p.add_argument(
        "--planner", help="trusted Python module:function accepting (scenarios, archive)"
    )
    p.add_argument("--interval", default=12, type=int, help="seconds between checks")
    p.add_argument(
        "--lead-minutes",
        type=int,
        default=60,
        help="prepare this many minutes before the commitment deadline",
    )
    p.add_argument("--once", action="store_true", help="process the current deadlines and exit")


async def run(args, store):
    import bittensor as bt
    from alken.chain.node import read_json

    endpoint = origin(args.customer_api)
    if not 1 <= args.interval <= 300:
        raise ValueError("--interval must be between 1 and 300 seconds")
    wallet, signer = identity(args)
    miner = Miner(
        store,
        Archive(args.archive),
        args.netuid,
        wallet,
        signer,
        read_json(args.validators),
        lambda rid: fetch_registry(endpoint, rid),
        planner=load_planner(args.planner),
        lead_minutes=args.lead_minutes,
    )
    with run_lock(store.path):
        while True:
            try:
                async with bt.Subtensor(args.network) as client:
                    report = await miner.once(Subtensor(client))
                if args.once:
                    return report
                print(json.dumps(report, sort_keys=True), flush=True)
            except Exception:
                if args.once:
                    raise
                logging.getLogger(__name__).exception("miner cycle failed")
            await asyncio.sleep(args.interval)

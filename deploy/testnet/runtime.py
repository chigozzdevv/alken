"""Scoped trial workers for Alken's public testnet subnet."""

import argparse
import asyncio
import json
import logging
import sqlite3
import time
from contextlib import closing, nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import bittensor as bt
from alken import forecast, reference
from alken.chain.evidence import Pending, Store, digest, hash32, last_commitments
from alken.chain.signing import public_key
from alken.chain.subtensor import Subtensor
from alken.chain.worker import fetch_registry, run_lock
from alken.markets import Archive
from alken.rounds import as_day, on
from miner.runner import Miner, load_planner
from validator.exchange import Exchange
from validator.observations import maintain
from validator.runner import Validator

from deploy.testnet.dispatch import LEAD_MINUTES, VERSION, DispatchPairs
from deploy.testnet.status import TESTNET, TESTNET_ALIAS, TESTNET_GENESIS
from deploy.testnet.trial import campaign_starts, closes_at, journal, planned_slots

NETUID = 713
REGISTRATION = 8654677
REGISTRY = "http://127.0.0.1:8780"
ROLES = ("baseline", "forecast", "copier", "clone", "late")
NODES = ("v1", "v2", "m1", "m2", "m3", "m4", "m5")
EXTRA_ROLES = {"m6": "statistical", "m7": "learned", "m8": "risk-aware"}


def extra_participants(keys, path):
    if path is None or not path.exists():
        return {}
    extras = json.loads(path.read_text())
    if not isinstance(extras, dict) or not extras.keys() <= EXTRA_ROLES.keys():
        raise ValueError("Unknown additional miner")
    seen = set(keys.values())
    for address in extras.values():
        if not isinstance(address, str) or address in seen:
            raise ValueError("Expected distinct miner hotkeys")
        public_key(address)
        seen.add(address)
    return extras


async def verify_network(client, keys):
    if await client._substrate.block_hash(0) != TESTNET_GENESIS:
        raise ValueError("Unexpected network")
    height = await client.finalized_block()
    graph = await client.subnets.metagraph(NETUID, block=height, commitments=False)
    if (
        not graph
        or graph.network_registered_at != REGISTRATION
        or graph.owner_hotkey != keys["v1"]
        or len(set(keys.values())) != len(NODES)
        or set(keys) != set(NODES)
    ):
        raise ValueError("Unexpected testnet subnet or participants")
    return height, graph


class TrialValidator(Validator):
    fixed_directory = True

    async def registry(self, chain, ctx, r):
        scenarios = await super().registry(chain, ctx, r)
        path = Path("registries") / (r.id + ".json")
        if not path.exists():
            envelope = self.store.choice(["registry", ctx.genesis, ctx.netuid, ctx.seed, r.id])
            if envelope is None:
                raise Pending("Missing signed registry")
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            publish(path, envelope)
        return scenarios


class TrialMiner(Miner):
    def __init__(self, *args, role, forecast_hotkey, trial_start, **kwargs):
        if role not in ROLES:
            raise ValueError("Unknown miner role")
        planner = reference.plan_from_archive if role == "baseline" else forecast.plan_from_archive
        super().__init__(*args, planner=planner, **kwargs)
        self.role = role
        self.forecast_hotkey = forecast_hotkey
        self.trial_start = trial_start

    async def commit(self, chain, rounds):
        if self.role != "copier":
            return await super().commit(chain, rounds)
        ctx = await self.context(chain, rounds)
        end = await chain.client.finalized_block()
        previous = [
            r.commit_at.timestamp()
            for day in (rounds[0].day - timedelta(days=1), rounds[0].day)
            for r in on(day)
            if self.trial_start <= day and r.commit_at < rounds[0].commit_at
        ]
        prior = max(previous, default=rounds[0].seed_at.timestamp())
        events = [e for e in await chain.commitments(ctx, end) if e.time >= prior]
        commits = last_commitments(ctx, events)
        hashes = {rid: commits.get((self.forecast_hotkey, rid)) for rid in ctx.rounds}
        if not all(hashes.values()):
            raise Pending("Waiting for this deadline's forecast commitment")
        if all(commits.get((self.address, rid)) == h for rid, h in hashes.items()):
            return "already-finalized"
        await chain.commit(ctx, hashes, self.wallet)
        return "copied-forecast-hash"

    async def push(self, chain, rounds):
        if self.role == "late":
            return "withheld-for-deadline-test"
        if self.role == "copier":
            return "copied-hash-has-no-valid-reveal"
        return await super().push(chain, rounds)


def publish(path, data):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, separators=(",", ":"), allow_nan=False))
    temporary.chmod(0o644)
    temporary.replace(path)


def certified_voids(rows, store, public_ids):
    reasons = {}
    for identity, (certificate, outcomes) in rows.items():
        if outcomes or not hash32(certificate):
            continue
        try:
            proof = store.get(certificate)
        except Pending:
            continue
        key = proof.get("key", [])
        if len(key) != 7 or key[-1] not in public_ids:
            continue
        if identity != f"{TESTNET_GENESIS[2:]}/{NETUID}/{digest(key)}":
            continue
        entry = proof["scenarios"].get(key[-1], {})
        reason = entry.get("reason")
        if entry.get("status") == "void" and reason in ("missing-data", "receipt-outage"):
            reasons[key[-1]] = {"reason": reason, "certificate": certificate}
    return reasons


def pending_reasons(groups, public_ids):
    reasons = {}
    for group in groups:
        for sid, value in group.items():
            if sid not in public_ids:
                continue
            if value == "insufficient configured validators for seed quorum":
                reasons[sid] = "quorum"
            elif (
                value in ("proof retry scheduled", "proving")
                or isinstance(value, dict)
                and str(value.get("pending", "")).startswith("benchmark proof pending")
            ):
                reasons[sid] = "benchmark"
    return reasons


def score_digests(path, first, last):
    return _digests(journal(path, first, last, TESTNET_GENESIS[2:], NETUID))


def _digests(rows):
    results = {}
    for identity, (certificate, outcomes) in rows.items():
        if not hash32(certificate):
            continue
        for outcome in outcomes:
            scenario = outcome["scenario"]
            if scenario["source"] != "synthetic" or not outcome["profits"]:
                continue
            sid = scenario["id"]
            if sid in results:
                raise ValueError(f"Overlapping certificates for {sid}")
            results[sid] = digest([identity, certificate, outcome])
    return results


class WorkerStatus:
    def __init__(self, node, directory, first, last, journal=None, store=None):
        self.node = node
        self.path = directory / "status.json"
        self.first, self.last = first, last
        self.journal = journal
        self.next_progress = 0
        self.store = store
        self.reasons = {}
        self.public_ids = (
            {
                sid
                for i in range((last - first).days + 1)
                for r in on(first + timedelta(days=i))
                for sid, _, _ in planned_slots(r)
            }
            if store
            else set()
        )

    def progress(self, height):
        if time.monotonic() >= self.next_progress:
            self.write("running", height, in_cycle=True)

    def write(self, phase, height=None, *, in_cycle=False, groups=None):
        updated = int(time.time())
        self.next_progress = time.monotonic() + 30
        scores = {}
        voids = {}
        if self.journal is not None:
            try:
                rows = journal(self.journal, self.first, self.last, TESTNET_GENESIS[2:], NETUID)
                scores = _digests(rows)
            except Exception:
                scores = None
                phase = "retrying"
                logging.getLogger(__name__).exception("Score summary unavailable")
        if self.store and self.journal is not None and scores is not None:
            try:
                voids = certified_voids(rows, self.store, self.public_ids)
                if groups is not None:
                    self.reasons = pending_reasons(groups, self.public_ids)
            except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
                logging.getLogger(__name__).exception("Settlement diagnostics unavailable")
        data = {
            "node": self.node,
            "updated": updated,
            "height": height,
            "phase": phase,
            "scores": scores,
        }
        if self.store:
            data.update(voids=voids, pending=self.reasons)
        if in_cycle:
            data["inCycle"] = True
        try:
            publish(self.path, data)
        except OSError:
            logging.getLogger(__name__).exception("Worker status unavailable")


def snapshot(source, target):
    tmp = target.with_suffix(".partial")
    with (
        closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(tmp)) as dest,
    ):
        src.backup(dest, pages=128)
    tmp.chmod(0o640)
    tmp.replace(target)


async def check_seed(chain, seed, keys):
    h = await chain.block_at_or_after(seed.timestamp())
    client = chain.client
    g = await client.subnets.metagraph(NETUID, block=h, commitments=False)
    if not g or g.owner_hotkey != keys["v1"]:
        raise ValueError("Invalid trial owner at first seed")
    if not {keys["v1"], keys["v2"]} <= {n.hotkey for n in g.validators}:
        raise Pending("Both trial permits are required at the first seed")
    miners = [g.by_hotkey(keys[f"m{i}"]) for i in range(1, 6)]
    if not all(miners) or len({n.coldkey for n in miners} | {g.owner_coldkey}) != 6:
        raise Pending("Five separately registered miners required at first seed")
    if await client.subnets.mechanism_count(
        NETUID, block=h
    ) != 2 or await client.subnets.mechanism_emission_split(NETUID, block=h):
        raise Pending("Expected two evenly split mechanisms at first seed")
    if not await client.query(
        bt.storage.SubtensorModule.FirstEmissionBlockNumber, [NETUID], block=h
    ):
        raise Pending("Emissions were not active at the first seed")


def planner_spec(node):
    return "alken.strategies:" + EXTRA_ROLES[node].replace("-", "_")


def registered(graph, address):
    miner = graph.by_hotkey(address)
    if miner is None:
        return False
    if any(n.hotkey != address and n.coldkey == miner.coldkey for n in graph.neurons):
        raise ValueError("Additional trial miners require separate ownership")
    return True


async def launch(node, first, keys, report_dir, extras=None):
    validator = node.startswith("v")
    additional = node in EXTRA_ROLES
    index = int(node[1:])
    wallet = bt.Wallet("alken", ("validator" if validator else "miner") + str(index))
    signer = bt.WalletSigner(wallet, "hotkey")
    expected = (extras or {}).get(node) if additional else keys[node]
    if signer.ss58_address != expected:
        raise ValueError("Unexpected local signer")
    peers = {keys["v1"]: "http://127.0.0.1:8781", keys["v2"]: "http://127.0.0.1:8782"}
    starts = campaign_starts(first)
    last = starts[-1] + timedelta(days=13)
    seed = on(first)[0].seed_at
    next_seed = on(starts[-1])[0].seed_at if len(starts) > 1 else None
    first_close = closes_at(first)
    stop = closes_at(starts[-1])
    store = Store("state.sqlite")
    archive = (
        Archive(report_dir.parent / "v1/prices.sqlite", snapshot=True)
        if additional
        else Archive("markets.sqlite")
    )
    if validator:
        exchange = Exchange(signer, peers, store, archive)
        args = SimpleNamespace(
            journal="journal.sqlite",
            customer_api=REGISTRY,
            netuid=NETUID,
            first_day=first,
            workers=1,
            solver_seconds=150,
            once=False,
            submit=True,
        )
        worker = TrialValidator(args, wallet, exchange)
        listener = exchange.serve("127.0.0.1", 8780 + index)
    else:
        common = (
            store,
            archive,
            NETUID,
            wallet,
            signer,
            peers,
            lambda rid: fetch_registry(REGISTRY, rid),
        )
        if additional:
            worker = Miner(
                *common,
                planner=load_planner(planner_spec(node)),
                lead_minutes=LEAD_MINUTES[node],
            )
        else:
            worker = TrialMiner(
                *common,
                role=ROLES[index - 1],
                forecast_hotkey=keys["m2"],
                trial_start=first,
            )
        pairs = DispatchPairs.configured()
        if pairs:
            worker.planner = pairs.wrap(node, expected, worker.planner)
            print(f"{node} {VERSION} from {pairs.start}", flush=True)
        listener = nullcontext()

    status = WorkerStatus(
        node,
        report_dir,
        first,
        last,
        worker.journal.path if validator else None,
        store if validator else None,
    )
    if validator:
        worker.progress = status.progress

    followup_checked = False
    retry_check = 0
    with run_lock(store.path), listener:
        collector = (
            asyncio.create_task(maintain(archive, miso_phase=30 if node == "v1" else 105))
            if validator
            else None
        )
        try:
            while datetime.now(UTC) < stop:
                try:
                    async with bt.Client(
                        TESTNET, fallback_endpoints=[TESTNET_ALIAS], archive_endpoints=[]
                    ) as client:
                        initial, graph = await verify_network(client, keys)
                        if additional and not registered(graph, expected):
                            status.write("scheduled", initial)
                            await asyncio.sleep(120)
                            continue
                        chain = Subtensor(client)
                        checked = False
                        refresh = 0
                        while datetime.now(UTC) < stop:
                            height = await client.finalized_block()
                            now = await client.timestamp(block=height)
                            if time.monotonic() >= refresh:
                                if node == "v1":
                                    await asyncio.to_thread(
                                        snapshot, archive.path, report_dir / "prices.sqlite"
                                    )
                                elif not validator and not additional:
                                    await asyncio.to_thread(
                                        snapshot,
                                        report_dir.parent / "v1/prices.sqlite",
                                        archive.path,
                                    )
                                refresh = time.monotonic() + 900
                            if now < seed:
                                status.write("scheduled", height)
                                await asyncio.sleep(min(35, max(2, (seed - now).total_seconds())))
                                continue
                            if not checked:
                                await check_seed(chain, seed, keys)
                                checked = True
                            through = last
                            if next_seed and not followup_checked:
                                if now >= next_seed and time.monotonic() >= retry_check:
                                    try:
                                        await asyncio.wait_for(
                                            check_seed(chain, next_seed, keys), 30
                                        )
                                        followup_checked = True
                                    except Exception:
                                        retry_check = time.monotonic() + 120
                                        logging.getLogger(__name__).exception(
                                            "Follow-up seed pending"
                                        )
                                if not followup_checked:
                                    through = starts[-1] - timedelta(days=1)
                            if validator:
                                if next_seed and now >= first_close:
                                    worker.args.first_day = starts[-1]
                                result = await worker.once(chain, last_day=through)
                                height = result["height"]
                            else:
                                result = await worker.once(chain, first_day=first, last_day=through)
                            status.write(
                                "running",
                                height,
                                groups=result.get("groups") if validator else None,
                            )
                            print(json.dumps(result, sort_keys=True), flush=True)
                            await asyncio.sleep(15)
                except Exception:
                    status.write("retrying")
                    logging.getLogger(__name__).exception("Trial cycle failed")
                    await asyncio.sleep(20)
            status.write("finished")
        finally:
            if collector:
                collector.cancel()
                await asyncio.gather(collector, return_exceptions=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("node", choices=(*NODES, *EXTRA_ROLES))
    parser.add_argument("--extra-keys", type=Path)
    parser.add_argument("--first-day", type=as_day, required=True)
    parser.add_argument("--keys", type=Path, required=True)
    parser.add_argument("--reports", type=Path, required=True)
    args = parser.parse_args()
    keys = json.loads(args.keys.read_text())
    extras = extra_participants(keys, args.extra_keys)
    asyncio.run(launch(args.node, args.first_day, keys, args.reports, extras))

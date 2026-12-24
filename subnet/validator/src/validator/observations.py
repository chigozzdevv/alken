"""Independent operator collection and jointly signed snapshots."""

import asyncio
import json
import logging
import time
from datetime import UTC, datetime, timedelta

from alken.chain.evidence import digest, encode
from alken.chain.settlement import select_snapshot, snapshot_header
from alken.chain.signing import public_key, quorum, sign
from alken.markets import miso
from alken.markets.collect import collect
from alken.markets.history import editions
from alken.rounds import ACTIVE_LOCATIONS, intervals, on

log = logging.getLogger(__name__)


def refresh(archive, now, *, history=True):
    attempted = set()
    for offset in range(-2, 2):
        day = now.date() + timedelta(days=offset)
        for r in on(day):
            for market in r.markets:
                ticks = intervals(day, market, r.mechanism)
                close = ticks[-1] + (ticks[1] - ticks[0])
                start = r.commit_at if r.mechanism == "day-ahead" else close
                if now < start:
                    attempted.add((market, r.mechanism, day))
                    continue
                if now < r.checkpoint("storage"):
                    attempted.add((market, r.mechanism, day))
                    try:
                        archive.fetch(market, r.mechanism, day, location=ACTIVE_LOCATIONS[market])
                    except (ValueError, OSError, ArithmeticError, KeyError) as error:
                        log.warning("%s prices pending for %s: %s", market, r.id, error)
        california = intervals(day, "caiso", "day-ahead")
        if now < on(day)[1].checkpoint("producer"):
            attempted.add(("caiso", "generation", day))
        if california[-1] + timedelta(hours=1) <= now < on(day)[1].checkpoint("producer"):
            try:
                archive.fetch_generation(day)
            except (ValueError, OSError, ArithmeticError, KeyError) as error:
                log.warning("CAISO generation pending for %s: %s", day, error)
    if history:
        yesterday = now.date() - timedelta(days=1)
        for result in collect(archive, yesterday, 1, exclude=attempted):
            if result["status"] == "unavailable":
                log.warning("Report pending %s", result["series"])


async def collect_days(archive):
    next_history = 0
    while True:
        history = time.monotonic() >= next_history
        try:
            await asyncio.to_thread(refresh, archive, datetime.now(UTC), history=history)
            if history:
                next_history = time.monotonic() + 3600
        except Exception:
            log.exception("Market collection failed")
        await asyncio.sleep(900)


async def recover_miso(archive):
    delay = 300
    while True:
        try:
            remaining = await asyncio.to_thread(miso.backfill, archive, datetime.now(UTC))
            if remaining:
                log.warning("MISO rolling report still missing %d completed intervals", remaining)
            delay = min(1800, delay * 2) if remaining else 300
        except Exception:
            log.exception("MISO gap recovery unavailable")
            delay = 300
        await asyncio.sleep(delay)


async def collect_miso(archive, phase=None):
    while True:
        if phase is not None:
            await asyncio.sleep((phase - time.time()) % 150)
        try:
            await asyncio.to_thread(miso.capture, archive, datetime.now(UTC))
        except Exception:
            log.exception("MISO interval capture unavailable")
        if phase is None:
            await asyncio.sleep(90)


async def maintain(archive, *, miso_phase=None):
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(collect_days(archive))
        tasks.create_task(collect_miso(archive, miso_phase))
        tasks.create_task(recover_miso(archive))


def sources(archive, rounds, now):
    for r in rounds:
        for market in r.markets:
            location = ACTIVE_LOCATIONS[market]
            prefix = f"{market}/{r.mechanism}"
            prices = f"{prefix}/{location}/price"
            plants = ("solar", "wind") if market == "caiso" else ()
            if now < r.commit_at:
                s = {"market": market, "day": r.day.isoformat()}
                prior = editions(archive, s, r.mechanism, location, "price", r.commit_at)
                days = {max(prior)} if prior else set()
                for kind in plants:
                    history = editions(archive, s, r.mechanism, market, kind, r.commit_at)
                    overlap = history.keys() & prior.keys()
                    needed = set(sorted(history, reverse=True)[:30])
                    if overlap:
                        days.add(max(overlap))
                        needed.add(max(overlap))
                    for day in sorted(needed):
                        yield f"{prefix}/{market}/{kind}/{day}"
                for day in sorted(days):
                    yield f"{prices}/{day}"
            else:
                if now < r.checkpoint("storage"):
                    yield f"{prices}/{r.day}"
                if now < r.checkpoint("producer"):
                    for kind in plants:
                        yield f"{prefix}/{market}/{kind}/{r.day}"


def observation(archive, name):
    report = archive.latest(name)
    if not report or not report["sources"]:
        return None
    market, mechanism, location, kind, day = name.split("/")
    return dict(
        series=name,
        source=kind,
        market=market,
        mechanism=mechanism,
        location=location,
        day=day,
        revision=report["digest"],
        digest=report["digest"],
        edition=0,
        complete=True,
        intervals=report["intervals"],
    )


async def publish(chain, ctx, events, rounds, now, exchange, wallet):
    entries = []
    for name in sources(exchange.archive, rounds, now):
        source = observation(exchange.archive, name)
        if not source or select_snapshot(ctx, events, name, now.timestamp()) == source:
            continue
        ref = source["digest"]
        rows = json.loads(exchange.archive.read(ref))
        if exchange.store.put(rows) != ref:
            raise ValueError(f"noncanonical market report for {name}")
        exchange.store.bind(["served-source", ref], True)
        header = snapshot_header(ctx, source)
        entries.append((header, sign(exchange.signer, encode(header))))
    count = 0
    for start in range(0, len(entries), 64):
        batch = entries[start : start + 64]
        signatures = await exchange.signatures(ctx, batch)
        if exchange.address != min(ctx.permits, key=public_key):
            continue
        snapshots = []
        for header, _ in batch:
            votes = signatures[digest(header)]
            if quorum(ctx.permits, encode(header), votes, ctx.signature_scheme):
                snapshots.append({"source": header[-1], "signatures": votes})
        if snapshots:
            await chain.anchor("snapshot", {"snapshots": snapshots}, wallet)
            count += len(snapshots)
    return count

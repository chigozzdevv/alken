"""Check public testnet and operator access without a wallet or a validator archive."""

import argparse
import asyncio
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

import bittensor as bt
from alken.markets import Archive, miso
from alken.rounds import ACTIVE_LOCATIONS, MARKETS, as_day, intervals, on

from deploy.testnet.runtime import NETUID, REGISTRATION
from deploy.testnet.status import TESTNET, TESTNET_ALIAS, TESTNET_GENESIS


class FailedCheck(ValueError):
    """Only locally written diagnostics may be published."""


async def network():
    async with bt.Client(TESTNET, fallback_endpoints=[TESTNET_ALIAS], archive_endpoints=[]) as c:
        if await c._substrate.block_hash(0) != TESTNET_GENESIS:
            raise FailedCheck("unexpected genesis")
        height = await c.finalized_block()
        when = await c.timestamp(block=height)
        if not -30 <= (datetime.now(UTC) - when).total_seconds() <= 300:
            raise FailedCheck("finalized head or local clock out of date")
        graph = await c.subnets.metagraph(NETUID, block=height, commitments=False)
        if not graph or graph.netuid != NETUID or graph.network_registered_at != REGISTRATION:
            raise FailedCheck("unexpected subnet registration")
        return {"netuid": NETUID, "block": height, "time": when.isoformat()}


def current():
    rows = miso.points(miso.download("Current"), ACTIVE_LOCATIONS["miso"])
    if len(rows) != 1:
        raise FailedCheck("expected one current interval")
    start = next(iter(rows))
    age = datetime.now(UTC) - (start + miso.STEP)
    if not timedelta(0) <= age <= 3 * miso.STEP:
        raise FailedCheck("stale or unfinished interval")
    return {"interval_start": start.isoformat()}


def evidence(report, market, product, day, kind="price"):
    location = ACTIVE_LOCATIONS[market] if kind == "price" else market
    expected = len(intervals(day, market, product))
    if (
        not report
        or report["series"] != f"{market}/{product}/{location}/{kind}/{day}"
        or report["intervals"] != expected
        or not report["sources"]
    ):
        raise FailedCheck("incomplete operating day or missing source")
    return {"intervals": expected, "digest": report["digest"]}


def prices(archive, day, market, product):
    report = archive.fetch(market, product, day, location=ACTIVE_LOCATIONS[market])
    return evidence(report, market, product, day)


def generation(archive, day):
    archive.fetch_generation(day)
    return {
        f"{product}/{kind}": evidence(
            archive.latest(f"caiso/{product}/caiso/{kind}/{day}"), "caiso", product, day, kind
        )
        for product in ("day-ahead", "real-time")
        for kind in ("solar", "wind")
    }


def check(task):
    try:
        return task()
    except FailedCheck as exc:
        return {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - provider messages may include credentials
        return {"error": type(exc).__name__}


def inspect(day):
    with TemporaryDirectory(prefix="alken-preflight-") as tmp:
        archive = Archive(Path(tmp) / "markets.sqlite")
        tasks = {
            "testnet": lambda: asyncio.run(asyncio.wait_for(network(), 60)),
            "miso/current": current,
            "caiso/generation": partial(generation, archive, day),
        }
        for r in on(day):
            for market in r.markets:
                tasks[f"{market}/{r.mechanism}"] = partial(
                    prices, archive, day, market, r.mechanism
                )
        with ThreadPoolExecutor(max_workers=3) as pool:
            checks = dict(zip(tasks, pool.map(check, tasks.values()), strict=True))
    return {
        "day": str(day),
        "passed": all("error" not in v for v in checks.values()),
        "checks": checks,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", required=True, type=as_day, help="completed operating day")
    day = parser.parse_args(argv).day
    now = datetime.now(UTC)
    if any(day >= now.astimezone(ZoneInfo(MARKETS[m].timezone)).date() for m in ACTIVE_LOCATIONS):
        parser.error("choose a day that has ended in every active market")
    key = os.environ.pop("MISO_API_PRICING_SUBSCRIPTION_KEY", None)
    try:
        report = inspect(day)
    finally:
        if key is not None:
            os.environ["MISO_API_PRICING_SUBSCRIPTION_KEY"] = key
    print(json.dumps(report, indent=2))
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main())

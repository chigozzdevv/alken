"""Read only settled public competition outcomes from one validator journal."""

import argparse
import json
import logging
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from alken.chain.evidence import digest, hash32
from alken.evaluation import Journal
from alken.rounds import as_day

from deploy.testnet.insights import public_orders
from deploy.testnet.runtime import NETUID, publish
from deploy.testnet.status import TESTNET_GENESIS
from deploy.testnet.trial import campaign, campaign_starts, closes_at, journal


def export_final(journal_path, directory, first_day, now):
    rounds = campaign(first_day)
    snapshot = directory / "final.sqlite"
    if now < closes_at(first_day) or snapshot.exists():
        return
    for r in rounds:
        name = Path("registries") / (r.id + ".json")
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
        target.parent.parent.chmod(0o755)
        target.parent.chmod(0o755)
        publish(target, json.loads((journal_path.parent / name).read_text()))
    tmp = snapshot.with_suffix(".partial")
    with (
        closing(sqlite3.connect(journal_path.as_uri() + "?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(Journal(tmp).path)) as dst,
        dst,
    ):
        rows = src.execute(
            "SELECT identity, mechanism, day, certificate, outcomes FROM groups "
            "WHERE day BETWEEN ? AND ? AND identity LIKE ?",
            (str(first_day), str(rounds[-1].day), f"{TESTNET_GENESIS[2:]}/{NETUID}/%"),
        )
        dst.execute("DELETE FROM groups")
        dst.executemany("INSERT INTO groups VALUES (?,?,?,?,?)", rows)
    tmp.chmod(0o644)
    tmp.replace(snapshot)


def public_results(path, first_day):
    rows = journal(
        path, first_day, first_day + timedelta(days=13), TESTNET_GENESIS.removeprefix("0x"), NETUID
    )
    results = {}
    for identity, (certificate, outcomes) in rows.items():
        if not hash32(certificate):
            continue
        for outcome in outcomes:
            scenario = outcome["scenario"]
            profits = outcome["profits"]
            if scenario["source"] != "synthetic" or not profits:
                continue
            sid = scenario["id"]
            if sid in results or set(profits) != set(outcome["plans"]):
                raise ValueError(f"Inconsistent journal entry for {sid}")
            baseline, best = outcome["baseline"], outcome["hindsight"]
            values = [Decimal(x) for x in (baseline, best, *profits.values())]
            if not all(x.is_finite() for x in values) or max(values) > Decimal(best):
                raise ValueError(f"Invalid settled profit for {sid}")
            results[sid] = {
                "digest": digest([identity, certificate, outcome]),
                "scenario": digest(scenario),
                "certificate": certificate,
                "baseline": baseline,
                "hindsight": best,
                "profits": profits,
                "plans": outcome["plans"],
            }
    return results


def export_reports(path, output, first_day, now, *, registry=None):
    for start in campaign_starts(first_day):
        directory = output.parent if start == first_day else output.parent / str(start)
        directory.mkdir(mode=0o755, exist_ok=True)
        if start != first_day:
            directory.chmod(0o755)
        if not (directory / "final.sqlite").exists():
            publish(directory / output.name, public_results(path, start))
            if registry and registry.is_file():
                try:
                    publish(directory / "orders.json", public_orders(registry, start, now))
                except Exception:
                    logging.getLogger(__name__).exception("Public order history unavailable")
            export_final(path, directory, start, now)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first-day", type=as_day, required=True)
    parser.add_argument("--registry", type=Path)
    parser.add_argument("--journal", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    export_reports(
        args.journal.resolve(),
        args.output,
        args.first_day,
        datetime.now(UTC),
        registry=args.registry,
    )

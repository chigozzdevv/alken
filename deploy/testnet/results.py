"""Read only settled public competition outcomes from one validator journal."""

import argparse
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from alken.chain.evidence import digest, hash32
from alken.rounds import as_day

from deploy.testnet.runtime import NETUID, publish
from deploy.testnet.status import TESTNET_GENESIS
from deploy.testnet.trial import campaign, journal


def export_final(journal_path, directory, first_day, now):
    rounds = campaign(first_day)
    stop = max(r.checkpoint("producer") for r in rounds) + timedelta(days=1)
    snapshot = directory / "final.sqlite"
    if now < stop or snapshot.exists():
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
        closing(sqlite3.connect(tmp)) as dst,
    ):
        src.backup(dst, pages=128)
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first-day", type=as_day, required=True)
    parser.add_argument("--journal", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    publish(args.output, public_results(args.journal, args.first_day))
    export_final(args.journal.resolve(), args.output.parent, args.first_day, datetime.now(UTC))

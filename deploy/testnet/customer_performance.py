"""Verify a private cohort without publishing customer inputs or changing delivery."""

import argparse
import json
import os
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import sleep

from alken.simulator.model import fixed_context
from alken_api.store import digest

from deploy.testnet.verify_delivery import registry_reader, verify


def retry_read(read, *args, **kwargs):
    for delay in (0.25, 1):
        try:
            return read(*args, **kwargs)
        except (OSError, sqlite3.Error):
            sleep(delay)
    return read(*args, **kwargs)


def jobs(db, scope):
    start, end = date.fromisoformat(scope["start"]), date.fromisoformat(scope["end"])
    targets = {(r["asset"], r["mechanism"]) for r in scope["assets"]}
    if not targets or end < start:
        raise ValueError("Expected assets and an inclusive operating date range")
    with registry_reader(db) as registry:
        rows = registry.execute(
            """SELECT j.id, j.asset, j.day, j.mechanism, j.scenario FROM jobs j
               JOIN assets a ON a.id=j.asset WHERE a.owner=? AND j.visibility='private'
               AND j.day BETWEEN ? AND ? ORDER BY j.day, j.mechanism, j.asset""",
            (scope["owner"], str(start), str(end)),
        ).fetchall()
    for job, asset, day, mechanism, raw in rows:
        if (asset, mechanism) in targets:
            s = json.loads(raw)
            yield (
                job,
                dict(day=day, mechanism=mechanism, market=s["market"], template=s["template"]),
            )


def retain_cutoff(row, prior, now):
    if row["status"] == "mismatch":
        return
    replay = row.get("cutoff_replay")
    if replay == "verified":
        row["verified_at"] = now.isoformat()
    elif replay == "expired" and prior:
        cutoff = datetime.fromisoformat(row["cutoff"])
        checked = datetime.fromisoformat(prior["verified_at"])
        if (
            prior["decision_digest"] == row["decision_digest"]
            and 0 <= (checked - cutoff).total_seconds() < 86400
        ):
            row.update(cutoff_replay="recorded", verified_at=prior["verified_at"])


def preserve(db, scope, row):
    if row.get("cutoff_replay") not in ("verified", "recorded") or row["status"] == "mismatch":
        return
    checked = datetime.fromisoformat(row["verified_at"])
    cutoff = datetime.fromisoformat(row["cutoff"])
    if not 0 <= (checked - cutoff).total_seconds() < 86400:
        return
    with db:
        db.execute(
            "INSERT OR IGNORE INTO verified VALUES (?,?,?)",
            (scope, row["decision_digest"], checked.isoformat()),
        )


@fixed_context
def summarize(rows):
    totals = defaultdict(Counter)
    for row in rows:
        if row["status"] != "settled" or not row.get("replay_verified"):
            continue
        result = row.get("modeled")
        if not result or result["change"] is None or result["baseline_status"] != "ready":
            continue
        mode = row["selection"]
        if mode == "automatic" and row.get("cutoff_replay") not in ("verified", "recorded"):
            continue
        if row["source"] != "miner":
            continue
        bucket = totals[mode, result["currency"]]
        delta = Decimal(result["change"])
        bucket["change"] += delta
        bucket["wins" if delta > 0 else "losses" if delta < 0 else "ties"] += 1
        bucket["same_plan"] += int(result["same_plan"])
        bucket["multiple_candidates"] += int(row.get("candidate_count", 0) > 1)
    return [
        dict(
            selection=mode,
            currency=currency,
            change=str(values["change"]),
            **{
                k: values[k] for k in ("wins", "ties", "losses", "same_plan", "multiple_candidates")
            },
        )
        for (mode, currency), values in sorted(totals.items())
    ]


def report(db, archive, scope, now, previous=None, *, ledger=None):
    cohort = digest(scope)
    recorded = {
        item["decision_digest"]: item
        for item in (previous or {}).get("jobs", [])
        if item.get("verified_at") and item.get("cutoff_replay") in ("verified", "recorded")
    }
    if ledger is not None:
        ledger.execute(
            """CREATE TABLE IF NOT EXISTS verified(
                cohort TEXT, decision TEXT, checked TEXT, PRIMARY KEY(cohort,decision))"""
        )
        for row in recorded.values():
            preserve(ledger, cohort, row)
        for decision, checked in ledger.execute(
            "SELECT decision, checked FROM verified WHERE cohort=?", (cohort,)
        ):
            recorded[decision] = dict(decision_digest=decision, verified_at=checked)
    results = []
    failed = None
    for job, info in retry_read(lambda: list(jobs(db, scope))):
        try:
            item = retry_read(
                verify,
                db,
                job,
                archive,
                economics=True,
                observed_at=now.timestamp(),
                raise_read_errors=True,
            )
        except (OSError, sqlite3.Error) as exc:
            failed = exc
            continue
        row = {**info, **item}
        retain_cutoff(row, recorded.get(row.get("decision_digest")), now)
        if ledger is not None:
            preserve(ledger, cohort, row)
        results.append(row)
    if failed is not None:
        raise failed
    return {
        "as_of": now.isoformat(),
        "scope_digest": cohort,
        "statuses": dict(Counter(r["status"] for r in results)),
        "baseline_deliveries": sum(r.get("source") == "baseline" for r in results),
        "modeled_miner_results": summarize(results),
        "jobs": results,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--scope", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    path = args.output
    try:
        sources = (args.db, args.archive, args.scope)
        if path.resolve() in retry_read(lambda: {p.resolve(strict=True) for p in sources}):
            parser.error("Use a separate private output file")
        scope = json.loads(args.scope.read_text())
        previous = json.loads(path.read_text()) if path.exists() else None
        if previous and previous.get("scope_digest") != digest(scope):
            parser.error("Output belongs to a different cohort")
        ledger = path.with_name(path.name + ".cutoffs.sqlite")
        if ledger.is_symlink() or ledger.resolve() in {p.resolve() for p in (*sources, path)}:
            parser.error("Use a separate private cutoff ledger")
        os.close(os.open(ledger, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600))
        with closing(sqlite3.connect(ledger)) as db:
            result = report(args.db, args.archive, scope, datetime.now(UTC), previous, ledger=db)
    except (OSError, sqlite3.Error):
        print("Audit input unavailable. Output unchanged.")
        return 2
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        json.dump(result, tmp, indent=2)
    os.replace(tmp.name, path)
    print(json.dumps(result["statuses"]))
    return int("mismatch" in result["statuses"])


if __name__ == "__main__":
    raise SystemExit(main())

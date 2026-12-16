"""Prepare customer fallback schedules from the market archive available before commit."""

import json
import logging
from datetime import UTC, datetime

from alken.markets.history import historical_inputs

from .service import APIError


def prepare_pending(service, archive):
    now = service.now()
    with service.store.connection() as db:
        rows = db.execute(
            """SELECT * FROM jobs WHERE close_at>? AND delivery IS NULL""", (now,)
        ).fetchall()
    for row in rows:
        try:
            cutoff = datetime.fromtimestamp(min(row["commit_at"], now), UTC)
            kwargs = historical_inputs(
                archive, json.loads(row["scenario"]), row["mechanism"], cutoff
            )
            if kwargs and kwargs["reference"] != row["baseline_ref"]:
                service.prepare_baseline(row["asset"], row["day"], row["mechanism"], **kwargs)
        except (APIError, ValueError, KeyError, ArithmeticError, RuntimeError) as exc:
            logging.getLogger(__name__).warning(
                "baseline preparation pending for job %s: %s", row["id"], exc
            )


def retry_comparisons(service, archive):
    return settle_pending(service, archive, comparisons=True)


def settle_pending(service, archive, *, comparisons=False):
    from .markets import resolve, snapshot
    from .store import digest

    now = service.now()
    with service.store.connection() as db:
        rows = db.execute(
            """SELECT id,asset,day,mechanism,scenario,result FROM jobs
               WHERE visibility='private' AND checkpoint<=?
               AND json_extract(delivery,'$.status')='delivered'
               AND ((?=0 AND result IS NULL) OR (?=1 AND json_type(result,'$.source_manifest')='object'
                    AND (json_extract(result,'$.comparison_status.hindsight')='pending'
                      OR json_extract(result,'$.comparison_status.baseline')='pending')))
               ORDER BY result IS NOT NULL,checkpoint,id""",
            (now, comparisons, comparisons),
        ).fetchall()
    pending = []
    for row in rows:
        try:
            scenario = json.loads(row["scenario"])
            if row["result"]:
                manifest = json.loads(row["result"])["source_manifest"]
            else:
                manifest = snapshot(
                    archive, scenario, row["mechanism"], datetime.fromtimestamp(now, UTC)
                )
            prices, generation = resolve(archive, scenario, manifest)
            result = service.settle_plan(
                row["asset"],
                row["day"],
                row["mechanism"],
                prices,
                generation=generation,
                reference="archive_" + digest(manifest),
                source_manifest=manifest,
                defer_comparisons=not row["result"],
                solver_seconds=150,
            )
            if "pending" in result.get("comparison_status", {}).values():
                pending.append(row["id"])
        except Exception as exc:
            pending.append(row["id"])
            logging.getLogger(__name__).warning(
                "Private settlement pending for %s (%s)", row["id"], type(exc).__name__
            )
    return {"checked": len(rows), "pending": len(pending)}

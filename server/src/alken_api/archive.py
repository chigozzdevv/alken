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

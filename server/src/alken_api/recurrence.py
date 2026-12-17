"""Create dated private jobs from explicitly reusable expected operating inputs."""

import json
import logging
from datetime import UTC, datetime, timedelta

from alken.rounds import as_day, for_market

from .errors import APIError
from .store import encode
from .validation import PLANNER_SETTINGS, fields, operating_job


def _validate(spec, mechanism, body, now):
    fields(body, {"inputs", "start"}, {"end", "weekdays"})
    start = as_day(body["start"])
    end = as_day(body["end"]) if "end" in body else None
    days = body.get("weekdays", list(range(1, 8)))
    if (
        not isinstance(days, list)
        or not days
        or any(type(x) is not int or not 1 <= x <= 7 for x in days)
        or len(days) != len(set(days))
    ):
        raise ValueError("choose unique ISO weekdays from 1 through 7")
    if end and (
        end < start or for_market(end, spec["market"], mechanism).commit_at.timestamp() <= now
    ):
        raise ValueError("invalid or expired recurrence")
    inputs = body["inputs"]
    if not isinstance(inputs, dict) or inputs.get("state_basis") != "expected":
        raise ValueError("recurring jobs require expected starting inputs")
    if inputs.get("visibility", "private") != "private" or set(inputs) - {
        "visibility",
        "state_basis",
        "start_energy_mwh",
        "start_load_mw",
        *PLANNER_SETTINGS,
    }:
        raise ValueError("publication and dated contracts cannot recur")
    operating_job(spec, str(start), mechanism, inputs, "rule")
    return {**body, "weekdays": sorted(days)}


def _materialize(service, db, owner, asset, mechanism, rule):
    spec = json.loads(service._asset(db, owner, asset)["spec"])
    now = service.now()
    today = datetime.fromtimestamp(now, UTC).date()
    for offset in range(1, 4):
        day = today + timedelta(days=offset)
        if (
            day.isoweekday() not in rule["weekdays"]
            or str(day) < rule["start"]
            or str(day) > rule.get("end", "9999-12-31")
        ):
            continue
        if for_market(day, spec["market"], mechanism).commit_at.timestamp() <= now:
            continue
        if db.execute(
            "SELECT 1 FROM jobs WHERE asset=? AND day=? AND mechanism=?",
            (asset, str(day), mechanism),
        ).fetchone():
            continue
        added = service.write_inputs(db, owner, asset, str(day), mechanism, rule["inputs"])
        db.execute("INSERT INTO recurring_jobs VALUES(?)", (added["job"],))


def configure(service, owner, asset, mechanism, body):
    with service.store.connection(write=True) as db:
        row = service._asset(db, owner, asset)
        if row["stopped"] is not None:
            raise APIError(409, "asset stopped")
        now = service.now()
        if mechanism not in ("day-ahead", "real-time"):
            raise ValueError("unknown mechanism")
        if body is not None:
            rule = _validate(json.loads(row["spec"]), mechanism, body, now)
            old = db.execute(
                "SELECT rule FROM recurrences WHERE asset=? AND mechanism=?", (asset, mechanism)
            ).fetchone()
            if old and old[0] == encode(rule):
                return rule
        db.execute(
            """DELETE FROM jobs WHERE asset=? AND mechanism=? AND commit_at>?
                 AND visibility='private' AND id IN (SELECT job FROM recurring_jobs)""",
            (asset, mechanism, now),
        )
        if body is None:
            db.execute("DELETE FROM recurrences WHERE asset=? AND mechanism=?", (asset, mechanism))
            return {"enabled": False}
        db.execute(
            "INSERT OR REPLACE INTO recurrences VALUES(?,?,?)", (asset, mechanism, encode(rule))
        )
        _materialize(service, db, owner, asset, mechanism, rule)
        return rule


def rules(service, owner):
    with service.store.connection() as db:
        return [
            {"asset": asset, "mechanism": mech, **json.loads(rule)}
            for asset, mech, rule in db.execute(
                """SELECT asset,mechanism,rule FROM recurrences
                JOIN assets ON assets.id=asset WHERE owner=? ORDER BY asset,mechanism""",
                (owner,),
            )
        ]


def schedule_pending(service):
    with service.store.connection() as db:
        keys = db.execute("SELECT asset,mechanism FROM recurrences").fetchall()
    for asset, mechanism in keys:
        try:
            with service.store.connection(write=True) as db:
                row = db.execute(
                    """SELECT owner,rule FROM recurrences JOIN assets ON assets.id=asset
                    WHERE asset=? AND mechanism=? AND stopped IS NULL""",
                    (asset, mechanism),
                ).fetchone()
                if row:
                    _materialize(
                        service, db, row["owner"], asset, mechanism, json.loads(row["rule"])
                    )
        except (APIError, ValueError, ArithmeticError) as exc:
            logging.getLogger(__name__).warning(
                "Recurring request pending for %s (%s)", asset, type(exc).__name__
            )

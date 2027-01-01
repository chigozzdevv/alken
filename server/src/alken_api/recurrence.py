"""Create dated private jobs from explicitly reusable expected operating inputs."""

import json
import logging
from datetime import UTC, datetime, timedelta

from alken.rounds import as_day, for_market

from .errors import APIError
from .store import digest, encode
from .validation import PLANNER_SETTINGS, fields, operating_job


def _matching_dates(rule, market, mechanism, now):
    first = max(as_day(rule["start"]), datetime.fromtimestamp(now, UTC).date() + timedelta(days=1))
    end = as_day(rule["end"]) if rule.get("end") else None
    if for_market(first, market, mechanism).commit_at.timestamp() <= now:
        first += timedelta(days=1)
    for offset in range(21):
        day = first + timedelta(days=offset)
        if end and day > end:
            break
        if day.isoweekday() in rule["weekdays"]:
            yield day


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
        "target_energy_mwh",
        *PLANNER_SETTINGS,
    }:
        raise ValueError("publication and dated contracts cannot recur")
    rule = {**body, "weekdays": sorted(days)}
    first = next(_matching_dates(rule, spec["market"], mechanism, now), None)
    if not first:
        raise ValueError("Choose a date range with a matching day before its deadline.")
    operating_job(spec, str(first), mechanism, inputs, "rule")
    return rule


def _materialize(service, db, owner, asset, mechanism, rule):
    if rule.get("paused"):
        return
    spec = json.loads(service._asset(db, owner, asset)["spec"])
    now = service.now()
    horizon = datetime.fromtimestamp(now, UTC).date() + timedelta(days=3)
    for day in _matching_dates(rule, spec["market"], mechanism, now):
        if day > horizon:
            break
        if db.execute(
            "SELECT 1 FROM jobs WHERE asset=? AND day=? AND mechanism=?",
            (asset, str(day), mechanism),
        ).fetchone():
            continue
        added = service.write_inputs(db, owner, asset, str(day), mechanism, rule["inputs"])
        db.execute("INSERT INTO recurring_jobs VALUES(?)", (added["job"],))


def configure(service, owner, asset, mechanism, body, *, expected_revision=None):
    with service.store.connection(write=True) as db:
        row = service._asset(db, owner, asset)
        if row["stopped"] is not None:
            raise APIError(409, "asset stopped")
        now = service.now()
        if mechanism not in ("day-ahead", "real-time"):
            raise ValueError("unknown mechanism")
        previous = db.execute(
            "SELECT rule FROM recurrences WHERE asset=? AND mechanism=?", (asset, mechanism)
        ).fetchone()
        old = json.loads(previous[0]) if previous else None
        revision = digest(old) if old else None
        if body is None and expected_revision is not None and revision != expected_revision:
            raise APIError(409, "This recurring schedule changed. Review the latest rule first.")
        if body is not None:
            data = body.copy()
            expected = data.pop("expected_revision", None)
            if "asset_revision" in data and data.pop("asset_revision") != service._asset_revision(
                row
            ):
                raise APIError(409, "Equipment changed. Reload the asset before scheduling.")
            spec = json.loads(row["spec"])
            if set(data) == {"paused"}:
                if not old or type(data["paused"]) is not bool:
                    raise ValueError("Choose an existing schedule to pause or resume.")
                rule = {**old, "paused": True}
                if not data["paused"]:
                    rule.pop("paused")
                    rule = _validate(spec, mechanism, rule, now)
            else:
                rule = _validate(spec, mechanism, data, now)
            if old == rule:
                return rule
            if expected != revision:
                raise APIError(
                    409, "This recurring schedule changed. Review the latest rule first."
                )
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


def rules(service, owner, *, include_inputs=False):
    now = service.now()
    result = []
    with service.store.connection() as db:
        for asset, mech, raw, spec in db.execute(
            """SELECT asset,mechanism,rule,spec FROM recurrences
            JOIN assets ON assets.id=asset WHERE owner=? ORDER BY asset,mechanism""",
            (owner,),
        ):
            equipment = json.loads(spec)
            rule = json.loads(raw)
            dates = list(_matching_dates(rule, equipment["market"], mech, now))
            manual = set()
            if dates:
                manual = {
                    day
                    for (day,) in db.execute(
                        """SELECT day FROM jobs WHERE asset=? AND mechanism=? AND day BETWEEN ? AND ?
                           AND id NOT IN (SELECT job FROM recurring_jobs)""",
                        (asset, mech, str(dates[0]), str(dates[-1])),
                    )
                }
            item = {
                "asset": asset,
                "asset_name": equipment.get("name") or "Unnamed asset",
                "mechanism": mech,
                "revision": digest(rule),
                "next_days": []
                if rule.get("paused")
                else [str(d) for d in dates if str(d) not in manual][:3],
                "overrides": [str(d) for d in dates if str(d) in manual],
                "expired": not dates,
                **rule,
            }
            if not include_inputs:
                item.pop("inputs")
            result.append(item)
    return result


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

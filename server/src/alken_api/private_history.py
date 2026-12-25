"""Private delivery evidence scoped to a customer's organization and planning product."""

from collections import defaultdict
from math import inf

from alken.scoring.performance import rated_mw
from alken.simulator.model import ZERO, D, fixed_context

DAY = 86400
WINDOW = 30 * DAY
SUSPENSION = 7 * DAY
SETTLEMENT_GRACE = 2 * DAY


def reserve(db, owner, group, job, planner):
    db.execute(
        """INSERT INTO private_performance
           (job,owner,mechanism,market,template,hotkey,day,committed,expires)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (
            job["id"],
            owner,
            *group,
            planner,
            job["day"],
            job["commit_at"],
            job["checkpoint"] + SETTLEMENT_GRACE,
        ),
    )


@fixed_context
def _summary(rows, at, freeze):
    known = []
    unresolved = 0
    for row in rows:
        when = row["observed"]
        if when is not None and (when < at if freeze else when <= at):
            known.append(row)
        elif row["expires"] > at:
            unresolved += 1
    pauses = [row["suspended_until"] for row in known if row["suspended_until"]]
    until = max((end for end in pauses if end > at), default=None)
    restart = max((end for end in pauses if end <= at), default=-inf)
    changes = defaultdict(list)
    missed = 0
    adverse = set()
    net = worst = ZERO
    for row in known:
        if row["observed"] < at - WINDOW:
            continue
        if row["kind"] == "compared":
            worst = max(worst, -D(row["per_mw"]))
        if row["committed"] < restart:
            continue
        day = row["day"]
        if row["kind"] == "missed":
            missed += 1
            adverse.add(day)
        elif row["kind"] == "compared":
            delta = D(row["change"])
            net += delta
            changes[day].append(D(row["per_mw"]))
            if delta < 0:
                adverse.add(day)
    recent = sorted(changes.keys() | adverse)[-3:]
    bad_days = len(adverse.intersection(recent))
    total = sum((sum(v, ZERO) / len(v) for v in changes.values()), ZERO)
    limit = 1
    if total > 0 and not bad_days:
        if len(changes) >= 7:
            limit = 10
        elif len(changes) >= 3:
            limit = 3
    return {
        "compared_days": len(changes),
        "missed": missed,
        "net": net,
        "sum_daily_per_mw": total,
        "worst_loss_per_mw": worst,
        "adverse_days_last_three": bad_days,
        "suspended_until": until,
        "outstanding": unresolved,
        "limit": 0 if until else limit,
    }


def histories(db, owner, group, at, *, freeze=False, before_job=None):
    records = defaultdict(list)
    exclude = set()
    if before_job is not None:
        # Assignments sharing a cutoff reserve capacity in jobs.rowid order.
        exclude = {
            r[0]
            for r in db.execute(
                """SELECT id FROM jobs WHERE commit_at=?
                   AND rowid >= (SELECT rowid FROM jobs WHERE id=?)""",
                (at, before_job),
            )
        }
    for row in db.execute(
        """SELECT * FROM private_performance
           WHERE owner=? AND mechanism=? AND market=? AND template=? AND committed<=?
           AND (expires>? OR observed>=? OR suspended_until>=?) ORDER BY day,job""",
        (owner, *group, at, at, at - WINDOW, at - WINDOW),
    ):
        if row["job"] not in exclude:
            records[row["hotkey"]].append(row)
    return {key: _summary(rows, at, freeze) for key, rows in records.items()}


@fixed_context
def record(db, job_id, at, kind, *, scenario=None, result=None):
    adverse = kind == "missed"
    change = per_mw = None
    if kind == "compared":
        delta = D(result["result"]["profit"]) - D(result["baseline"]["profit"])
        adverse = delta < 0
        change, per_mw = str(delta), str(delta / rated_mw(scenario))
    row = db.execute(
        """UPDATE private_performance SET observed=?,kind=?,change=?,per_mw=?
           WHERE job=? AND observed IS NULL RETURNING *""",
        (at, kind, change, per_mw, job_id),
    ).fetchone()
    if row is None or not adverse:
        return
    group = row["mechanism"], row["market"], row["template"]
    current = histories(db, row["owner"], group, at)[row["hotkey"]]
    if current["adverse_days_last_three"] >= 2 and current["suspended_until"] is None:
        db.execute(
            "UPDATE private_performance SET suspended_until=? WHERE job=?",
            (at + SUSPENSION, job_id),
        )

"""Evaluate planner evidence at discovery time or a job's original commit cutoff."""

import json
from decimal import Decimal

from alken.chain.signing import public_key
from alken.rounds import for_market
from alken.scoring.performance import RANKING_RULE, pair_score, rounded_score
from alken.simulator.model import fixed_context

from .private_history import histories
from .validation import num, risk_options

POLICY = "alken/selection/2"
RESERVES = {"conservative": 2, "balanced": 1, "aggressive": 0}
CHECK_TTL = 3600
OUTCOME_TTL = 48 * 3600


@fixed_context
def _value(row, group, at, preference, limit, history):
    if row.get("rule") != RANKING_RULE or row.get("eligible") is not True:
        return None
    m = row["metrics"]
    due, valid, days = m["due"], m["valid"], m["valid_days"]
    opportunities = m["opportunities"]
    if not all(type(x) is int for x in (due, valid, days, opportunities)):
        return None
    if not (
        7 <= days <= 14
        and days <= valid <= due
        and opportunities <= due
        and 100 * valid >= 95 * due
    ):
        return None
    gap, missed = num(m["gap"]), num(m["missed_opportunity"], low=0)
    net = num(m["net"])
    score = num(row["score"], high=1)
    expected = pair_score(opportunities, gap, num(m["scale"], low=0), net, missed)
    if not (score > 0 and expected is not None and rounded_score(expected) == score):
        return None
    mechanism, market, template = group
    checkpoint = for_market(m["last_day"], market, mechanism).checkpoint(template)
    if not 0 <= at - checkpoint.timestamp() < OUTCOME_TTL:
        return None
    if not (net > num(m["net_without_best_day"]) > 0):
        return None
    total = num(m["sum_daily_per_mw"])
    if not total > num(m["without_best_day_per_mw"]) > 0:
        return None
    worst = num(m["worst_loss_per_mw"], low=0)
    if history:
        if history["outstanding"] >= history["limit"]:
            return None
        total += history["sum_daily_per_mw"]
        days += history["compared_days"]
        worst = max(worst, history["worst_loss_per_mw"])
    if limit is not None and worst > limit:
        return None
    adjusted = (total - RESERVES[preference] * worst) / days
    return adjusted if adjusted > 0 else None


def candidates(db, group, at, inputs, *, private, freeze, owner=None, before_job=None):
    preference, limit = risk_options(inputs)
    decision = {"policy": POLICY, "risk_preference": preference, "max_loss_per_mw": limit}
    # A restart must ignore evidence and availability first published at or after commit.
    op = "<" if freeze else "<="
    latest = db.execute(
        f"""SELECT at,reference,scores FROM rankings
           WHERE mechanism=? AND market=? AND template=? AND at{op}?
           ORDER BY at DESC LIMIT 1""",
        (*group, at),
    ).fetchone()
    if not latest:
        return [], decision
    checked = db.execute(
        f"""SELECT max(at) FROM ranking_checks
           WHERE mechanism=? AND market=? AND template=? AND reference=? AND at>=? AND at{op}?""",
        (*group, latest["reference"], latest["at"], at),
    ).fetchone()[0]
    decision.update(reference=latest["reference"], checked_at=checked)
    if checked is None or at - checked > CHECK_TTL:
        return [], decision
    active = set()
    records = {}
    if private:
        if owner is not None:
            records = histories(db, owner, group, at, freeze=freeze, before_job=before_job)
        active = {
            p[0]
            for p in db.execute(
                f"""SELECT p.hotkey FROM planners p
                WHERE p.at=(SELECT max(at) FROM planners WHERE hotkey=p.hotkey AND at{op}?)
                AND available=1 AND expires>?""",
                (at, at),
            )
        }
    result = []
    for row in json.loads(latest["scores"]):
        if private and row["hotkey"] not in active:
            continue
        try:
            value = _value(row, group, at, preference, limit, records.get(row["hotkey"]))
        except (KeyError, ValueError, TypeError, ArithmeticError):
            continue
        if value is not None:
            entry = {**row, "adjusted_per_mw": str(value)}
            if row["hotkey"] in records:
                entry["private_history"] = records[row["hotkey"]]
            result.append(entry)
    result.sort(
        key=lambda r: (Decimal(r["adjusted_per_mw"]).copy_negate(), public_key(r["hotkey"]))
    )
    return result, decision

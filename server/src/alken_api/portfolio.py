"""Organization-scoped portfolio, schedule history and pilot capacity."""

import json
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import parse_qs

from alken.rounds import as_day, intervals

from .errors import APIError


def _query(raw, allowed):
    args = parse_qs(raw, strict_parsing=True, keep_blank_values=True, max_num_fields=10)
    if set(args) - allowed or any(len(v) != 1 or not v[0] for v in args.values()):
        raise ValueError("unsupported query parameters")
    return {k: v[0] for k, v in args.items()}


def _page(args):
    limit, offset = int(args.get("limit", 50)), int(args.get("offset", 0))
    if not 1 <= limit <= 100 or not 0 <= offset <= 10**9:
        raise ValueError("limit must be 1–100 and offset must be nonnegative")
    return limit, offset


def assets(service, owner, query):
    args = _query(query, {"limit", "offset", "status"})
    status = args.get("status")
    if status not in (None, "active", "stopped"):
        raise ValueError("invalid asset status")
    with service.store.connection() as db:
        rows = db.execute(
            """SELECT * FROM assets WHERE owner=? AND (? IS NULL OR (stopped IS NULL)=?)
            ORDER BY rowid DESC LIMIT ? OFFSET ?""",
            (owner, status, status == "active", *_page(args)),
        )
        return [
            {
                "id": r["id"],
                "revision": service._asset_revision(r),
                "status": "active" if r["stopped"] is None else "stopped",
                **json.loads(r["spec"]),
            }
            for r in rows
        ]


def _time(value):
    return datetime.fromtimestamp(value, UTC)


def _job(row):
    delivery = json.loads(row["delivery"] or "{}")
    result = json.loads(row["result"] or "{}")
    scenario = json.loads(row["scenario"])
    times = intervals(row["day"], scenario["market"], row["mechanism"])
    inputs = json.loads(row["inputs"])
    requested = row["visibility"] == "private" and inputs.get("authorized_planners") == []
    return {
        "job": row["id"],
        "asset_name": json.loads(row["asset_spec"]).get("name") or "Unnamed asset",
        "end": times[-1] + timedelta(minutes=scenario["interval_minutes"]),
        "baseline_requested": requested,
        "energy_cost": _cost(result.get("result")),
        "baseline_cost": _cost(result.get("baseline")),
        "settlement_basis": (result.get("result") or {}).get("settlement_basis"),
        "asset": row["asset"],
        "day": row["day"],
        "start": times[0],
        "mechanism": row["mechanism"],
        "market": scenario["market"],
        "template": scenario["template"],
        "currency": scenario["currency"],
        "visibility": row["visibility"],
        "input_revision": row["revision"],
        "cutoff": _time(row["seed_at"] if row["visibility"] == "public" else row["commit_at"]),
        "delivery_at": _time(row["close_at"]),
        "checkpoint": _time(row["checkpoint"]),
        "delivery": delivery.get("status", "pending"),
        "plan_id": delivery.get("plan_id"),
        "source": delivery.get("source"),
        "reason": delivery.get("reason")
        or result.get("reason")
        or (None if requested else delivery.get("fallback_reason")),
        "settlement": result.get(
            "status", "unavailable" if delivery.get("status") == "unavailable" else "pending"
        ),
        "comparisons": result.get("comparison_status"),
        "profit": result.get("result", {}).get("profit"),
        "baseline_profit": (result.get("baseline") or {}).get("profit"),
        "hindsight_profit": (result.get("hindsight") or {}).get("profit"),
        "simulated": result.get("simulated"),
    }


def _cost(outcome):
    amount = (outcome or {}).get("energy_cashflow")
    return -Decimal(str(amount)) if amount is not None else None


def viewer_plan(data):
    fields = {
        "status",
        "plan_id",
        "source",
        "reason",
        "interval_minutes",
        "policy",
        "net_mw",
        "load_mw",
        "battery_mw",
        "output_share",
        "comparison_status",
    }
    safe = {k: v for k, v in data.items() if k in fields}
    outcome = {
        "actions",
        "profit",
        "energy_cashflow",
        "consumption_value",
        "production_credit",
        "terminal",
        "wear",
        "shortfall_cost",
        "settlement_basis",
        "imbalance_cashflow",
    }
    for key in ("result", "baseline", "hindsight"):
        if key in data:
            safe[key] = {k: v for k, v in data[key].items() if k in outcome} if data[key] else None
    return safe


_MATCH = """ FROM jobs j JOIN assets a ON j.asset=a.id
    WHERE a.owner=? AND (? IS NULL OR j.asset=?) AND (? IS NULL OR j.mechanism=?)
    AND j.day BETWEEN ? AND ?"""


def _filters(owner, args, asset=None):
    if asset and "asset" in args:
        raise ValueError("asset already specified")
    asset = asset or args.get("asset")
    start, end = args.get("from", "0001-01-01"), args.get("to", "9999-12-31")
    product = args.get("mechanism")
    if as_day(start) > as_day(end):
        raise ValueError("Choose an end date on or after the start date.")
    if product not in (None, "day-ahead", "real-time"):
        raise ValueError("Unknown market product.")
    return owner, asset, asset, product, product, start, end


def next_schedule(service, owner):
    service.advance()
    with service.store.connection() as db:
        row = db.execute(
            """SELECT j.*, a.spec AS asset_spec FROM jobs j JOIN assets a ON a.id=j.asset
               WHERE a.owner=? AND coalesce(json_extract(j.delivery,'$.status'),'pending')!='unavailable'
                 AND unixepoch(json_extract(j.scenario,'$.start'))
                + 60*json_extract(j.scenario,'$.interval_minutes')*json_extract(j.scenario,'$.intervals')>?
               ORDER BY json_extract(j.scenario,'$.start'),j.close_at,j.id LIMIT 1""",
            (owner, service.now()),
        ).fetchone()
        return _job(row) if row else None


def asset_options(service, owner):
    with service.store.connection() as db:
        return [
            dict(row)
            for row in db.execute(
                """SELECT id,json_extract(spec,'$.name') AS name,json_extract(spec,'$.market') AS market,
                      json_extract(spec,'$.template') AS template,json_extract(spec,'$.location') AS location,
                      CASE WHEN stopped IS NULL THEN 'active' ELSE 'stopped' END AS status
               FROM assets WHERE owner=? ORDER BY name COLLATE NOCASE""",
                (owner,),
            )
        ]


def history(service, owner, query, asset=None):
    args = _query(query, {"asset", "mechanism", "from", "to", "limit", "offset"})
    filters = _filters(owner, args, asset)
    service.advance()
    with service.store.connection() as db:
        if filters[1]:
            service._asset(db, owner, filters[1])
        rows = db.execute(
            "SELECT j.*,a.spec AS asset_spec"
            + _MATCH
            + " ORDER BY j.day DESC,j.close_at DESC,j.id LIMIT ? OFFSET ?",
            (*filters, *_page(args)),
        )
        return [_job(r) for r in rows]


def summary(service, owner, query):
    args = _query(query, {"asset", "mechanism", "from", "to"})
    filters = _filters(owner, args)
    service.advance()
    totals = {}
    counts = {"count": 0, "compared": 0, "pending": 0, "unavailable": 0}
    with service.store.connection() as db:
        if filters[1]:
            service._asset(db, owner, filters[1])
        rows = db.execute(
            """SELECT json_extract(j.scenario,'$.currency') AS currency,
                json_extract(j.delivery,'$.status') AS delivery,
                json_extract(j.result,'$.status') AS status,
                json_extract(j.result,'$.result.profit') AS profit,
                json_extract(j.result,'$.baseline.profit') AS baseline,
                json_extract(j.result,'$.comparison_status.baseline') AS comparison"""
            + _MATCH,
            filters,
        )
        for row in rows:
            counts["count"] += 1
            if row["delivery"] == "unavailable" or row["status"] in ("void", "unavailable"):
                counts["unavailable"] += 1
            elif row["status"] != "settled" or row["comparison"] == "pending":
                counts["pending"] += 1
            elif (
                row["profit"] is None
                or row["baseline"] is None
                or row["comparison"] not in (None, "ready")
            ):
                counts["unavailable"] += 1
            else:
                delta = Decimal(str(row["profit"])) - Decimal(str(row["baseline"]))
                cents = int((delta * 100).to_integral_value(rounding=ROUND_HALF_UP))
                counts["compared"] += 1
                total = totals.setdefault(
                    row["currency"], {"cents": 0, "higher": 0, "equal": 0, "lower": 0}
                )
                total["cents"] += cents
                total["higher" if cents > 0 else "lower" if cents < 0 else "equal"] += 1
    return {**counts, "totals": totals}


def job(service, owner, job_id, *, include_inputs=False):
    service.advance()
    with service.store.connection() as db:
        row = db.execute(
            """SELECT j.*,a.spec AS asset_spec FROM jobs j JOIN assets a ON j.asset=a.id
            WHERE a.owner=? AND j.id=?""",
            (owner, job_id),
        ).fetchone()
    if not row:
        raise APIError(404, "job not found")
    result = _job(row)
    if include_inputs:
        result["inputs"] = json.loads(row["inputs"])
    return result


def usage(service, owner):
    capacities = {"storage": "power_mw", "producer": "connection_mw", "consumer": "max_mw"}
    totals = {k: Decimal(0) for k in capacities}
    count = 0
    with service.store.connection() as db:
        for row in db.execute(
            "SELECT spec FROM assets WHERE owner=? AND stopped IS NULL", (owner,)
        ):
            spec = json.loads(row["spec"])
            kind = spec["template"]
            totals[kind] += Decimal(str(spec["asset"][capacities[kind]]))
            count += 1
    return {
        "plan": "free-pilot",
        "active_assets": count,
        "registered_mw": sum(totals.values()),
        "by_template_mw": totals,
        "amount_due": 0,
        "automatic_charges": False,
    }

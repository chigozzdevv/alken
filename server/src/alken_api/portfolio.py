"""Organization-scoped portfolio, schedule history and pilot capacity."""

import json
from datetime import UTC, datetime
from decimal import Decimal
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
    return {
        "job": row["id"],
        "asset": row["asset"],
        "day": row["day"],
        "start": intervals(row["day"], scenario["market"], row["mechanism"])[0],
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
        "reason": delivery.get("reason") or delivery.get("fallback_reason") or result.get("reason"),
        "settlement": result.get(
            "status", "unavailable" if delivery.get("status") == "unavailable" else "pending"
        ),
        "comparisons": result.get("comparison_status"),
        "profit": result.get("result", {}).get("profit"),
        "baseline_profit": (result.get("baseline") or {}).get("profit"),
        "hindsight_profit": (result.get("hindsight") or {}).get("profit"),
        "simulated": result.get("simulated"),
    }


def history(service, owner, query, asset=None):
    args = _query(query, {"asset", "mechanism", "from", "to", "limit", "offset"})
    if asset and "asset" in args:
        raise ValueError("asset already specified")
    asset = asset or args.get("asset")
    start, end = args.get("from", "0001-01-01"), args.get("to", "9999-12-31")
    product = args.get("mechanism")
    if as_day(start) > as_day(end) or product not in (None, "day-ahead", "real-time"):
        raise ValueError("invalid range or mechanism")
    service.advance()
    with service.store.connection() as db:
        if asset:
            service._asset(db, owner, asset)
        rows = db.execute(
            """SELECT j.* FROM jobs j JOIN assets a ON j.asset=a.id
            WHERE a.owner=? AND (? IS NULL OR j.asset=?) AND (? IS NULL OR j.mechanism=?)
            AND j.day BETWEEN ? AND ? ORDER BY j.day DESC,j.close_at DESC,j.id LIMIT ? OFFSET ?""",
            (owner, asset, asset, product, product, start, end, *_page(args)),
        )
        return [_job(r) for r in rows]


def job(service, owner, job_id):
    service.advance()
    with service.store.connection() as db:
        row = db.execute(
            """SELECT j.* FROM jobs j JOIN assets a ON j.asset=a.id
            WHERE a.owner=? AND j.id=?""",
            (owner, job_id),
        ).fetchone()
    if not row:
        raise APIError(404, "job not found")
    return {**_job(row), "inputs": json.loads(row["inputs"])}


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

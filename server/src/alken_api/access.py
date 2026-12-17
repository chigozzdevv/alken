"""Organization approvals for automatic private assignments."""

import json
from math import inf

from alken.rounds import for_market

from .errors import APIError
from .private_history import histories
from .selection import candidates
from .store import encode
from .validation import fields, planner_list


def approved_planners(db, asset, mechanism, cutoff):
    row = db.execute(
        """SELECT planners FROM planner_access
           WHERE asset=? AND mechanism=? AND at<? ORDER BY at DESC,id DESC LIMIT 1""",
        (asset, mechanism, cutoff),
    ).fetchone()
    return set(json.loads(row[0])) if row else set()


def _spec(service, db, owner, asset, mechanism):
    row = service._asset(db, owner, asset)
    spec = json.loads(row["spec"])
    for_market(service.clock().date(), spec["market"], mechanism)
    return spec, row["stopped"]


def current(service, owner, asset, mechanism):
    with service.store.connection() as db:
        _spec(service, db, owner, asset, mechanism)
        return {"planners": sorted(approved_planners(db, asset, mechanism, inf))}


def performance(service, owner, asset, mechanism):
    with service.store.connection() as db:
        spec, _ = _spec(service, db, owner, asset, mechanism)
        group = mechanism, spec["market"], spec["template"]
        records = histories(db, owner, group, service.now())
        return {"planners": [{"hotkey": key, **value} for key, value in sorted(records.items())]}


def configure(service, owner, asset, mechanism, body):
    fields(body, {"planners"})
    planner_list(body["planners"])
    requested = set(body["planners"])
    with service.store.connection(write=True) as db:
        spec, stopped = _spec(service, db, owner, asset, mechanism)
        if stopped is not None and requested:
            raise APIError(409, "asset stopped")
        previous = approved_planners(db, asset, mechanism, inf)
        if requested - previous:
            rows, _ = candidates(
                db,
                (mechanism, spec["market"], spec["template"]),
                service.now(),
                {"risk_preference": "aggressive"},
                private=True,
                freeze=False,
                owner=owner,
            )
            available = {row["hotkey"] for row in rows}
            if requested - previous - available:
                raise APIError(409, "planner availability changed, review the current list")
        planners = sorted(requested)
        if previous != requested:
            db.execute(
                "INSERT INTO planner_access(asset,mechanism,at,planners) VALUES(?,?,?,?)",
                (asset, mechanism, service.now(), encode(planners)),
            )
        return {"planners": planners}

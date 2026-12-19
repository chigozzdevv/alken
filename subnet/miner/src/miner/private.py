"""Poll authorized private assignments independently of the public commitment clock."""

import json
import logging
import time
from datetime import datetime
from pathlib import Path
from urllib.request import Request, build_opener

from alken.chain.peer import NoRedirect
from alken.chain.worker import origin
from alken.execution import bounded
from alken.forecast import forecast_plan
from alken.markets import Archive

from .runner import load_planner, validate_plans

log = logging.getLogger(__name__)


def add_command(commands):
    p = commands.add_parser("private", help="serve private jobs using a planner key")
    p.add_argument("--archive", required=True)
    p.add_argument("--snapshot", action="store_true", help="Use an immutable price archive")
    p.add_argument("--customer-api", required=True)
    p.add_argument("--key-file", required=True, type=Path)
    p.add_argument("--planner", help="trusted private planner module:function")
    p.add_argument("--interval", type=int, default=15)
    p.add_argument("--once", action="store_true")


def forecast(scenarios, archive):
    return [plan for s in scenarios if (plan := forecast_plan(s, archive)) is not None]


class PrivateMiner:
    def __init__(self, url, key, archive, *, planner=forecast, clock=time.time):
        self.url = origin(url) + "/v1/planner/"
        if not key or not key.isascii() or any(c.isspace() for c in key):
            raise ValueError("invalid planner credential")
        self.key = key
        self.archive = archive
        self.planner = planner
        self.clock = clock
        self.transport = build_opener(NoRedirect())

    def request(self, path, body=None):
        req = Request(
            self.url + path,
            method="GET" if body is None else "PUT",
            data=None if body is None else json.dumps(body, allow_nan=False).encode(),
            headers={"Authorization": "Bearer " + self.key, "Content-Type": "application/json"},
        )
        with self.transport.open(req, timeout=10) as response:
            raw = response.read(8_000_001)
        if len(raw) > 8_000_000:
            raise ValueError("oversized job response")
        return json.loads(raw)

    def propose(self, job):
        deadline = datetime.fromisoformat(job["deadline"]).timestamp()
        s = job["scenario"]
        if s.get("source") != "private" or self.clock() >= deadline:
            return False
        budget = min(90, deadline - self.clock())
        if budget <= 0:
            return False
        plans = bounded(budget, self.planner, [s], self.archive)
        validate_plans([s], plans)
        if not plans or self.clock() >= deadline:
            return False
        self.request(
            f"jobs/{job['job']}/proposal",
            {"proposal": plans[0], "input_revision": job["input_revision"]},
        )
        return True

    def once(self):
        self.request("availability", {"available": True, "lease_seconds": 180})
        jobs = self.request("jobs")
        count = 0
        for job in jobs:
            try:
                count += self.propose(job)
            except Exception as exc:
                log.warning("Private proposal pending (%s)", type(exc).__name__)
        return {"assigned": len(jobs), "submitted": count}


def run(args):
    if not 1 <= args.interval <= 60:
        raise ValueError("private poll interval must be 1–60 seconds")
    miner = PrivateMiner(
        args.customer_api,
        args.key_file.read_text().strip(),
        Archive(args.archive, snapshot=getattr(args, "snapshot", False)),
        planner=load_planner(args.planner) if args.planner else forecast,
    )
    if args.once:
        return miner.once()
    try:
        while True:
            try:
                miner.once()
            except Exception as exc:
                log.warning("Private polling failed (%s)", type(exc).__name__)
            time.sleep(args.interval)
    finally:
        try:
            miner.request("availability", {"available": False})
        except (OSError, ValueError):
            log.warning("Availability will expire automatically")

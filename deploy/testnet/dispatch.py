"""Keep the two US benchmark plans together before the miner commits."""

import json
import logging
import os
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import partial
from pathlib import Path
from tempfile import NamedTemporaryFile

from alken.chain.evidence import digest
from alken.dispatch_risk import protect
from alken.protocol import canonical
from alken.rounds import as_day, get
from alken.simulator import project

LEAD_MINUTES = {"m2": 60, "m6": 90, "m7": 80, "m8": 70}
VERSION = "us-dispatch-1"


def planning_cutoff(s, node):
    lead = LEAD_MINUTES["m2" if node == "m4" else node]
    return get(s["round"]).commit_at - timedelta(minutes=lead)


def now_utc():
    return datetime.now(UTC)


@dataclass(frozen=True)
class DispatchPairs:
    root: Path
    start: date

    @classmethod
    def configured(cls):
        root = os.getenv("ALKEN_DISPATCH_ROOT")
        start = os.getenv("ALKEN_DISPATCH_START")
        if not root and not start:
            return None
        if not root or not start:
            raise ValueError("Dispatch capture needs both a directory and an operating day")
        return cls(Path(root), as_day(start))

    def active(self, s):
        return (
            s["source"] == "synthetic"
            and s["market"] in {"miso", "caiso"}
            and as_day(s["day"]) >= self.start
        )

    def identity(self, node, key, s):
        return {
            "version": VERSION,
            "node": node,
            "hotkey": key,
            "scenario": digest(s),
            "cutoff": planning_cutoff(s, node).isoformat(),
        }

    def path(self, node, s):
        return self.root / node / (digest(s) + ".json")

    def read(self, node, key, s):
        path = self.path(node, s)
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            entry = json.loads(f.read(1_000_000))
        if not isinstance(entry, dict):
            raise TypeError("Invalid dispatch capture")
        original, revised = entry.pop("original"), entry.pop("revised")
        recorded = datetime.fromisoformat(entry.pop("recorded"))
        if entry != self.identity(node, key, s) or not (
            datetime.fromisoformat(entry["cutoff"]) <= recorded < get(s["round"]).commit_at
        ):
            raise ValueError(f"{node} invalid dispatch identity or timing")
        for plan in (original, revised):
            if project(s, plan) != plan:
                raise ValueError(f"{node} invalid recorded schedule")
        return original, revised

    def adjust(self, node, key, s, plan, archive):
        if not self.active(s):
            return plan
        try:
            path = self.path(node, s)
            if path.exists():
                return self.read(node, key, s)[1]
            identity = self.identity(node, key, s)
            cutoff = datetime.fromisoformat(identity["cutoff"])
            revised = protect(s, plan, archive, before=cutoff)
            if project(s, revised) != revised:
                raise ValueError("Invalid revised dispatch")
            now = now_utc()
            if not cutoff <= now < get(s["round"]).commit_at:
                raise ValueError("Outside dispatch window")
            pair = dict(identity, original=plan, revised=revised, recorded=now.isoformat())
            with NamedTemporaryFile(dir=path.parent) as f:
                f.write(canonical(pair))
                f.flush()
                os.fchmod(f.fileno(), 0o640)
                os.fsync(f.fileno())
                os.link(f.name, path)
            return revised
        except Exception:
            logging.getLogger(__name__).exception("Retaining original schedule for %s", s["id"])
            return plan

    def wrap(self, node, key, planner):
        if node not in (*LEAD_MINUTES, "m4"):
            raise ValueError("Unexpected dispatch participant")
        return partial(planner, adjust=partial(self.adjust, node, key))

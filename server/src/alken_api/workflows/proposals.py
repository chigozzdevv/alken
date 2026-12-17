import json
from datetime import UTC, datetime

from alken.protocol import bundle_hash
from alken.rounds import get
from alken.simulator import project

from ..errors import APIError
from ..store import digest, encode


class Proposals:
    def set_available(self, hotkey, available, lease_seconds=None):
        if type(available) is not bool:
            raise ValueError("available must be true or false")
        if available and lease_seconds is None:
            lease_seconds = 300
        if lease_seconds is not None and (
            type(lease_seconds) is not int or not 1 <= lease_seconds <= 600
        ):
            raise ValueError("invalid availability lease")
        with self.store.connection(write=True) as db:
            now = self.now()
            # Preserve the last heartbeat before the oldest unprocessed assignment.
            db.execute(
                """DELETE FROM planners WHERE hotkey=? AND at < (
                    SELECT max(at) FROM planners WHERE hotkey=? AND at < MIN(?, COALESCE(
                    (SELECT min(commit_at) FROM jobs WHERE ranking IS NULL AND visibility='private'),?)))""",
                (hotkey, hotkey, now - 86400, now),
            )
            db.execute(
                "INSERT OR REPLACE INTO planners(hotkey,at,available,expires) VALUES(?,?,?,?)",
                (hotkey, now, available, now + lease_seconds if lease_seconds else None),
            )
        return {"available": available}

    def private_jobs(self, planner):
        self.advance()
        with self.store.connection() as db:
            rows = db.execute(
                """SELECT id,revision,scenario,close_at FROM jobs WHERE assigned=? AND visibility='private'
                AND private_proposal IS NULL AND delivery IS NULL AND close_at>? ORDER BY close_at,id LIMIT 100""",
                (planner, self.now()),
            )
            return [
                {
                    "job": r["id"],
                    "input_revision": r["revision"],
                    "scenario": json.loads(r["scenario"]),
                    "deadline": datetime.fromtimestamp(r["close_at"], UTC).isoformat(),
                }
                for r in rows
            ]

    def submit_private(self, planner, job_id, revision, proposal):
        self.advance()
        with self.store.connection(write=True) as db:
            row = db.execute(
                "SELECT * FROM jobs WHERE id=? AND assigned=? AND visibility='private'",
                (job_id, planner),
            ).fetchone()
            if row is None:
                raise APIError(404, "assignment not found")
            if row["revision"] != revision:
                raise APIError(409, "wrong input revision")
            reference = "private_" + digest([job_id, revision, planner, proposal])
            if (
                row["private_proposal"]
                and json.loads(row["private_proposal"])["reference"] == reference
            ):
                return {"reference": reference}
            if self.now() >= row["close_at"]:
                raise APIError(409, "proposal deadline has passed")
            plan = project(json.loads(row["scenario"]), proposal)
            if self.now() >= row["close_at"]:
                raise APIError(409, "proposal verification completed after the deadline")
            db.execute(
                "INSERT OR IGNORE INTO submissions VALUES(?,?)",
                (
                    reference,
                    encode(
                        {
                            "job": job_id,
                            "input_revision": revision,
                            "planner": planner,
                            "proposal": proposal,
                        }
                    ),
                ),
            )
            db.execute(
                "UPDATE jobs SET private_proposal=? WHERE id=?",
                (encode({"reference": reference, "plan": plan}), job_id),
            )
        return {"reference": reference}

    def ingest_public(self, ctx, events, store, round_id):
        """Only signed public evidence can enter the candidate table."""
        from alken.chain.evidence import Pending, verify_receipt_batches

        schedule = get(round_id)
        if (
            round_id not in ctx.rounds
            or ctx.commit_at != schedule.commit_at.timestamp()
            or ctx.reveal_at != schedule.reveal_at.timestamp()
        ):
            raise ValueError("receipt context does not match market deadlines")
        if self.now() >= ctx.reveal_at:
            return {"new_candidates": 0, "missing_batches": []}
        # One unavailable signed batch cannot obscure an independently verified
        # candidate in a different batch. The settlement verifier still requires
        # the complete union when evaluating the public score.
        commits = [e for e in events if e.kind == "commit"]
        accepted = {}
        missing = []
        for event in sorted(
            (e for e in events if e.kind == "receipt"), key=lambda e: (e.height, e.index)
        ):
            try:
                proven, refs = verify_receipt_batches(
                    ctx, [*commits, event], store, round_id=round_id, observer_at=self.now()
                )
            except Pending:
                missing.append(event.ref)
                continue
            for hotkey, reveal in proven.items():
                accepted.setdefault(hotkey, (reveal, refs))
        added = 0
        with self.store.connection(write=True) as db:
            seen = self.now()
            for row in db.execute(
                "SELECT * FROM jobs WHERE round=? AND visibility='public' AND close_at>?",
                (round_id, seen),
            ).fetchall():
                s = json.loads(row["scenario"])
                for hotkey, (reveal, refs) in accepted.items():
                    matches = [
                        p
                        for p in reveal["bundle"]["schedules"]
                        if isinstance(p, dict) and p.get("scenario") == s["id"]
                    ]
                    if len(matches) != 1:
                        continue
                    try:
                        plan = project(s, matches[0])
                    except (ValueError, TypeError, ArithmeticError):
                        continue
                    evidence = {
                        "round": round_id,
                        "scenario": s["id"],
                        "hotkey": hotkey,
                        "genesis": ctx.genesis,
                        "netuid": ctx.netuid,
                        "block_extrinsics": refs,
                        "commitment": bundle_hash(
                            reveal["bundle"], bytes.fromhex(reveal["salt"])
                        ).hex(),
                    }
                    reference = "reveal_" + digest(evidence)
                    verified_at = self.now()
                    if verified_at >= row["close_at"]:
                        continue
                    db.execute(
                        "INSERT OR IGNORE INTO submissions VALUES(?,?)",
                        (reference, encode(evidence)),
                    )
                    inserted = db.execute(
                        "INSERT OR IGNORE INTO candidates VALUES(?,?,?,?,?)",
                        (row["id"], hotkey, encode(plan), reference, verified_at),
                    )

                    added += inserted.rowcount
        return {"new_candidates": added, "missing_batches": missing}

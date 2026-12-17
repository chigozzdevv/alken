import json
from uuid import uuid4

from alken.protocol import opt_in_message
from alken.rounds import get

from ..errors import APIError
from ..store import digest, encode
from ..validation import asset_spec, operating_job


class Assets:
    @staticmethod
    def _asset(db, customer, asset_id):
        row = db.execute(
            "SELECT * FROM assets WHERE id=? AND owner=?", (asset_id, customer)
        ).fetchone()
        if row is None:
            raise APIError(404, "asset not found")
        return row

    def register_asset(self, customer, spec):
        spec = asset_spec(spec)
        asset_id = "ast_" + uuid4().hex
        with self.store.connection(write=True) as db:
            db.execute("INSERT INTO assets VALUES(?,?,?,NULL)", (asset_id, customer, encode(spec)))
        return {"id": asset_id, "status": "active", **spec}

    def asset(self, customer, asset_id):
        with self.store.connection() as db:
            row = self._asset(db, customer, asset_id)
        return {
            "id": asset_id,
            "status": "active" if row["stopped"] is None else "stopped",
            **json.loads(row["spec"]),
        }

    def stop_asset(self, customer, asset_id):
        with self.store.connection(write=True) as db:
            if self._asset(db, customer, asset_id)["stopped"] is not None:
                return {"id": asset_id, "status": "stopped"}
            now = self.now()
            db.execute("UPDATE assets SET stopped=? WHERE id=?", (now, asset_id))
            db.execute(
                """INSERT INTO planner_access(asset,mechanism,at,planners)
                   SELECT asset,mechanism,?,'[]' FROM planner_access
                   WHERE asset=? GROUP BY asset,mechanism""",
                (now, asset_id),
            )
            db.execute("DELETE FROM recurrences WHERE asset=?", (asset_id,))
            affected = db.execute(
                "SELECT round FROM jobs WHERE asset=? AND visibility='public' AND seed_at>?",
                (asset_id, now),
            ).fetchall()
            # Published public rounds and already committed jobs retain their inputs and access.
            db.execute(
                """DELETE FROM jobs WHERE asset=? AND
                       ((visibility='public' AND seed_at>?) OR (visibility='private' AND commit_at>?))""",
                (asset_id, now, now),
            )
            for row in affected:
                self._update_envelope(db, row["round"])
        return {"id": asset_id, "status": "stopped"}

    def put_inputs(self, customer, asset_id, day, mechanism, inputs):
        with self.store.connection(write=True) as db:
            result = self.write_inputs(db, customer, asset_id, day, mechanism, inputs)
            db.execute("DELETE FROM recurring_jobs WHERE job=?", (result["job"],))
            return result

    def write_inputs(self, db, customer, asset_id, day, mechanism, inputs):
        asset = self._asset(db, customer, asset_id)
        if asset["stopped"] is not None:
            raise APIError(409, "asset stopped")
        old = db.execute(
            "SELECT * FROM jobs WHERE asset=? AND day=? AND mechanism=?",
            (asset_id, day, mechanism),
        ).fetchone()
        job_id = old["id"] if old else uuid4().hex
        r, scenario = operating_job(json.loads(asset["spec"]), day, mechanism, inputs, job_id)
        if r.day.isoformat() != day:
            raise ValueError("use ISO operating date")
        visibility = inputs.get("visibility", "private")
        cutoff = (
            r.seed_at
            if visibility == "public" or (old and old["visibility"] == "public")
            else r.commit_at
        )
        revision = "inputs_" + digest([scenario, inputs])
        if old and old["revision"] == revision:
            return {"input_revision": revision, "job": job_id}
        if self.now() >= cutoff.timestamp():
            raise APIError(409, "operating inputs or publication consent already frozen")
        if visibility == "public" and self.signer is None:
            raise APIError(503, "public enrollment needs the subnet owner's configured signer")
        db.execute(
            """INSERT INTO jobs(id,asset,day,mechanism,round,visibility,seed_at,commit_at,close_at,
                   checkpoint,revision,inputs,scenario) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(asset,day,mechanism) DO UPDATE SET visibility=excluded.visibility,
                   revision=excluded.revision, inputs=excluded.inputs, scenario=excluded.scenario,
                   baseline=NULL, baseline_ref=NULL, baseline_day=NULL, baseline_published=NULL""",
            (
                job_id,
                asset_id,
                day,
                mechanism,
                r.id,
                visibility,
                r.seed_at.timestamp(),
                r.commit_at.timestamp(),
                r.reveal_at.timestamp(),
                r.checkpoint(scenario["template"]).timestamp(),
                revision,
                encode(inputs),
                encode(scenario),
            ),
        )
        if visibility == "public" or (old and old["visibility"] == "public"):
            self._update_envelope(db, r.id)
        if self.now() >= cutoff.timestamp():
            raise APIError(409, "input update completed after the publication cutoff")
        return {"input_revision": revision, "job": job_id}

    def _update_envelope(self, db, round_id):
        # A withdrawal without a signer must invalidate any previously staged list.
        # The next configured owner process can sign the remaining public records.
        if self.signer is None:
            db.execute("DELETE FROM customer_lists WHERE round=?", (round_id,))
            return None
        rows = db.execute(
            "SELECT scenario FROM jobs WHERE round=? AND visibility='public'", (round_id,)
        )
        scenarios = sorted((json.loads(row[0]) for row in rows), key=lambda s: s["id"])
        owner, sign = self.signer
        envelope = {
            "round": round_id,
            "scenarios": scenarios,
            "owner": owner,
            "signature": sign(opt_in_message(round_id, scenarios)).hex(),
        }
        db.execute(
            "INSERT OR REPLACE INTO customer_lists VALUES (?,?)", (round_id, encode(envelope))
        )
        return envelope

    def public_assets(self, round_id):
        r = get(round_id)
        with self.store.connection(write=True) as db:
            if self.now() < r.seed_at.timestamp():
                raise APIError(409, "public list has not frozen")
            old = db.execute(
                "SELECT envelope FROM customer_lists WHERE round=?", (r.id,)
            ).fetchone()
            if old:
                return json.loads(old[0])
            if self.signer is None:
                raise APIError(503, "owner signer unavailable")
            return self._update_envelope(db, r.id)

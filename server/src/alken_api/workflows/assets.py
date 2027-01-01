import json
from uuid import uuid4

from alken.protocol import opt_in_message
from alken.rounds import get

from ..errors import APIError
from ..recurrence import _matching_dates
from ..store import digest, encode
from ..validation import PLANNER_SETTINGS, asset_spec, fields, operating_job


class Assets:
    @staticmethod
    def _asset(db, customer, asset_id):
        row = db.execute(
            "SELECT * FROM assets WHERE id=? AND owner=?", (asset_id, customer)
        ).fetchone()
        if row is None:
            raise APIError(404, "asset not found")
        return row

    @staticmethod
    def _asset_revision(row):
        return digest([row["id"], row["spec"], row["stopped"]])

    def _check_asset_revision(self, row, revision):
        if revision != self._asset_revision(row):
            raise APIError(409, "This asset changed. Reload the latest details before continuing.")

    def _pending_publication(self, db, asset_id):
        pending = db.execute(
            """SELECT 1 FROM jobs WHERE asset=? AND visibility='public' AND seed_at>? LIMIT 1""",
            (asset_id, self.now()),
        ).fetchone()
        return pending is not None

    def _check_public_access(self, db, asset_id, can_publish):
        if not can_publish and self._pending_publication(db, asset_id):
            raise APIError(403, "Ask the owner to manage this asset while it has a public request.")

    @staticmethod
    def _context_locked(db, asset_id):
        used = db.execute(
            """SELECT 1 FROM jobs WHERE asset=?
               UNION ALL SELECT 1 FROM recurrences WHERE asset=?
               UNION ALL SELECT 1 FROM planner_access WHERE asset=? AND planners!='[]'
               LIMIT 1""",
            (asset_id, asset_id, asset_id),
        ).fetchone()
        return used is not None

    def _asset_details(self, db, customer, asset_id):
        row = self._asset(db, customer, asset_id)
        return {
            "id": asset_id,
            "status": "active" if row["stopped"] is None else "stopped",
            "revision": self._asset_revision(row),
            "context_locked": self._context_locked(db, asset_id),
            "pending_publication": self._pending_publication(db, asset_id),
            **json.loads(row["spec"]),
        }

    def register_asset(self, customer, spec):
        spec = asset_spec(spec)
        asset_id = "ast_" + uuid4().hex
        with self.store.connection(write=True) as db:
            db.execute("INSERT INTO assets VALUES(?,?,?,NULL)", (asset_id, customer, encode(spec)))
            return self._asset_details(db, customer, asset_id)

    def asset(self, customer, asset_id):
        with self.store.connection() as db:
            return self._asset_details(db, customer, asset_id)

    def update_asset(self, customer, asset_id, body, *, can_publish=True):
        fields(body, {"revision", "spec"})
        with self.store.connection(write=True) as db:
            row = self._asset(db, customer, asset_id)
            self._check_asset_revision(row, body["revision"])
            self._check_public_access(db, asset_id, can_publish)
            old, spec = json.loads(row["spec"]), asset_spec(body["spec"])
            changed = any(spec[k] != old[k] for k in ("market", "template", "location"))
            if changed and self._context_locked(db, asset_id):
                raise APIError(409, "Register a new asset to change the market or equipment type.")
            if old["asset"] != spec["asset"]:
                rules = db.execute(
                    "SELECT mechanism,rule FROM recurrences WHERE asset=?", (asset_id,)
                )
                for mechanism, values in rules:
                    rule = json.loads(values)
                    if rule.get("paused"):
                        continue
                    dates = _matching_dates(rule, spec["market"], mechanism, self.now())
                    first = next(dates, None)
                    if first is None:
                        continue
                    try:
                        operating_job(spec, str(first), mechanism, rule["inputs"], "rule")
                    except ValueError as exc:
                        raise APIError(
                            409,
                            f"These limits conflict with your {mechanism} recurring schedule. "
                            "Edit or pause it first.",
                        ) from exc
            db.execute("UPDATE assets SET spec=? WHERE id=?", (encode(spec), asset_id))
            return self._asset_details(db, customer, asset_id)

    def resume_asset(self, customer, asset_id, body):
        fields(body, {"revision"})
        with self.store.connection(write=True) as db:
            row = self._asset(db, customer, asset_id)
            self._check_asset_revision(row, body["revision"])
            asset_spec(json.loads(row["spec"]))
            db.execute("UPDATE assets SET stopped=NULL WHERE id=?", (asset_id,))
            return self._asset_details(db, customer, asset_id)

    def stop_asset(self, customer, asset_id, *, revision=None, can_publish=True):
        with self.store.connection(write=True) as db:
            row = self._asset(db, customer, asset_id)
            if revision is not None:
                self._check_asset_revision(row, revision)
            if row["stopped"] is not None:
                return {"id": asset_id, "status": "stopped"}
            self._check_public_access(db, asset_id, can_publish)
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

    def input_preview(self, customer, asset_id, day, mechanism):
        with self.store.connection() as db:
            self._asset(db, customer, asset_id)
            row = db.execute(
                """SELECT j.id,j.revision,j.visibility,j.inputs,r.job IS NOT NULL AS recurring
                   FROM jobs j LEFT JOIN recurring_jobs r ON r.job=j.id
                   WHERE j.asset=? AND j.day=? AND j.mechanism=?""",
                (asset_id, day, mechanism),
            ).fetchone()
        current = None
        if row:
            saved = json.loads(row["inputs"])
            current = {
                "job": row["id"],
                "revision": row["revision"],
                "visibility": row["visibility"],
                "recurring": bool(row["recurring"]),
                "has_contract": "contracted_mwh" in saved,
                "inputs": {
                    k: v
                    for k, v in saved.items()
                    if k
                    in {
                        "start_load_mw",
                        "start_energy_mwh",
                        "target_energy_mwh",
                        "state_basis",
                        *PLANNER_SETTINGS,
                    }
                },
            }
        return {"current": current, "public_available": self.signer is not None}

    def put_inputs(
        self, customer, asset_id, day, mechanism, inputs, *, check_revision=False, can_publish=True
    ):
        with self.store.connection(write=True) as db:
            result = self.write_inputs(
                db,
                customer,
                asset_id,
                day,
                mechanism,
                inputs,
                check_revision=check_revision,
                can_publish=can_publish,
            )
            db.execute(
                """DELETE FROM recurring_jobs WHERE job=? AND EXISTS (
                   SELECT 1 FROM jobs WHERE id=job AND commit_at>?)""",
                (result["job"], self.now()),
            )
            return result

    def write_inputs(
        self,
        db,
        customer,
        asset_id,
        day,
        mechanism,
        inputs,
        *,
        check_revision=False,
        can_publish=True,
    ):
        asset = self._asset(db, customer, asset_id)
        if asset["stopped"] is not None:
            raise APIError(409, "asset stopped")
        if "asset_revision" in inputs:
            inputs = inputs.copy()
            if inputs.pop("asset_revision") != self._asset_revision(asset):
                raise APIError(409, "Equipment changed. Reload the asset before scheduling.")
        old = db.execute(
            "SELECT * FROM jobs WHERE asset=? AND day=? AND mechanism=?",
            (asset_id, day, mechanism),
        ).fetchone()
        if not can_publish and (
            inputs.get("visibility") == "public" or (old and old["visibility"] == "public")
        ):
            raise APIError(403, "Only authorized publishers can change a public request.")
        if check_revision or "expected_revision" in inputs:
            inputs = inputs.copy()
            if inputs.pop("expected_revision", None) != (old["revision"] if old else None):
                raise APIError(
                    409, "This schedule changed. Review the latest request before saving."
                )
            if old:
                prior = json.loads(old["inputs"])
                contract = {"contracted_mwh", "contract_prices", "balancing_mwh"}
                if contract.intersection(prior).difference(inputs):
                    raise APIError(
                        409, "Retain all existing contract fields when replacing this schedule."
                    )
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
            raise APIError(409, "This deadline has passed. Choose the next available day.")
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

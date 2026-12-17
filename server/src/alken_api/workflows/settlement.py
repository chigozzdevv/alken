import json

from alken.chain.evidence import Pending
from alken.execution import bounded
from alken.scoring import BenchmarkUnavailable, baseline, best
from alken.simulator import MODEL_VERSION, settle

from .. import private_history
from ..errors import APIError
from ..store import digest, encode


class Settlement:
    def settle_public(
        self,
        asset_id,
        day,
        mechanism,
        ctx,
        events,
        store,
        expected,
        checkpoint_height,
        *,
        solver_seconds=90,
    ):
        """Apply one independently reconstructed public certificate, including a shared void."""
        from ..certificates import settlement_inputs

        self.advance()
        with self.store.connection() as db:
            row = db.execute(
                "SELECT * FROM jobs WHERE asset=? AND day=? AND mechanism=?",
                (asset_id, day, mechanism),
            ).fetchone()
        if row is None or row["visibility"] != "public":
            raise ValueError("customer did not enroll this asset in the public round")
        if self.now() < row["checkpoint"]:
            raise APIError(409, "settlement checkpoint has not arrived")
        verified = settlement_inputs(
            ctx,
            events,
            store,
            expected,
            checkpoint_height,
            json.loads(row["scenario"]),
            row["checkpoint"],
            self.now(),
        )
        if not verified["void"]:
            return self._settle(
                asset_id,
                day,
                mechanism,
                verified["prices"],
                reference=verified["reference"],
                generation=verified["generation"],
                visibility="public",
                history=verified["history"],
                solver_seconds=solver_seconds,
            )
        result = {
            "status": "void",
            "reason": verified["reason"],
            "source_revision": verified["reference"],
            "plan_id": json.loads(row["delivery"]).get("plan_id"),
        }
        with self.store.connection(write=True) as db:
            current = db.execute(
                "SELECT result,result_ref FROM jobs WHERE id=?", (row["id"],)
            ).fetchone()
            if current["result"] and current["result_ref"] != verified["reference"]:
                raise APIError(409, "result already finalized")
            db.execute(
                "UPDATE jobs SET result=?,result_ref=? WHERE id=?",
                (encode(result), verified["reference"], row["id"]),
            )
        return result

    def settle_plan(
        self,
        asset_id,
        day,
        mechanism,
        prices,
        *,
        reference,
        generation=None,
        solver_seconds=90,
        source_manifest=None,
        defer_comparisons=False,
    ):
        """Trusted private market-data importer; public submissions must pass settle_public()."""
        return self._settle(
            asset_id,
            day,
            mechanism,
            prices,
            reference=reference,
            generation=generation,
            visibility="private",
            source_manifest=source_manifest,
            defer_comparisons=defer_comparisons,
            solver_seconds=solver_seconds,
        )

    def _settle(
        self,
        asset_id,
        day,
        mechanism,
        prices,
        *,
        reference,
        generation,
        visibility,
        history=None,
        source_manifest=None,
        defer_comparisons=False,
        solver_seconds=90,
    ):
        """In-process hook for the trusted verifier after a market checkpoint has been certified."""
        if not reference:
            raise ValueError("certified source reference required")
        if type(solver_seconds) is not int or solver_seconds < 1:
            raise ValueError("solver_seconds must be a positive integer")
        self.advance()
        with self.store.connection() as db:
            row = db.execute(
                "SELECT * FROM jobs WHERE asset=? AND day=? AND mechanism=?",
                (asset_id, day, mechanism),
            ).fetchone()
        if row is None:
            raise APIError(404, "job not found")
        if row["visibility"] != visibility:
            raise ValueError("wrong settlement path for job visibility")
        evidence = digest([reference, prices, generation])
        if row["result"]:
            if row["result_ref"] != evidence:
                raise APIError(409, "result already settled against different inputs")
            previous = json.loads(row["result"])
            if "pending" not in previous.get("comparison_status", {}).values():
                return previous
        if self.now() < row["checkpoint"]:
            raise APIError(409, "settlement checkpoint has not arrived")
        d = json.loads(row["delivery"])
        if d["status"] != "delivered":
            return d
        if d["simulator_version"] != MODEL_VERSION:
            raise APIError(409, "the original simulator version is required to replay this plan")
        s, inputs = json.loads(row["scenario"]), json.loads(row["inputs"])
        actions = {k: d[k] for k in ("net_mw", "load_mw", "output_share", "battery_mw") if k in d}
        actions["scenario"] = s["id"]
        contract = {
            k: inputs[k]
            for k in ("contracted_mwh", "contract_prices", "balancing_mwh")
            if k in inputs
        }
        if not row["result"]:
            # Publish the verified replay before either optimization starts. A GET or a
            # restarted service can read it even if the optimizer is interrupted.
            core = {
                "status": "settled",
                "simulated": True,
                "plan_id": d["plan_id"],
                "asset": asset_id,
                "day": day,
                "mechanism": mechanism,
                "input_revision": d["input_revision"],
                "source_revision": reference,
                "result": settle(s, actions, prices, generation, **contract),
                "baseline": None,
                "hindsight": None,
                "comparison_status": {
                    "baseline": "pending" if history or row["baseline"] else "unavailable",
                    "hindsight": "pending",
                },
            }
            if source_manifest is not None:
                core["source_manifest"] = source_manifest
            with self.store.connection(write=True) as db:
                db.execute(
                    "UPDATE jobs SET result=?,result_ref=? WHERE id=? AND result IS NULL",
                    (encode(core), evidence, row["id"]),
                )
                current = db.execute(
                    "SELECT result,result_ref FROM jobs WHERE id=?", (row["id"],)
                ).fetchone()
                if current["result_ref"] != evidence:
                    raise APIError(409, "result already settled against different inputs")
                previous = json.loads(current["result"])
        if defer_comparisons:
            return previous
        for label, status in previous.get("comparison_status", {}).copy().items():
            if status != "pending":
                continue
            try:
                if label == "hindsight":
                    if source_manifest is not None:
                        plan = bounded(
                            solver_seconds + 5,
                            best,
                            s,
                            prices,
                            generation,
                            time_limit=solver_seconds,
                        )
                    else:
                        plan = best(s, prices, generation, time_limit=solver_seconds)
                elif history is not None:
                    plan = baseline(s, **history, time_limit=solver_seconds)
                else:
                    plan = json.loads(row["baseline"])
            except (BenchmarkUnavailable, Pending):
                continue
            comparison = settle(s, plan, prices, generation, **contract)
            # Concurrent retries may independently finish different comparisons.
            # Merge into the latest value without replacing the original replay.
            with self.store.connection(write=True) as db:
                current = db.execute(
                    "SELECT result FROM jobs WHERE id=? AND result_ref=?", (row["id"], evidence)
                ).fetchone()
                if current is None:
                    raise APIError(409, "settlement revision changed")
                previous = json.loads(current["result"])
                if previous["comparison_status"][label] == "pending":
                    previous[label] = comparison
                    previous["comparison_status"][label] = "ready"
                    db.execute("UPDATE jobs SET result=? WHERE id=?", (encode(previous), row["id"]))
                    if label == "baseline" and visibility == "private" and d["source"] == "miner":
                        private_history.record(
                            db, row["id"], self.now(), "compared", scenario=s, result=previous
                        )
        with self.store.connection() as db:
            current = db.execute("SELECT result FROM jobs WHERE id=?", (row["id"],)).fetchone()
            return json.loads(current["result"])

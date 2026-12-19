import json

from alken.forecast import aligned
from alken.rounds import MARKETS, for_market, intervals
from alken.scoring import baseline
from alken.scoring.optimizer import private_candidate
from alken.simulator import MODEL_VERSION, project

from .. import private_history
from ..access import approved_planners
from ..errors import APIError
from ..selection import candidates
from ..store import digest, encode


class Delivery:
    def _freeze(self, db, row, now):
        if row["ranking"] is not None:
            return
        s = json.loads(row["scenario"])
        cutoff = row["commit_at"]
        group = (row["mechanism"], s["market"], s["template"])
        inputs = json.loads(row["inputs"])
        private = row["visibility"] == "private"
        ranked, decision = candidates(
            db, group, cutoff, inputs, private=private, freeze=True, owner=row["owner"]
        )
        assigned = None
        if private:
            if inputs.get("planner_selection") == "automatic":
                allowed = approved_planners(db, row["asset"], row["mechanism"], cutoff)
            else:
                allowed = set(inputs.get("authorized_planners", []))
            ranked = [item for item in ranked if item["hotkey"] in allowed]
            if ranked and now < row["close_at"]:
                assigned = ranked[0]["hotkey"]
                private_history.reserve(db, row["owner"], group, row, assigned)
        db.execute(
            "UPDATE jobs SET ranking=?, assigned=?, selection=? WHERE id=?",
            (encode(ranked), assigned, encode(decision), row["id"]),
        )

    def _deliver(self, db, row, now):
        scenario = json.loads(row["scenario"])
        candidate = None
        chosen = row["assigned"]
        if row["visibility"] == "private" and row["private_proposal"]:
            candidate = json.loads(row["private_proposal"])
        elif row["visibility"] == "public":
            for entry in json.loads(row["ranking"]):
                record = db.execute(
                    "SELECT proposal,reference FROM candidates WHERE job=? AND hotkey=? AND seen_at<?",
                    (row["id"], entry["hotkey"], row["close_at"]),
                ).fetchone()
                if record:
                    chosen = entry["hotkey"]
                    candidate = {
                        "reference": record["reference"],
                        "plan": json.loads(record["proposal"]),
                    }
                    break
        source = "miner"
        if candidate is None and row["baseline"]:
            candidate = {"reference": row["baseline_ref"], "plan": json.loads(row["baseline"])}
            source = "baseline"
        if candidate is None:
            data = {
                "status": "unavailable",
                "reason": "no valid timely proposal or verified baseline",
                "asset": row["asset"],
                "day": row["day"],
                "mechanism": row["mechanism"],
            }
        else:
            actions = dict(candidate["plan"])
            actions.pop("scenario", None)
            data = {
                "asset": row["asset"],
                "day": row["day"],
                "mechanism": row["mechanism"],
                "round": row["round"],
                "template": scenario["template"],
                "interval_minutes": scenario["interval_minutes"],
                "input_revision": row["revision"],
                "simulator_version": MODEL_VERSION,
                "source": source,
                "submission_ref": candidate["reference"],
                "status": "delivered",
                **actions,
            }
            if row["visibility"] == "private":
                if source == "miner":
                    data["planner"] = row["assigned"]
                elif json.loads(row["inputs"]).get("authorized_planners") != []:
                    data["fallback_reason"] = (
                        "no timely valid proposal"
                        if row["assigned"]
                        else "no eligible authorized planner available"
                    )
            if row["visibility"] == "public" and source == "miner":
                evidence = db.execute(
                    "SELECT evidence FROM submissions WHERE reference=?", (candidate["reference"],)
                ).fetchone()
                data["public_submission"] = json.loads(evidence[0])
            if scenario["template"] == "producer":
                data["policy"] = "interval-observed-generation"
        if row["selection"]:
            selection = json.loads(row["selection"])
            if row["assigned"] and row["visibility"] == "private":
                if not row["private_proposal"]:
                    private_history.record(db, row["id"], now, "missed")
                elif not row["baseline"]:
                    private_history.record(db, row["id"], now, "unrated")
            if source == "miner" and candidate:
                selected = next(
                    item for item in json.loads(row["ranking"]) if item["hotkey"] == chosen
                )
                selection.update(
                    adjusted_per_mw=selected["adjusted_per_mw"], metrics=selected["metrics"]
                )
                if "private_history" in selected:
                    selection["private_history"] = selected["private_history"]
            data["selection"] = selection
        if candidate:
            data["plan_id"] = "plan_" + digest(data)
        db.execute(
            "UPDATE jobs SET delivery=? WHERE id=? AND delivery IS NULL", (encode(data), row["id"])
        )
        event_id = "delivery_" + row["id"]
        payload = {
            k: data[k] for k in ("asset", "day", "mechanism", "plan_id", "status") if k in data
        }
        payload["event_id"] = event_id
        owner = db.execute("SELECT owner FROM assets WHERE id=?", (row["asset"],)).fetchone()[0]
        cur = db.execute(
            "INSERT INTO events(owner,event_id,payload) VALUES(?,?,?)",
            (owner, event_id, encode(payload)),
        )
        db.execute(
            "INSERT INTO outbox(subscription,sequence,next_at) SELECT id,?,? FROM webhooks WHERE owner=?",
            (cur.lastrowid, now, owner),
        )

    def advance(self):
        """Catch up from the frozen publication times, even after a process restart."""
        with self.store.connection(write=True) as db:
            now = self.now()
            for row in db.execute(
                """SELECT j.*, a.owner FROM jobs j JOIN assets a ON a.id=j.asset
                   WHERE j.ranking IS NULL AND j.commit_at<=? ORDER BY j.commit_at,j.rowid""",
                (now,),
            ).fetchall():
                self._freeze(db, row, now)
            for row in db.execute(
                "SELECT * FROM jobs WHERE delivery IS NULL AND close_at<=?", (now,)
            ).fetchall():
                self._deliver(db, row, now)
            if self.signer:
                pending = [
                    r[0]
                    for r in db.execute(
                        """SELECT DISTINCT round FROM jobs WHERE visibility='public'
                    AND seed_at<=? AND round NOT IN (SELECT round FROM customer_lists)""",
                        (now,),
                    )
                ]
            else:
                pending = []
        for round_id in pending:
            self.public_assets(round_id)

    def prepare_baseline(
        self,
        asset_id,
        day,
        mechanism,
        prices,
        *,
        source_day,
        published_at,
        reference,
        generation=None,
    ):
        """Trusted market adapter supplies the most recent complete historical input, with provenance."""

        if not reference or published_at.tzinfo is None:
            raise ValueError("historical data requires a source revision and publication timestamp")
        with self.store.connection() as db:
            row = db.execute(
                "SELECT * FROM jobs WHERE asset=? AND day=? AND mechanism=?",
                (asset_id, day, mechanism),
            ).fetchone()
        if row is None:
            raise APIError(404, "job not found")
        if (
            published_at.timestamp() > self.now()
            or published_at.timestamp() >= row["commit_at"]
            or source_day >= day
        ):
            raise ValueError("history was not available before commit")
        if self.now() >= row["close_at"]:
            raise APIError(409, "delivery is closed")
        s = json.loads(row["scenario"])
        historic = intervals(source_day, s["market"], mechanism)
        if len(prices) != len(historic):
            raise ValueError("incomplete historical day")
        if s["source"] == "private":
            proposed = private_candidate(
                s,
                aligned(s, historic[0], prices),
                aligned(s, historic[0], generation) if generation is not None else None,
            )
        else:
            proposed = baseline(
                s,
                prices,
                generation,
                historical_start=historic[0],
                timezone=MARKETS[s["market"]].timezone,
            )
        plan = project(s, proposed)
        with self.store.connection(write=True) as db:
            if self.now() >= row["close_at"]:
                raise APIError(409, "delivery is closed")
            current = db.execute(
                "SELECT baseline_ref,baseline_day,baseline_published,baseline FROM jobs WHERE id=?",
                (row["id"],),
            ).fetchone()
            encoded = encode(plan)
            if current and current["baseline_day"] is not None:
                saved = (current["baseline_day"], current["baseline_published"])
                incoming = (source_day, published_at.timestamp())
                if saved > incoming:
                    raise APIError(409, "a newer historical day or edition is already available")
                if saved == incoming and (
                    current["baseline_ref"] != reference or current["baseline"] != encoded
                ):
                    raise APIError(409, "conflicting baseline for the same historical edition")
            cur = db.execute(
                """UPDATE jobs SET baseline=?,baseline_ref=?,baseline_day=?,baseline_published=? WHERE id=?
                      AND revision=? AND delivery IS NULL""",
                (
                    encoded,
                    reference,
                    source_day,
                    published_at.timestamp(),
                    row["id"],
                    row["revision"],
                ),
            )
            if not cur.rowcount:
                raise APIError(409, "starting inputs changed during baseline preparation")
        return {"baseline_ref": reference}

    def _read_job(self, db, customer, asset_id, day, mechanism):
        asset = self._asset(db, customer, asset_id)
        r = for_market(day, json.loads(asset["spec"])["market"], mechanism)
        row = db.execute(
            "SELECT * FROM jobs WHERE asset=? AND day=? AND mechanism=?", (asset_id, day, mechanism)
        ).fetchone()
        return row, r

    def schedule(self, customer, asset_id, day, mechanism):
        self.advance()
        with self.store.connection() as db:
            row, r = self._read_job(db, customer, asset_id, day, mechanism)
        if row and row["delivery"]:
            return json.loads(row["delivery"])
        if row is None and self.now() >= r.commit_at.timestamp():
            return {"status": "unavailable", "reason": "operating state missing at commit"}
        return {"status": "pending"}

    def result(self, customer, asset_id, day, mechanism):
        self.advance()
        with self.store.connection() as db:
            row, r = self._read_job(db, customer, asset_id, day, mechanism)
        if row and row["result"]:
            return json.loads(row["result"])
        if row and row["delivery"]:
            d = json.loads(row["delivery"])
            return {"status": "pending", "plan_id": d["plan_id"]} if "plan_id" in d else d
        if not row and self.now() >= r.commit_at.timestamp():
            return {"status": "unavailable", "reason": "operating state missing at commit"}
        return {"status": "pending"}

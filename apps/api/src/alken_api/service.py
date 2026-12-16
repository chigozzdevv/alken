"""Private jobs and public delivery share one immutable plan per asset/day/mechanism."""

import hashlib
import json
import secrets
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from alken.protocol import bundle_hash, opt_in_message
from alken.rounds import ACTIVE_LOCATIONS, MARKETS, for_market, get, on
from alken.scoring import BenchmarkUnavailable, baseline, best
from alken.simulator import MODEL_VERSION, project, settle

from .store import Store, digest, encode
from .validation import asset_spec, num, operating_job


class APIError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _now():
    return datetime.now(UTC)


def _key_bytes(hotkey):
    from alken.chain.signing import public_key

    return public_key(hotkey)


class CustomerService:
    def __init__(self, path, *, clock=_now, signer=None, webhook_urls=None):
        self.store = Store(path)
        self.clock = clock
        # A signer is (owner SS58 address, callable(bytes)->signature bytes).
        self.signer = signer
        self.webhook_urls = webhook_urls or {}

    def now(self):
        value = self.clock()
        if value.tzinfo is None:
            raise ValueError("clock requires timezone")
        return value.timestamp()

    def issue_key(self, role, subject):
        """Operator-only provisioning. The raw secret is returned exactly once."""
        if role not in {"customer", "planner"} or not subject:
            raise ValueError("invalid credential")
        if role == "planner":
            _key_bytes(subject)
        token = secrets.token_urlsafe(32)
        with self.store.connection(write=True) as db:
            db.execute(
                "INSERT INTO credentials VALUES (?,?,?)",
                (hashlib.sha256(token.encode()).hexdigest(), role, subject),
            )
        return token

    def authenticate(self, token):
        if not isinstance(token, str) or not 1 <= len(token) <= 256:
            raise APIError(401, "API key required")
        with self.store.connection() as db:
            row = db.execute(
                "SELECT role,subject FROM credentials WHERE digest=?",
                (hashlib.sha256(token.encode()).hexdigest(),),
            ).fetchone()
        if row is None:
            raise APIError(401, "invalid API key")
        return tuple(row)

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
            self._asset(db, customer, asset_id)
            now = self.now()
            db.execute("UPDATE assets SET stopped=COALESCE(stopped,?) WHERE id=?", (now, asset_id))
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

    def publish_ranking(self, mechanism, market, template, rows, *, reference):
        """Called only by the operator's verified scoring pipeline. No HTTP ingestion route."""
        with self.store.connection(write=True) as db:
            self._write_rank(db, mechanism, market, template, rows, reference, self.now())

    @staticmethod
    def _write_rank(db, mechanism, market, template, rows, reference, at):
        if (
            mechanism not in {"day-ahead", "real-time"}
            or market not in ACTIVE_LOCATIONS
            or template not in {"storage", "producer", "consumer"}
            or not reference
        ):
            raise ValueError("invalid ranking group or revision")
        scores = []
        for row in rows:
            hotkey = row["hotkey"]
            _key_bytes(hotkey)
            score = num(row["score"], low=-1, high=1)
            if type(row["eligible"]) is not bool:
                raise ValueError("invalid eligibility flag")
            scores.append({"hotkey": hotkey, "score": str(score), "eligible": row["eligible"]})
        if len({r["hotkey"] for r in scores}) != len(scores):
            raise ValueError("duplicate eligible hotkey")
        scores.sort(key=lambda r: (-Decimal(r["score"]), _key_bytes(r["hotkey"])))
        data = encode(scores)
        group = (mechanism, market, template)
        last = db.execute(
            "SELECT reference,scores FROM rankings WHERE mechanism=? AND market=? AND template=? ORDER BY at DESC LIMIT 1",
            group,
        ).fetchone()
        if last and last["reference"] == reference:
            if last["scores"] != data:
                raise ValueError("conflicting ranking with same revision")
            return
        db.execute(
            """INSERT INTO rankings VALUES(?,?,?,?,?,?) ON CONFLICT(mechanism,market,template,at)
                      DO UPDATE SET scores=excluded.scores,reference=excluded.reference""",
            (*group, at, data, reference),
        )

    def publish_window(
        self, journal, registrations, *, as_of, mechanism, owner, genesis, netuid, certificates=None
    ):
        """One atomic publication from a locally verified certificate journal and chain membership."""
        ranked = journal.ranking(
            registrations,
            as_of=as_of,
            mechanism=mechanism,
            owner=owner,
            genesis=genesis,
            netuid=netuid,
            certificates=certificates,
        )
        buckets = {}
        for hotkey, groups in ranked["pairs"].items():
            for group, score in groups.items():
                buckets.setdefault(group, []).append(
                    {"hotkey": hotkey, "score": score, "eligible": hotkey in ranked["eligible"]}
                )
        evidence = {
            "genesis": genesis,
            "netuid": netuid,
            "mechanism": mechanism,
            "through_day": str(as_of),
            "owner_hotkey": owner,
            "registrations": {key: v.isoformat() for key, v in registrations.items()},
            "certificates": ranked["certificates"],
            "scores": [
                [market, kind, sorted(rows, key=lambda row: row["hotkey"])]
                for (market, kind), rows in sorted(buckets.items())
            ],
        }
        reference = "window_" + digest(evidence)
        with self.store.connection(write=True) as db:
            db.execute(
                "INSERT OR IGNORE INTO window_evidence VALUES (?,?)", (reference, encode(evidence))
            )
            at = self.now()
            markets = {
                market for r in on(as_of) if r.mechanism == mechanism for market in r.markets
            }
            for market in sorted(markets):
                kinds = (
                    ("storage", "consumer", "producer")
                    if market in {"ercot", "caiso"}
                    else ("storage", "consumer")
                )
                for kind in kinds:
                    self._write_rank(
                        db, mechanism, market, kind, buckets.get((market, kind), []), reference, at
                    )
        return {
            "reference": reference,
            "eligible_pairs": sum(item["eligible"] for rows in buckets.values() for item in rows),
        }

    def leaderboard(self):
        with self.store.connection() as db:
            rows = db.execute("""SELECT r.* FROM rankings r WHERE at=(SELECT max(at) FROM rankings
                WHERE mechanism=r.mechanism AND market=r.market AND template=r.template)
                ORDER BY mechanism,market,template""")
            return [
                {
                    "mechanism": r["mechanism"],
                    "market": r["market"],
                    "template": r["template"],
                    "scores": json.loads(r["scores"]),
                    "reference": r["reference"],
                    **(
                        {
                            "attribution": "Contains BMRS data © Elexon Limited copyright and database right 2026."
                        }
                        if r["market"] == "gb"
                        else {}
                    ),
                }
                for r in rows
            ]

    def window_evidence(self, reference):
        with self.store.connection() as db:
            row = db.execute(
                "SELECT evidence FROM window_evidence WHERE reference=?", (reference,)
            ).fetchone()
        if row is None:
            raise APIError(404, "unknown public ranking revision")
        return json.loads(row["evidence"])

    def set_available(self, hotkey, available):
        if type(available) is not bool:
            raise ValueError("available must be true or false")
        with self.store.connection(write=True) as db:
            db.execute(
                "INSERT OR REPLACE INTO planners VALUES(?,?,?)", (hotkey, self.now(), available)
            )
        return {"available": available}

    def _freeze(self, db, row):
        if row["ranking"] is not None:
            return
        s = json.loads(row["scenario"])
        cutoff = row["commit_at"]
        ranking = db.execute(
            """SELECT scores FROM rankings WHERE mechanism=? AND market=? AND
                             template=? AND at<? ORDER BY at DESC LIMIT 1""",
            (row["mechanism"], s["market"], s["template"], cutoff),
        ).fetchone()
        ranked = (
            [r for r in json.loads(ranking["scores"]) if r.get("eligible", True)] if ranking else []
        )
        assigned = None
        if row["visibility"] == "private":
            allowed = set(json.loads(row["inputs"]).get("authorized_planners", []))
            for item in ranked:
                candidate = item["hotkey"]
                if candidate in allowed:
                    choice = db.execute(
                        "SELECT available FROM planners WHERE hotkey=? AND at<? ORDER BY at DESC LIMIT 1",
                        (candidate, cutoff),
                    ).fetchone()
                    if choice and choice[0]:
                        assigned = candidate
                        break
        db.execute(
            "UPDATE jobs SET ranking=?, assigned=? WHERE id=?",
            (encode(ranked), assigned, row["id"]),
        )

    def _deliver(self, db, row, now):
        scenario = json.loads(row["scenario"])
        candidate = None
        if row["visibility"] == "private" and row["private_proposal"]:
            candidate = json.loads(row["private_proposal"])
        elif row["visibility"] == "public":
            for entry in json.loads(row["ranking"]):
                record = db.execute(
                    "SELECT proposal,reference FROM candidates WHERE job=? AND hotkey=? AND seen_at<?",
                    (row["id"], entry["hotkey"], row["close_at"]),
                ).fetchone()
                if record:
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
            if row["visibility"] == "public" and source == "miner":
                evidence = db.execute(
                    "SELECT evidence FROM submissions WHERE reference=?", (candidate["reference"],)
                ).fetchone()
                data["public_submission"] = json.loads(evidence[0])
            if scenario["template"] == "producer":
                data["policy"] = "interval-observed-generation"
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
                "SELECT * FROM jobs WHERE ranking IS NULL AND commit_at<=?", (now,)
            ).fetchall():
                self._freeze(db, row)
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

    def private_jobs(self, planner):
        self.advance()
        with self.store.connection() as db:
            rows = db.execute(
                """SELECT id,revision,scenario,close_at FROM jobs WHERE assigned=?
                AND delivery IS NULL AND close_at>? ORDER BY close_at,id""",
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
        from alken.rounds import intervals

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
        from .certificates import settlement_inputs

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
        self, asset_id, day, mechanism, prices, *, reference, generation=None, solver_seconds=90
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
        for label, status in previous.get("comparison_status", {}).copy().items():
            if status != "pending":
                continue
            try:
                if label == "hindsight":
                    plan = best(s, prices, generation, time_limit=solver_seconds)
                elif history is not None:
                    plan = baseline(s, **history, time_limit=solver_seconds)
                else:
                    plan = json.loads(row["baseline"])
            except BenchmarkUnavailable:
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
        with self.store.connection() as db:
            current = db.execute("SELECT result FROM jobs WHERE id=?", (row["id"],)).fetchone()
            return json.loads(current["result"])

    def subscribe(self, owner, url):
        if not isinstance(url, str) or url not in self.webhook_urls.get(owner, ()):
            raise APIError(
                422, "callback must be an operator-configured HTTPS endpoint for this customer"
            )
        from urllib.parse import urlsplit

        target = urlsplit(url)
        if (
            target.scheme != "https"
            or not target.hostname
            or target.username
            or target.password
            or target.fragment
        ):
            raise ValueError("invalid callback URL")
        with self.store.connection(write=True) as db:
            existing = db.execute(
                "SELECT id FROM webhooks WHERE owner=? AND url=?", (owner, url)
            ).fetchone()
            if existing:
                return {"id": existing[0]}
            sub_id = "wh_" + uuid4().hex
            secret = secrets.token_urlsafe(32)
            db.execute("INSERT INTO webhooks VALUES(?,?,?,?)", (sub_id, owner, url, secret))
            return {"id": sub_id, "signing_secret": secret}

    def events(self, owner, after=0):
        self.advance()
        with self.store.connection() as db:
            rows = db.execute(
                "SELECT sequence,payload FROM events WHERE owner=? AND sequence>? ORDER BY sequence LIMIT 100",
                (owner, after),
            )
            return [{"sequence": r[0], **json.loads(r[1])} for r in rows]

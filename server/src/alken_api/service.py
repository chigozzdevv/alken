"""Private jobs and public delivery share one immutable plan per asset/day/mechanism."""

import json
import secrets
from datetime import UTC, datetime
from uuid import uuid4

from .accounts import fingerprint
from .errors import APIError
from .store import Store
from .webhooks import approved_callbacks, callback_host
from .workflows.assets import Assets
from .workflows.delivery import Delivery
from .workflows.proposals import Proposals
from .workflows.rankings import Rankings
from .workflows.settlement import Settlement


def _now():
    return datetime.now(UTC)


class CustomerService(Assets, Delivery, Proposals, Rankings, Settlement):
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
            from alken.chain.signing import public_key

            public_key(subject)
        token = secrets.token_urlsafe(32)
        with self.store.connection(write=True) as db:
            db.execute(
                "INSERT INTO credentials VALUES (?,?,?)",
                (fingerprint(token), role, subject),
            )
        return token

    def authenticate(self, token, *, include_scope=False):
        if not isinstance(token, str) or not 1 <= len(token) <= 256:
            raise APIError(401, "API key required")
        with self.store.connection() as db:
            row = db.execute(
                """SELECT c.role,c.subject,coalesce(p.scope,'manage') AS scope
                FROM credentials c LEFT JOIN access_keys k ON c.digest=k.digest
                LEFT JOIN key_permissions p ON p.id=k.id
                WHERE c.digest=? AND (p.expires IS NULL OR p.expires>?)""",
                (fingerprint(token), self.now()),
            ).fetchone()
        if row is None:
            raise APIError(401, "invalid API key")
        return tuple(row) if include_scope else (row["role"], row["subject"])

    def subscribe(self, owner, url):
        if not isinstance(url, str) or url not in approved_callbacks(self, owner):
            raise APIError(
                422, "callback must be an operator-configured HTTPS endpoint for this customer"
            )
        with self.store.connection(write=True) as db:
            existing = db.execute(
                "SELECT id FROM webhooks WHERE owner=? AND url=?", (owner, url)
            ).fetchone()
            db.execute("DELETE FROM webhook_requests WHERE owner=? AND url=?", (owner, url))
            if existing:
                return {"id": existing[0]}
            sub_id = "wh_" + uuid4().hex
            secret = secrets.token_urlsafe(32)
            db.execute("INSERT INTO webhooks VALUES(?,?,?,?)", (sub_id, owner, url, secret))
            return {"id": sub_id, "signing_secret": secret}

    def list_webhooks(self, owner):
        approved = approved_callbacks(self, owner)
        with self.store.connection() as db:
            rows = db.execute("SELECT id,url FROM webhooks WHERE owner=? ORDER BY rowid", (owner,))
            subscriptions = [
                {
                    "id": sub_id,
                    "endpoint": callback_host(url) or "Invalid endpoint",
                    "active": url in approved,
                }
                for sub_id, url in rows
            ]
        return {"available": bool(approved), "subscriptions": subscriptions}

    def unsubscribe(self, owner, subscription_id):
        with self.store.connection(write=True) as db:
            args = (owner, subscription_id)
            if not db.execute("SELECT 1 FROM webhooks WHERE owner=? AND id=?", args).fetchone():
                raise APIError(404, "webhook not found")
            db.execute("DELETE FROM outbox WHERE subscription=?", (subscription_id,))
            db.execute("DELETE FROM webhooks WHERE owner=? AND id=?", args)
        return {"removed": True}

    def recent_events(self, owner, before=None):
        if before is not None and (type(before) is not int or not 0 < before < 2**63):
            raise APIError(400, "invalid event cursor")
        self.advance()
        with self.store.connection() as db:
            rows = db.execute(
                """SELECT e.sequence,j.day,j.mechanism,e.payload,a.spec,j.id
                   FROM events e JOIN jobs j ON j.id=substr(e.event_id,length('delivery_')+1)
                   JOIN assets a ON a.id=j.asset AND a.owner=e.owner
                   WHERE e.owner=? AND e.event_id GLOB 'delivery_*'
                     AND (? IS NULL OR e.sequence<?)
                   ORDER BY e.sequence DESC LIMIT 21""",
                (owner, before, before),
            ).fetchall()
        items = [
            {
                "sequence": sequence,
                "day": day,
                "mechanism": mechanism,
                "status": json.loads(payload)["status"],
                "asset_name": json.loads(spec).get("name") or "Unnamed asset",
                "job": job,
            }
            for sequence, day, mechanism, payload, spec, job in rows[:20]
        ]
        return {"items": items, "more": len(rows) > 20}

    def events(self, owner, after=0):
        self.advance()
        with self.store.connection() as db:
            rows = db.execute(
                "SELECT sequence,payload FROM events WHERE owner=? AND sequence>? ORDER BY sequence LIMIT 100",
                (owner, after),
            )
            return [{"sequence": r[0], **json.loads(r[1])} for r in rows]

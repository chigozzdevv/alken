"""Private jobs and public delivery share one immutable plan per asset/day/mechanism."""

import hashlib
import json
import secrets
from datetime import UTC, datetime
from uuid import uuid4

from .errors import APIError
from .store import Store
from .workflows.assets import Assets
from .workflows.delivery import Delivery
from .workflows.proposals import Proposals
from .workflows.rankings import Rankings
from .workflows.settlement import Settlement


def _now():
    return datetime.now(UTC)


def _key_bytes(hotkey):
    from alken.chain.signing import public_key

    return public_key(hotkey)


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

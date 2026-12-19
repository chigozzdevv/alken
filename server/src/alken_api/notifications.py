"""Verified, per-membership email subscriptions to schedule delivery events."""

import json
import logging
import re
import secrets

from . import accounts, reset_mail
from .errors import APIError
from .validation import fields


def _status(db, actor, now):
    row = db.execute(
        "SELECT expires FROM email_subscriptions WHERE org=? AND user=?",
        (actor["org"], actor["user"]),
    ).fetchone()
    if row is None:
        return "off"
    if row["expires"] is None:
        return "on"
    return "pending" if row["expires"] > now else "off"


def state(service, token, available):
    with service.store.connection() as db:
        now = service.now()
        actor = accounts.session(db, token, now)
        return {"status": _status(db, actor, now), "available": available}


def configure(service, token, data, address, available):
    fields(data, {"enabled"})
    enabled = data["enabled"]
    if not isinstance(enabled, bool):
        raise TypeError("enabled must be a boolean")
    if enabled:
        with service.store.connection() as db:
            actor = accounts.session(db, token, service.now())
            if _status(db, actor, service.now()) == "on":
                return {"status": "on", "available": available}
        if not available:
            raise APIError(503, "Email notifications are temporarily unavailable.")
        accounts._limit(service, address, actor["email"], bucket="subscribe", maximum=3)
    with service.store.connection(write=True) as db:
        now = service.now()
        actor = accounts.session(db, token, now)
        key = actor["org"], actor["user"]
        if enabled and _status(db, actor, now) == "on":
            return {"status": "on", "available": available}
        db.execute("DELETE FROM email_subscriptions WHERE org=? AND user=?", key)
        if enabled:
            row = db.execute(
                "INSERT INTO email_subscriptions(org,user,expires) VALUES(?,?,?)",
                (*key, now + 1800),
            )
            db.execute(
                "INSERT INTO email_outbox(subscription,next_at) VALUES(?,?)", (row.lastrowid, now)
            )
        return {"status": "pending" if enabled else "off", "available": available}


def confirm(service, data, address):
    fields(data, {"token"})
    token = data["token"]
    invalid = "This confirmation link is invalid or has expired."
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise APIError(400, invalid)
    digest = accounts.fingerprint("notify/" + token)
    accounts._limit(service, address, digest, bucket="confirm")
    with service.store.connection(write=True) as db:
        row = db.execute(
            """UPDATE email_subscriptions SET expires=NULL,digest=NULL
            WHERE digest=? AND expires>? RETURNING id""",
            (digest, service.now()),
        ).fetchone()
        if row is None:
            raise APIError(400, invalid)
        db.execute(
            "DELETE FROM email_outbox WHERE subscription=? AND sequence IS NULL", (row["id"],)
        )
    return {"ok": True}


def send_next(service, sender):
    with service.store.connection(write=True) as db:
        now = service.now()
        db.execute("DELETE FROM email_subscriptions WHERE expires<=?", (now,))
        item = db.execute(
            """SELECT q.*,u.email,s.user,s.org,e.event_id,e.payload FROM email_outbox q
            JOIN email_subscriptions s ON s.id=q.subscription
            JOIN users u ON u.id=s.user
            LEFT JOIN events e ON e.sequence=q.sequence AND e.owner=s.org
            WHERE q.next_at<=? ORDER BY q.next_at,q.rowid LIMIT 1""",
            (now,),
        ).fetchone()
        if item is None:
            return False
        token = None
        if item["sequence"] is None:
            kind = "confirm"
            token = secrets.token_urlsafe(32)
            db.execute(
                "UPDATE email_subscriptions SET digest=? WHERE id=?",
                (accounts.fingerprint("notify/" + token), item["subscription"]),
            )
        else:
            kind = json.loads(item["payload"])["status"]
            token = (item["event_id"].removeprefix("delivery_"), item["org"])
        # Lease the message before releasing the writer for network I/O.
        db.execute(
            "UPDATE email_outbox SET next_at=?,attempts=attempts+1 WHERE id=?",
            (now + 300, item["id"]),
        )
    try:
        sender(item["email"], token, kind=kind, message_id=item["id"])
    except reset_mail.DELIVERY_ERRORS:
        logging.getLogger(__name__).warning("Schedule notification email delivery failed")
        with service.store.connection(write=True) as db:
            if kind == "confirm":
                db.execute(
                    "UPDATE email_subscriptions SET digest=NULL WHERE digest=?",
                    (accounts.fingerprint("notify/" + token),),
                )
            if item["attempts"] < 4:
                retry = service.now() + 30 * 2 ** item["attempts"]
                db.execute("UPDATE email_outbox SET next_at=? WHERE id=?", (retry, item["id"]))
            elif kind == "confirm":
                db.execute(
                    "DELETE FROM email_subscriptions WHERE id=? AND expires IS NOT NULL",
                    (item["subscription"],),
                )
            else:
                _finish(db, item, "failed")
        return False
    with service.store.connection(write=True) as db:
        _finish(db, item, "accepted")
    return True


def _finish(db, item, status):
    removed = db.execute("DELETE FROM email_outbox WHERE id=?", (item["id"],))
    if removed.rowcount and item["sequence"] is not None:
        db.execute(
            "INSERT OR REPLACE INTO email_receipts VALUES(?,?,?,?)",
            (item["org"], item["user"], item["sequence"], status),
        )


def annotate(service, actor, items):
    if not items:
        return
    with service.store.connection() as db:
        for item in items:
            key = (actor["org"], actor["user"], item["sequence"])
            email = db.execute(
                """SELECT status FROM email_receipts WHERE org=? AND user=? AND sequence=?
                UNION ALL SELECT CASE WHEN attempts=0 THEN 'queued' ELSE 'retrying' END
                FROM email_outbox q JOIN email_subscriptions s ON s.id=q.subscription
                WHERE s.org=? AND s.user=? AND q.sequence=?""",
                key + key,
            ).fetchone()
            if email:
                item["email"] = email[0]
            if actor["role"] != "viewer":
                hooks = db.execute(
                    """SELECT min(sent),max(CASE WHEN sent=0 THEN attempts ELSE 0 END) FROM outbox o
                    JOIN webhooks w ON w.id=o.subscription WHERE w.owner=? AND o.sequence=?""",
                    (actor["org"], item["sequence"]),
                ).fetchone()
                if hooks[0] is not None:
                    item["webhook"] = (
                        "accepted" if hooks[0] else "retrying" if hooks[1] else "queued"
                    )

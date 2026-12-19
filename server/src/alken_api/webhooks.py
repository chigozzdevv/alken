"""Authenticated, durable at-least-once delivery to tenant-specific provisioned receivers."""

import hashlib
import hmac
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .errors import APIError


def callback_host(url):
    if not isinstance(url, str) or any(
        c.isspace() or c in "\\#" or not c.isprintable() for c in url
    ):
        return None
    try:
        target = urlsplit(url)
        if (
            target.scheme != "https"
            or target.username is not None
            or target.port == 0
            or "%" in target.netloc
        ):
            return None
        return target.hostname
    except ValueError:
        return None


def approved_callbacks(service, owner):
    urls = service.webhook_urls.get(owner, ())
    if not isinstance(urls, (list, tuple, set, frozenset)):
        return {}
    return {url: host for url in urls if (host := callback_host(url))}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def post(url, body, headers):
    request = Request(url, data=body, headers=headers, method="POST")
    with build_opener(NoRedirect()).open(request, timeout=5) as response:
        return 200 <= response.status < 300


def send_next(service, sender=post):
    now = service.now()
    # Claim the event first so a slow receiver does not lock the database.
    with service.store.connection(write=True) as db:
        item = db.execute(
            """SELECT o.*,w.owner,w.url,w.secret,e.payload,e.event_id FROM outbox o
                JOIN webhooks w ON w.id=o.subscription JOIN events e ON e.sequence=o.sequence
                WHERE o.sent=0 AND o.next_at<=? ORDER BY o.sequence,o.subscription LIMIT 1""",
            (now,),
        ).fetchone()
        if item is None:
            return False
        key = (item["subscription"], item["sequence"])
        db.execute(
            "UPDATE outbox SET attempts=attempts+1,next_at=? WHERE subscription=? AND sequence=?",
            (now + 30, *key),
        )
    if item["url"] not in approved_callbacks(service, item["owner"]):
        # Configuration may have revoked permission after the outbox entry was created.
        return True
    payload = item["payload"].encode()
    stamp = str(int(now))
    signature = hmac.new(
        item["secret"].encode(), stamp.encode() + b"." + payload, hashlib.sha256
    ).hexdigest()
    headers = {
        "Content-Type": "application/json",
        "X-Alken-Event": item["event_id"],
        "X-Alken-Timestamp": stamp,
        "X-Alken-Signature": signature,
    }
    try:
        sent = sender(item["url"], payload, headers)
    except OSError:
        sent = False
    with service.store.connection(write=True) as db:
        delay = min(3600, 2 ** min(12, item["attempts"] + 1))
        db.execute(
            "UPDATE outbox SET sent=?,next_at=? WHERE subscription=? AND sequence=? AND sent=0",
            (int(bool(sent)), service.now() + delay, *key),
        )
    return True


def approval(service, owner, method, body):
    with service.store.connection(write=method != "GET") as db:
        if method == "POST":
            url = body.get("url")
            if not callback_host(url) or len(url) > 1024 or "?" in url:
                raise APIError(422, "Use an HTTPS endpoint without passwords or query parameters.")
            if url in approved_callbacks(service, owner):
                raise APIError(409, "This address is already approved. Register your webhook.")
            db.execute(
                "INSERT OR REPLACE INTO webhook_requests VALUES(?,?,?)",
                (owner, url, service.now()),
            )
        elif method == "DELETE":
            db.execute("DELETE FROM webhook_requests WHERE owner=?", (owner,))
        elif method != "GET":
            raise APIError(405, "Method not allowed.")
        row = db.execute("SELECT url FROM webhook_requests WHERE owner=?", (owner,)).fetchone()
    if not row:
        return 200, {"status": "none"}
    approved = row[0] in approved_callbacks(service, owner)
    return 200, {"status": "approved" if approved else "pending", "host": callback_host(row[0])}

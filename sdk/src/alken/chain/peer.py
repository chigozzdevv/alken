"""btauth/1 transport for public reveal delivery and recovery."""

import json
import sqlite3
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from bittensor import http_auth

from .evidence import Pending, encode


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Nonces:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS nonces (sender TEXT, nonce INTEGER, PRIMARY KEY(sender,nonce))"
            )

    def check_and_store(self, hotkey_ss58, nonce_ns):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM nonces WHERE nonce<?", (time.time_ns() - 120_000_000_000,))
            cursor = db.execute(
                "INSERT OR IGNORE INTO nonces VALUES (?,?)", (hotkey_ss58, nonce_ns)
            )
            return cursor.rowcount == 1


def handler(signer, dispatch, store, peer_scheme=1):
    nonces = Nonces(store.path)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self._dispatch()

        def do_POST(self):
            self._dispatch()

        def _dispatch(self):
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 <= size <= 8_000_000 or self.headers.get("Transfer-Encoding"):
                    raise ValueError("invalid or oversized request")
                body = self.rfile.read(size)
                caller = http_auth.verify(
                    self.headers,
                    body,
                    method=self.command,
                    path=self.path,
                    self_hotkey_ss58=signer.ss58_address,
                    expected_crypto_type=peer_scheme,
                    nonce_store=nonces,
                )
            except (ValueError, http_auth.AuthError):
                self.send_error(401)
                return
            try:
                obj = dispatch(
                    self.command, self.path, json.loads(body) if body else None, caller.hotkey_ss58
                )
                status = 200
            except Pending as error:
                status, obj = 409, str(error)
            except LookupError:
                status, obj = 404, "unknown resource"
            except (ValueError, TypeError):
                status, obj = 400, "invalid request"
            payload = encode({"nonce": caller.nonce_ns, "status": status, "result": obj})
            headers = http_auth.sign(
                signer,
                method="RESPONSE",
                path=self.path,
                body=payload,
                receiver_ss58=caller.hotkey_ss58,
            )
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(payload)

    return Handler


def serve(bind, port, signer, dispatch, store):
    with ThreadingHTTPServer((bind, port), handler(signer, dispatch, store)) as server:
        server.serve_forever()


def request(endpoint, path, signer, recipient, *, body=None, peer_scheme=1):
    parts = urlsplit(endpoint)
    if parts.scheme != "https" and not (
        parts.scheme == "http" and parts.hostname in ("127.0.0.1", "::1", "localhost")
    ):
        raise ValueError("non-local peer endpoints require HTTPS")
    if (
        parts.query
        or parts.fragment
        or parts.path not in ("", "/")
        or parts.username
        or parts.password
    ):
        raise ValueError("supply a peer origin")
    method = "POST" if body is not None else "GET"
    raw = encode(body) if body is not None else b""
    headers = http_auth.sign(signer, method=method, path=path, body=raw, receiver_ss58=recipient)
    req = Request(
        endpoint.rstrip("/") + path,
        data=raw if method == "POST" else None,
        method=method,
        headers={**headers, "Content-Type": "application/json"},
    )
    from urllib.error import HTTPError

    try:
        response = build_opener(NoRedirect()).open(req, timeout=15)
    except HTTPError as error:
        response = error
    with response:
        payload = response.read(8_000_001)
        if len(payload) > 8_000_000:
            raise ValueError("oversized response")
        caller = http_auth.verify(
            response.headers,
            payload,
            method="RESPONSE",
            path=path,
            self_hotkey_ss58=signer.ss58_address,
            expected_crypto_type=peer_scheme,
        )
        result = json.loads(payload)
        if (
            caller.hotkey_ss58 != recipient
            or result["nonce"] != int(headers[http_auth.HEADER_NONCE])
            or result["status"] != response.status
        ):
            raise ValueError("response does not match request or peer")
        if response.status != 200:
            raise Pending(str(result["result"]))
        return result["result"]

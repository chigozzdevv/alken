"""Shared operator inputs and single-writer protection."""

import json
import sqlite3
from contextlib import closing, contextmanager
from urllib.parse import urlsplit
from urllib.request import build_opener

from .evidence import Pending
from .peer import NoRedirect
from .signing import public_key


def origin(url):
    parts = urlsplit(url)
    loopback = parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1", "::1"}
    if (
        not (parts.scheme == "https" or loopback)
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
        or parts.path not in {"", "/"}
    ):
        raise ValueError("use an HTTPS origin or a loopback HTTP origin")
    return url.rstrip("/")


def validators(config):
    if not isinstance(config, dict) or not config:
        raise ValueError("configure at least one validator hotkey and origin")
    peers = {}
    for hotkey, address in config.items():
        public_key(hotkey)
        peers[hotkey] = origin(address)
    return peers


def fetch_registry(endpoint, round_id):
    with build_opener(NoRedirect()).open(f"{endpoint}/v1/customers/{round_id}", timeout=10) as res:
        body = res.read(8_000_001)
    if len(body) > 8_000_000:
        raise ValueError("oversized public customer list")
    return json.loads(body)


@contextmanager
def run_lock(state_path):
    # A separate SQLite lock releases on exit without blocking evidence writes.
    with closing(sqlite3.connect(str(state_path) + ".runner-lock", timeout=0)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                raise Pending("another worker owns this state file") from exc
            raise
        yield

"""Verified public commitments, receipt anchors and immutable recovery data."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from alken.protocol import bundle_hash, canonical

from .signing import public_key, quorum, sign


class Pending(Exception):
    """The node must recover canonical data before making a decision."""


encode = canonical


def digest(obj) -> str:
    return hashlib.sha256(encode(obj)).hexdigest()


def hash32(s) -> bool:
    return isinstance(s, str) and len(s) == 64 and all(c in "0123456789abcdef" for c in s)


@dataclass(frozen=True)
class RoundContext:
    genesis: str
    netuid: int
    seed: str
    rounds: tuple[str, ...]
    commit_at: float
    reveal_at: float
    permits: tuple[str, ...]
    miners: tuple[str, ...]
    tempo: int = 360
    signature_scheme: int | None = None

    def __post_init__(self):
        if not hash32(self.genesis) or not hash32(self.seed):
            raise ValueError("expected chain and seed block hashes")
        if not self.rounds or self.rounds != tuple(sorted(set(self.rounds))):
            raise ValueError("expected sorted distinct round IDs")
        if not self.permits or len(self.permits) != len(set(self.permits)):
            raise ValueError("expected distinct seed-block validator permits")
        if self.tempo < 2 or self.reveal_at <= self.commit_at or self.netuid < 0:
            raise ValueError("invalid round timing or netuid")
        for key in (*self.permits, *self.miners):
            public_key(key)


@dataclass(frozen=True, order=True)
class Event:
    """One successful extrinsic observed in a finalized block."""

    height: int
    index: int
    time: float
    signer: str
    kind: str
    data: dict

    @property
    def ref(self):
        return [self.height, self.index]


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Salts and unreleased plans live here. Create the file with owner-only permissions.
        os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS objects(hash TEXT PRIMARY KEY, payload BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS choices(scope TEXT PRIMARY KEY, payload BLOB NOT NULL);
            """)

    def put(self, obj) -> str:
        data = encode(obj)
        key = hashlib.sha256(data).hexdigest()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR IGNORE INTO objects VALUES (?,?)", (key, data))
        return key

    def get(self, key: str):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT payload FROM objects WHERE hash=?", (key,)).fetchone()
        if row is None:
            raise Pending("content unavailable: " + key)
        if hashlib.sha256(row[0]).hexdigest() != key:
            raise Pending("stored content does not match digest: " + key)
        return json.loads(row[0])

    def bind(self, scope, obj):
        """First write wins atomically, including after process restart."""
        data = encode(obj)
        key = digest(scope)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR IGNORE INTO choices VALUES (?,?)", (key, data))
            (stored,) = db.execute("SELECT payload FROM choices WHERE scope=?", (key,)).fetchone()
        if stored != data:
            raise ValueError("conflicting value already persisted in this scope")
        return obj

    def choice(self, scope):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT payload FROM choices WHERE scope=?", (digest(scope),)
            ).fetchone()
        return json.loads(row[0]) if row else None


def last_commitments(ctx, events):
    result = {}
    for e in sorted(events, key=lambda e: (e.height, e.index)):
        if e.kind != "commit" or e.time >= ctx.commit_at or e.signer not in ctx.miners:
            continue
        if e.data.get("netuid") != ctx.netuid or e.data.get("rounds") != list(ctx.rounds):
            continue
        hashes = e.data.get("hashes")
        if not isinstance(hashes, list) or len(hashes) != len(ctx.rounds):
            hashes = [None] * len(ctx.rounds)
        # A later malformed commitment replaces an earlier record.
        for r, h in zip(ctx.rounds, hashes):
            result[e.signer, r] = h if hash32(h) else None
    return result


def verify_reveal(ctx, commitments, reveal):
    if not isinstance(reveal, dict) or set(reveal) != {"hotkey", "round", "bundle", "salt"}:
        raise ValueError("unexpected reveal shape")
    key, r, bundle, salt = (reveal[k] for k in ("hotkey", "round", "bundle", "salt"))
    if not isinstance(bundle, dict) or bundle.get("round") != r or bundle.get("hotkey") != key:
        raise ValueError("bundle identity mismatch")
    if not hash32(salt) or r not in ctx.rounds or not isinstance(key, str):
        raise ValueError("invalid salt, round or key")
    if bundle_hash(bundle, bytes.fromhex(salt)).hex() != commitments.get((key, r)):
        raise ValueError("no matching timely commitment")


def leaf(ctx, reveal) -> str:
    payload = [ctx.genesis, ctx.netuid, reveal["round"], reveal["hotkey"], digest(reveal)]
    return hashlib.sha256(b"\x00" + encode(payload)).hexdigest()


def _parent(left, right):
    return hashlib.sha256(b"\x01" + bytes.fromhex(left) + bytes.fromhex(right)).hexdigest()


def tree(leaves):
    current = sorted(set(leaves))
    if not current:
        return [[hashlib.sha256(b"\x00").hexdigest()]]
    levels = [current]
    while len(current) > 1:
        current = [
            _parent(current[i], current[min(i + 1, len(current) - 1)])
            for i in range(0, len(current), 2)
        ]
        levels.append(current)
    return levels


def merkle_proof(leaves, target):
    levels = tree(leaves)
    position = levels[0].index(target)
    result = []
    for level in levels[:-1]:
        sibling = min(position ^ 1, len(level) - 1)
        result.append([position % 2, level[sibling]])
        position //= 2
    return result


def check_proof(target, proof, root):
    if not hash32(target) or not hash32(root):
        return False
    if not isinstance(proof, (list, tuple)):
        return False
    for item in proof:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            return False
        side, other = item
        if type(side) is not int or side not in (0, 1) or not hash32(other):
            return False
        target = _parent(other, target) if side else _parent(target, other)
    return target == root


def prepare_batch(ctx, events, store, reveals, round_ids=None):
    round_ids = list(ctx.rounds if round_ids is None else round_ids)
    if (
        not round_ids
        or round_ids != sorted(set(round_ids))
        or not set(round_ids) <= set(ctx.rounds)
    ):
        raise ValueError("invalid receipt round IDs")
    commitments = last_commitments(ctx, events)
    index = {}
    for r in reveals:
        verify_reveal(ctx, commitments, r)
        if r["round"] not in round_ids:
            raise ValueError("reveal outside this batch")
        index[leaf(ctx, r)] = store.put(r)
    root = tree(index)[-1][0]
    header = ["alken/receipts/1", ctx.genesis, ctx.netuid, ctx.seed, round_ids, len(index), root]
    # A content-addressed index can be retrieved by signed header, even though
    # only the Merkle root needs to fit on chain.
    store.bind(["batch", digest(header)], index)
    return header


def sign_batch(ctx, events, store, reveals, key, round_ids=None):
    if key.ss58_address not in ctx.permits or ctx.signature_scheme not in (None, key.crypto_type):
        raise ValueError("signer lacked a permit at the seed block")
    header = prepare_batch(ctx, events, store, reveals, round_ids)
    return header, sign(key, encode(header))


def eligible_batches(ctx, events, round_id, observer_at=None):
    if round_id is None:
        if len(ctx.rounds) != 1:
            raise ValueError("select a round when deadlines are shared")
        (round_id,) = ctx.rounds
    if round_id not in ctx.rounds:
        raise ValueError("round does not belong to this deadline")
    for event in sorted(events, key=lambda e: (e.height, e.index)):
        if event.kind != "receipt" or not ctx.commit_at <= event.time < ctx.reveal_at:
            continue
        if observer_at is not None and event.time > observer_at:
            continue
        h = event.data.get("header")
        if (
            not isinstance(h, list)
            or len(h) != 7
            or h[:4] != ["alken/receipts/1", ctx.genesis, ctx.netuid, ctx.seed]
        ):
            continue
        rounds, count, root = h[4:]
        if not isinstance(rounds, list) or not all(isinstance(s, str) for s in rounds):
            continue
        if (
            rounds != sorted(set(rounds))
            or not set(rounds) <= set(ctx.rounds)
            or round_id not in rounds
        ):
            continue
        if (
            type(count) is not int
            or count < 0
            or not hash32(root)
            or not quorum(
                ctx.permits, encode(h), event.data.get("signatures"), ctx.signature_scheme
            )
        ):
            continue
        if count == 0 and root != tree([])[-1][0]:
            continue
        yield event


def verify_receipt_batches(ctx, events, store, round_id=None, observer_at=None):
    if round_id is None and len(ctx.rounds) == 1:
        (round_id,) = ctx.rounds
    commits = last_commitments(ctx, events)
    accepted, refs = {}, []
    for event in eligible_batches(ctx, events, round_id, observer_at):
        h = event.data["header"]
        rounds, count, root = h[4:]
        index = store.choice(["batch", digest(h)])
        if index is None and count == 0:
            index = {}
        if index is None or len(index) != count or tree(index)[-1][0] != root:
            raise Pending(f"recover signed receipt batch {digest(h)} from one of its signers")
        for leaf_hash, reveal_hash in index.items():
            r = store.get(reveal_hash)
            if r.get("round") not in rounds or leaf(ctx, r) != leaf_hash:
                raise ValueError("receipt index includes mismatched reveal")
            verify_reveal(ctx, commits, r)
            if r["round"] == round_id:
                accepted[r["hotkey"]] = r
        refs.append(event.ref)
    return accepted, refs

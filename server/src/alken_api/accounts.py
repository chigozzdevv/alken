"""Organization membership, revocable bearer sessions and customer API keys."""

import hashlib
import hmac
import re
import secrets
import sqlite3
from datetime import UTC, datetime
from threading import BoundedSemaphore
from uuid import uuid4

from .errors import APIError
from .validation import fields

SCHEMA = """
CREATE TABLE IF NOT EXISTS organizations(id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users(
    id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, salt BLOB NOT NULL, password BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS recovery_codes(
    user TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, digest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS members(
    org TEXT REFERENCES organizations(id), user TEXT REFERENCES users(id),
    role TEXT NOT NULL CHECK(role IN ('owner','editor','viewer')), PRIMARY KEY(org,user)
);
CREATE TABLE IF NOT EXISTS sessions(
    digest TEXT PRIMARY KEY, org TEXT NOT NULL, user TEXT NOT NULL, expires REAL NOT NULL,
    FOREIGN KEY(org,user) REFERENCES members(org,user) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS session_expiry ON sessions(expires);
CREATE TABLE IF NOT EXISTS invitations(
    id TEXT PRIMARY KEY, digest TEXT UNIQUE NOT NULL, org TEXT REFERENCES organizations(id),
    role TEXT NOT NULL, expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS access_keys(
    id TEXT PRIMARY KEY, digest TEXT UNIQUE REFERENCES credentials(digest) ON DELETE CASCADE,
    org TEXT REFERENCES organizations(id), name TEXT NOT NULL, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_limits(
    bucket TEXT PRIMARY KEY, attempts INTEGER NOT NULL, until REAL NOT NULL
);
"""
_hash_slots = BoundedSemaphore(2)


def fingerprint(token):
    if not isinstance(token, str) or not 1 <= len(token) <= 256:
        raise APIError(401, "credential required")
    return hashlib.sha256(token.encode()).hexdigest()


def label(name):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100 or not name.isprintable():
        raise ValueError("invalid name")
    return name.strip()


def _hash(password, salt):
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        raise ValueError("password must be 12 to 256 characters")
    if not _hash_slots.acquire(blocking=False):
        raise APIError(429, "retry authentication later")
    try:
        return hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=3, maxmem=64 * 1024**2)
    finally:
        _hash_slots.release()


def _new_session(db, user, org, now, *, expires=None):
    token = "session_" + secrets.token_urlsafe(32)
    if expires is None:
        expires = now + 43200
        db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
    db.execute("INSERT INTO sessions VALUES(?,?,?,?)", (fingerprint(token), org, user, expires))
    return {"token": token, "organization": org, "expires_at": datetime.fromtimestamp(expires, UTC)}


def _limit(service, address, email, *, bucket="email"):
    now = service.now()
    with service.store.connection(write=True) as db:
        db.execute("DELETE FROM auth_limits WHERE until<=?", (now,))
        for value, maximum in (("ip/" + address, 60), (bucket + "/" + email, 10)):
            row = db.execute(
                """INSERT INTO auth_limits VALUES(?,1,?)
                ON CONFLICT(bucket) DO UPDATE SET attempts=attempts+1 RETURNING attempts""",
                (fingerprint(value), now + 300),
            ).fetchone()
            if row[0] > maximum:
                raise APIError(429, "too many attempts, try again later")


def _email(email):
    if (
        not isinstance(email, str)
        or len(email) > 240
        or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email)
    ):
        raise ValueError("valid email required")
    return email.casefold()


def _derive_password(service, email, password):
    with service.store.connection() as db:
        row = db.execute("SELECT salt FROM users WHERE email=?", (email,)).fetchone()
    return _hash(password, row["salt"] if row else bytes(16))


def _verified_user(db, email, derived, status=401):
    # A reset may have committed while scrypt was running outside the write transaction.
    row = db.execute("SELECT id,password FROM users WHERE email=?", (email,)).fetchone()
    if not row or not hmac.compare_digest(row["password"], derived):
        raise APIError(status, "invalid credentials")
    return row["id"]


def _issue_code(db, user):
    secret = secrets.token_hex(20)
    db.execute(
        """INSERT INTO recovery_codes VALUES(?,?)
        ON CONFLICT(user) DO UPDATE SET digest=excluded.digest""",
        (user, fingerprint("recovery/" + secret)),
    )
    return {"recovery_code": "-".join(secret[i : i + 8] for i in range(0, len(secret), 8))}


def replace_code(service, token, data, address):
    fields(data, {"password"})
    with service.store.connection() as db:
        email = session(db, token, service.now())["email"]
    _limit(service, address, email)
    derived = _derive_password(service, email, data["password"])
    with service.store.connection(write=True) as db:
        actor = session(db, token, service.now())
        user = _verified_user(db, actor["email"], derived, status=403)
        return _issue_code(db, user)


def reset_password(service, data, address):
    fields(data, {"email", "code", "password"})
    email = _email(data["email"])
    _limit(service, address, email, bucket="reset")
    code = data["code"]
    if not isinstance(code, str) or len(code) > 100:
        raise APIError(401, "Invalid email or recovery code.")
    digest = fingerprint("recovery/" + code.strip().replace("-", "").lower())
    salt = secrets.token_bytes(16)
    derived = _hash(data["password"], salt)
    with service.store.connection(write=True) as db:
        row = db.execute(
            """DELETE FROM recovery_codes
            WHERE user=(SELECT id FROM users WHERE email=?) AND digest=? RETURNING user""",
            (email, digest),
        ).fetchone()
        if not row:
            raise APIError(401, "Invalid email or recovery code.")
        user = row["user"]
        db.execute("UPDATE users SET salt=?,password=? WHERE id=?", (salt, derived, user))
        db.execute("DELETE FROM sessions WHERE user=?", (user,))
        return _issue_code(db, user)


def authenticate(service, action, data, address):
    fields(data, {"email", "password"}, {"organization"})
    email = _email(data["email"])
    _limit(service, address, email)
    if action == "signup":
        name = label(data.get("organization"))
        salt = secrets.token_bytes(16)
        derived = _hash(data["password"], salt)
        user, org = "usr_" + uuid4().hex, "org_" + uuid4().hex
        with service.store.connection(write=True) as db:
            try:
                db.execute("INSERT INTO users VALUES(?,?,?,?)", (user, email, salt, derived))
            except sqlite3.IntegrityError as exc:
                raise APIError(409, "account already exists") from exc
            db.execute("INSERT INTO organizations VALUES(?,?)", (org, name))
            db.execute("INSERT INTO members VALUES(?,?,'owner')", (org, user))
            return _new_session(db, user, org, service.now()) | _issue_code(db, user)
    derived = _derive_password(service, email, data["password"])
    org = data.get("organization")
    if org is not None:
        org = label(org)
    with service.store.connection(write=True) as db:
        user = _verified_user(db, email, derived)
        selected = db.execute(
            """SELECT org FROM members WHERE user=? AND (? IS NULL OR org=?)
            ORDER BY role='owner' DESC,org LIMIT 1""",
            (user, org, org),
        ).fetchone()
        if not selected:
            raise APIError(403, "organization unavailable")
        return _new_session(db, user, selected["org"], service.now())


def session(db, token, now):
    row = db.execute(
        """SELECT s.user,s.org,m.role,u.email,o.name FROM sessions s
        JOIN members m ON m.org=s.org AND m.user=s.user JOIN users u ON s.user=u.id
        JOIN organizations o ON o.id=s.org WHERE s.digest=? AND s.expires>?""",
        (fingerprint(token), now),
    ).fetchone()
    if not row:
        raise APIError(401, "invalid or expired session")
    return dict(row)


def _invite(db, org, data, now):
    fields(data, {"role"})
    if data["role"] not in ("viewer", "editor"):
        raise ValueError("invite an editor or viewer")
    token = secrets.token_urlsafe(32)
    ident = "inv_" + uuid4().hex
    expires = now + 86400
    db.execute(
        "INSERT INTO invitations VALUES(?,?,?,?,?)",
        (ident, fingerprint(token), org, data["role"], expires),
    )
    return {"id": ident, "token": token, "expires_at": datetime.fromtimestamp(expires, UTC)}


def _accept(db, user, data, now):
    fields(data, {"token"})
    invite = db.execute(
        "DELETE FROM invitations WHERE digest=? AND expires>? RETURNING org,role",
        (fingerprint(data["token"]), now),
    ).fetchone()
    if not invite:
        raise APIError(404, "invitation unavailable")
    try:
        db.execute("INSERT INTO members VALUES(?,?,?)", (invite["org"], user, invite["role"]))
    except sqlite3.IntegrityError as exc:
        raise APIError(409, "already a member") from exc
    return _new_session(db, user, invite["org"], now)


def _rows(db, sql, key):
    return [dict(r) for r in db.execute(sql, (key,))]


def manage(service, token, method, path, data):
    with service.store.connection(write=method != "GET") as db:
        now = service.now()
        actor = session(db, token, now)
        org, user = actor["org"], actor["user"]
        if method == "GET" and path == ["auth", "session"]:
            actor["organizations"] = _rows(
                db,
                """SELECT org,name,role FROM members JOIN organizations ON id=org
                WHERE user=? ORDER BY name COLLATE NOCASE,org""",
                user,
            )
            return 200, actor
        if method == "POST" and path == ["auth", "switch"]:
            fields(data, {"organization"})
            target = label(data["organization"])
            membership = db.execute(
                "SELECT 1 FROM members WHERE user=? AND org=?", (user, target)
            ).fetchone()
            if not membership:
                raise APIError(403, "organization unavailable")
            previous = db.execute(
                "DELETE FROM sessions WHERE digest=? RETURNING expires", (fingerprint(token),)
            ).fetchone()
            return 200, _new_session(db, user, target, now, expires=previous["expires"])
        if method == "POST" and path == ["auth", "logout"]:
            db.execute("DELETE FROM sessions WHERE digest=?", (fingerprint(token),))
            return 200, {"signed_out": True}
        if method == "POST" and path == ["team", "accept"]:
            return 200, _accept(db, user, data, now)
        if method == "GET" and path == ["team"]:
            return 200, _rows(
                db, "SELECT user,email,role FROM members JOIN users ON user=id WHERE org=?", org
            )
        if actor["role"] != "owner":
            raise APIError(403, "owner session required")
        if method == "PUT" and path == ["organization"]:
            fields(data, {"name"})
            name = label(data["name"])
            db.execute("UPDATE organizations SET name=? WHERE id=?", (name, org))
            return 200, {"id": org, "name": name}
        if path == ["team", "invitations"]:
            if method == "POST":
                return 201, _invite(db, org, data, now)
            if method == "GET":
                return 200, _rows(db, "SELECT id,role,expires FROM invitations WHERE org=?", org)
        if path == ["keys"]:
            if method == "GET":
                return 200, _rows(db, "SELECT id,name,created FROM access_keys WHERE org=?", org)
            if method == "POST":
                fields(data, {"name"})
                ident = "key_" + uuid4().hex
                secret = "ak_" + secrets.token_urlsafe(32)
                db.execute(
                    "INSERT INTO credentials VALUES(?,'customer',?)", (fingerprint(secret), org)
                )
                db.execute(
                    "INSERT INTO access_keys VALUES(?,?,?,?,?)",
                    (ident, fingerprint(secret), org, label(data["name"]), now),
                )
                return 201, {"id": ident, "key": secret}
        if method == "DELETE":
            deletes = {
                ("keys",): """DELETE FROM credentials WHERE digest IN
                    (SELECT digest FROM access_keys WHERE org=? AND id=?)""",
                ("team", "invitations"): "DELETE FROM invitations WHERE org=? AND id=?",
                ("team",): "DELETE FROM members WHERE org=? AND user=? AND role!='owner'",
            }
            query = deletes.get(tuple(path[:-1]))
            if query and db.execute(query, (org, path[-1])).rowcount:
                return 200, {"removed": True}
        raise APIError(404, "resource not found")

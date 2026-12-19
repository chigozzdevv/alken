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
DROP TABLE IF EXISTS recovery_codes;
CREATE TABLE IF NOT EXISTS user_profiles(
    user TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, display_name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS password_resets(
    id INTEGER PRIMARY KEY AUTOINCREMENT, user TEXT REFERENCES users(id) ON DELETE CASCADE,
    digest TEXT UNIQUE, expires REAL NOT NULL, next_at REAL, attempts INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS pending_resets ON password_resets(next_at) WHERE next_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS reset_expiry ON password_resets(expires);
CREATE TABLE IF NOT EXISTS members(
    org TEXT REFERENCES organizations(id), user TEXT REFERENCES users(id),
    role TEXT NOT NULL CHECK(role IN ('owner','editor','viewer')), PRIMARY KEY(org,user)
);
CREATE TABLE IF NOT EXISTS email_subscriptions(
    id INTEGER PRIMARY KEY AUTOINCREMENT, org TEXT NOT NULL, user TEXT NOT NULL,
    expires REAL, digest TEXT UNIQUE, UNIQUE(org,user),
    FOREIGN KEY(org,user) REFERENCES members(org,user) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS email_outbox(
    id TEXT PRIMARY KEY DEFAULT (lower(hex(randomblob(16)))),
    subscription INTEGER NOT NULL REFERENCES email_subscriptions(id) ON DELETE CASCADE,
    sequence INTEGER REFERENCES events(sequence), next_at REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, UNIQUE(subscription,sequence)
);
CREATE INDEX IF NOT EXISTS email_next ON email_outbox(next_at);
CREATE TRIGGER IF NOT EXISTS queue_schedule_email AFTER INSERT ON events
WHEN NEW.event_id GLOB 'delivery_*'
BEGIN
    INSERT INTO email_outbox(subscription,sequence,next_at)
    SELECT id,NEW.sequence,0 FROM email_subscriptions WHERE org=NEW.owner AND expires IS NULL;
END;
CREATE TABLE IF NOT EXISTS sessions(
    digest TEXT PRIMARY KEY, org TEXT NOT NULL, user TEXT NOT NULL, expires REAL NOT NULL,
    FOREIGN KEY(org,user) REFERENCES members(org,user) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS session_expiry ON sessions(expires);
CREATE TABLE IF NOT EXISTS last_workspace(
    user TEXT PRIMARY KEY, org TEXT NOT NULL,
    FOREIGN KEY(org,user) REFERENCES members(org,user) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS team_invites(
    id TEXT PRIMARY KEY, digest TEXT UNIQUE, org TEXT NOT NULL REFERENCES organizations(id),
    email TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('editor','viewer')),
    expires REAL NOT NULL, next_at REAL, attempts INTEGER NOT NULL DEFAULT 0, UNIQUE(org,email)
);
CREATE INDEX IF NOT EXISTS queued_invites ON team_invites(next_at) WHERE next_at IS NOT NULL;
CREATE TABLE IF NOT EXISTS access_keys(
    id TEXT PRIMARY KEY, digest TEXT UNIQUE REFERENCES credentials(digest) ON DELETE CASCADE,
    org TEXT REFERENCES organizations(id), name TEXT NOT NULL, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS key_permissions(
    id TEXT PRIMARY KEY REFERENCES access_keys(id) ON DELETE CASCADE,
    scope TEXT NOT NULL CHECK(scope IN ('read','schedule','manage')), expires REAL NOT NULL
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
    db.execute(
        """INSERT INTO last_workspace(user,org) VALUES(?,?)
        ON CONFLICT(user) DO UPDATE SET org=excluded.org""",
        (user, org),
    )
    db.execute("INSERT INTO sessions VALUES(?,?,?,?)", (fingerprint(token), org, user, expires))
    return {"token": token, "organization": org, "expires_at": datetime.fromtimestamp(expires, UTC)}


def _limit(service, address, email, *, bucket="email", maximum=10):
    now = service.now()
    with service.store.connection(write=True) as db:
        db.execute("DELETE FROM auth_limits WHERE until<=?", (now,))
        for value, limit in (("ip/" + address, 60), (bucket + "/" + email, maximum)):
            row = db.execute(
                """INSERT INTO auth_limits VALUES(?,1,?)
                ON CONFLICT(bucket) DO UPDATE SET attempts=attempts+1 RETURNING attempts""",
                (fingerprint(value), now + 300),
            ).fetchone()
            if row[0] > limit:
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


def _verified_user(db, email, derived):
    # A reset may have committed while scrypt was running outside the write transaction.
    row = db.execute("SELECT id,password FROM users WHERE email=?", (email,)).fetchone()
    if not row or not hmac.compare_digest(row["password"], derived):
        raise APIError(401, "invalid credentials")
    return row["id"]


def request_reset(service, data, address, *, enabled):
    fields(data, {"email"})
    email = _email(data["email"])
    _limit(service, address, email, bucket="forgot", maximum=3)
    if not enabled:
        raise APIError(503, "Password reset emails are temporarily unavailable.")
    now = service.now()
    with service.store.connection(write=True) as db:
        if db.execute(
            "SELECT 1 FROM password_resets WHERE next_at IS NOT NULL LIMIT 1 OFFSET 255"
        ).fetchone():
            raise APIError(503, "Password reset emails are temporarily unavailable.")
        # Queue the same write for unknown addresses, without storing the submitted email.
        db.execute(
            """INSERT INTO password_resets(user,expires,next_at)
            VALUES((SELECT id FROM users WHERE email=?),?,?)""",
            (email, now + 1800, now),
        )
    return {"ok": True}


def reset_password(service, data, address):
    fields(data, {"token", "password"})
    token = data["token"]
    invalid = "This reset link is invalid or has expired. Request a new link."
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise APIError(400, invalid)
    digest = fingerprint("reset/" + token)
    _limit(service, address, digest, bucket="reset")
    salt = secrets.token_bytes(16)
    derived = _hash(data["password"], salt)
    with service.store.connection(write=True) as db:
        row = db.execute(
            "SELECT user FROM password_resets WHERE digest=? AND expires>?",
            (digest, service.now()),
        ).fetchone()
        if not row:
            raise APIError(400, invalid)
        user = row["user"]
        db.execute("DELETE FROM password_resets WHERE user=?", (user,))
        db.execute("UPDATE users SET salt=?,password=? WHERE id=?", (salt, derived, user))
        db.execute("DELETE FROM sessions WHERE user=?", (user,))
    return {"ok": True}


def _set_profile(db, user, name):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or not name.isprintable():
        raise ValueError("display name must be 1 to 80 printable characters")
    db.execute(
        """INSERT INTO user_profiles VALUES(?,?)
        ON CONFLICT(user) DO UPDATE SET display_name=excluded.display_name""",
        (user, name.strip()),
    )
    return {"display_name": name.strip()}


def authenticate(service, action, data, address):
    fields(
        data,
        {"email", "password"},
        {"organization", "invitation", "display_name"}
        if action == "signup"
        else {"organization", "invitation"},
    )
    email = _email(data["email"])
    _limit(service, address, email)
    joining = "invitation" in data
    if joining and "organization" in data:
        raise ValueError("Choose the invitation or an organization.")
    if action == "signup":
        name = None if joining else label(data.get("organization"))
        salt = secrets.token_bytes(16)
        derived = _hash(data["password"], salt)
        user, org = "usr_" + uuid4().hex, "org_" + uuid4().hex
        with service.store.connection(write=True) as db:
            try:
                db.execute("INSERT INTO users VALUES(?,?,?,?)", (user, email, salt, derived))
            except sqlite3.IntegrityError as exc:
                raise APIError(409, "account already exists") from exc
            if joining:
                org = _accept(db, user, email, data["invitation"], service.now())
            else:
                db.execute("INSERT INTO organizations VALUES(?,?)", (org, name))
                db.execute("INSERT INTO members VALUES(?,?,'owner')", (org, user))
            if "display_name" in data:
                _set_profile(db, user, data["display_name"])
            return _new_session(db, user, org, service.now())
    derived = _derive_password(service, email, data["password"])
    org = data.get("organization")
    if org is not None:
        org = label(org)
    with service.store.connection(write=True) as db:
        user = _verified_user(db, email, derived)
        if joining:
            org = _accept(db, user, email, data["invitation"], service.now())
            return _new_session(db, user, org, service.now())
        selected = db.execute(
            """SELECT m.org FROM members m LEFT JOIN last_workspace w USING(user,org)
            WHERE m.user=? AND (? IS NULL OR m.org=?)
            ORDER BY w.org IS NOT NULL DESC,m.role='owner' DESC,m.org LIMIT 1""",
            (user, org, org),
        ).fetchone()
        if not selected:
            raise APIError(
                403, "No access to this workspace. Check the account or request an invitation."
            )
        return _new_session(db, user, selected["org"], service.now())


def session(db, token, now):
    row = db.execute(
        """SELECT s.user,s.org,m.role,u.email,o.name,p.display_name FROM sessions s
        JOIN members m ON m.org=s.org AND m.user=s.user JOIN users u ON s.user=u.id
        JOIN organizations o ON o.id=s.org LEFT JOIN user_profiles p ON p.user=s.user
        WHERE s.digest=? AND s.expires>?""",
        (fingerprint(token), now),
    ).fetchone()
    if not row:
        raise APIError(401, "invalid or expired session")
    return dict(row)


def request_invite(service, token, data, address, *, enabled):
    fields(data, {"role", "email"})
    if data["role"] not in ("viewer", "editor"):
        raise ValueError("Choose editor or viewer.")
    with service.store.connection() as db:
        actor = session(db, token, service.now())
        if actor["role"] != "owner":
            raise APIError(403, "owner session required")
    if not enabled:
        raise APIError(503, "Invitation emails are temporarily unavailable.")
    email = _email(data["email"])
    _limit(service, address, email, bucket="invite", maximum=3)
    ident = "inv_" + uuid4().hex
    with service.store.connection(write=True) as db:
        now = service.now()
        org = session(db, token, now)["org"]
        if db.execute(
            "SELECT 1 FROM members JOIN users ON user=id WHERE org=? AND email=?", (org, email)
        ).fetchone():
            raise APIError(409, "This person already belongs to your team.")
        db.execute("DELETE FROM team_invites WHERE expires<=?", (now,))
        if db.execute(
            "SELECT 1 FROM team_invites WHERE org=? AND email=?", (org, email)
        ).fetchone():
            raise APIError(409, "Cancel the existing invitation before sending another.")
        if db.execute("SELECT count(*) FROM team_invites WHERE org=?", (org,)).fetchone()[0] >= 100:
            raise APIError(429, "Too many open invitations.")
        expires = now + 86400
        db.execute(
            "INSERT INTO team_invites(id,org,email,role,expires,next_at) VALUES(?,?,?,?,?,?)",
            (ident, org, email, data["role"], expires, now),
        )
    return {"id": ident, "expires_at": datetime.fromtimestamp(expires, UTC)}


def _invite_digest(token):
    if not isinstance(token, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{43}", token):
        raise APIError(404, "Invitation unavailable. Ask for another invitation.")
    return fingerprint("invite/" + token)


def invitation(service, data, address):
    fields(data, {"token"})
    digest = _invite_digest(data["token"])
    _limit(service, address, digest, bucket="invite-view")
    with service.store.connection() as db:
        row = db.execute(
            """SELECT o.name,i.role,u.id IS NOT NULL AS existing FROM team_invites i
            JOIN organizations o ON o.id=i.org LEFT JOIN users u ON u.email=i.email
            WHERE i.digest=? AND i.expires>?""",
            (digest, service.now()),
        ).fetchone()
    if not row:
        raise APIError(404, "Invitation unavailable. Ask for another invitation.")
    return {"organization": row["name"], "role": row["role"], "existing": bool(row["existing"])}


def _accept(db, user, email, token, now):
    invite = db.execute(
        """DELETE FROM team_invites WHERE digest=? AND email=? AND expires>?
        RETURNING org,role""",
        (_invite_digest(token), email, now),
    ).fetchone()
    if not invite:
        raise APIError(404, "Check the invited email address or request a new invitation.")
    try:
        db.execute("INSERT INTO members VALUES(?,?,?)", (invite["org"], user, invite["role"]))
    except sqlite3.IntegrityError as exc:
        raise APIError(409, "already a member") from exc
    return invite["org"]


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
        if method == "POST" and path == ["auth", "profile"]:
            fields(data, {"display_name"})
            return 200, _set_profile(db, user, data["display_name"])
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
            fields(data, {"token"})
            joined = _accept(db, user, actor["email"], data["token"], now)
            return 200, _new_session(db, user, joined, now)
        if actor["role"] != "owner":
            raise APIError(403, "owner session required")
        if method == "GET" and path == ["team"]:
            return 200, _rows(
                db, "SELECT user,email,role FROM members JOIN users ON user=id WHERE org=?", org
            )
        if method == "PUT" and path == ["organization"]:
            fields(data, {"name"})
            name = label(data["name"])
            db.execute("UPDATE organizations SET name=? WHERE id=?", (name, org))
            return 200, {"id": org, "name": name}
        if method == "GET" and path == ["team", "invitations"]:
            rows = db.execute(
                """SELECT id,email,role,expires,
                CASE WHEN next_at IS NOT NULL THEN 'queued'
                     WHEN digest IS NULL THEN 'failed' ELSE 'sent' END AS status
                FROM team_invites WHERE org=? AND expires>? ORDER BY expires""",
                (org, now),
            )
            return 200, [dict(row) for row in rows]
        if path == ["keys"]:
            if method == "GET":
                return 200, _rows(
                    db,
                    """SELECT k.id,k.name,k.created,coalesce(p.scope,'manage') AS scope,p.expires
                    FROM access_keys k LEFT JOIN key_permissions p ON p.id=k.id WHERE k.org=?""",
                    org,
                )
            if method == "POST":
                fields(data, {"name"}, {"scope", "expires_in_days"})
                scope = data.get("scope", "read")
                days = data.get("expires_in_days", 90)
                if scope not in ("read", "schedule", "manage"):
                    raise ValueError("Choose an API permission.")
                if type(days) is not int or not 1 <= days <= 365:
                    raise ValueError("Key lifetime must be 1–365 days.")
                ident = "key_" + uuid4().hex
                secret = "ak_" + secrets.token_urlsafe(32)
                db.execute(
                    "INSERT INTO credentials VALUES(?,'customer',?)", (fingerprint(secret), org)
                )
                db.execute(
                    "INSERT INTO access_keys VALUES(?,?,?,?,?)",
                    (ident, fingerprint(secret), org, label(data["name"]), now),
                )
                expires = now + days * 86400
                db.execute("INSERT INTO key_permissions VALUES(?,?,?)", (ident, scope, expires))
                return 201, {"id": ident, "key": secret, "scope": scope, "expires": expires}
        if method == "DELETE":
            deletes = {
                ("keys",): """DELETE FROM credentials WHERE digest IN
                    (SELECT digest FROM access_keys WHERE org=? AND id=?)""",
                ("team", "invitations"): "DELETE FROM team_invites WHERE org=? AND id=?",
                ("team",): "DELETE FROM members WHERE org=? AND user=? AND role!='owner'",
            }
            query = deletes.get(tuple(path[:-1]))
            if query and db.execute(query, (org, path[-1])).rowcount:
                return 200, {"removed": True}
        raise APIError(404, "resource not found")

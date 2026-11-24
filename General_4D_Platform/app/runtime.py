"""Separate SQLite auth and append-only research ledger, bound to a data snapshot."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
import uuid

from app.security import DUMMY_HASH, ROLES, new_token, password_hash, token_hash, verify_password

USERNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,63}\Z")
TRANSITIONS = {
    "start_review": ({"submitted", "awaiting_evidence", "referred_survey", "referred_registrar"}, "in_review"),
    "request_evidence": ({"in_review"}, "awaiting_evidence"),
    "refer_survey": ({"in_review"}, "referred_survey"),
    "refer_registrar": ({"in_review"}, "referred_registrar"),
    "close_review": ({"in_review"}, "closed"),
}


class RuntimeMismatch(ValueError):
    pass


class TransitionError(ValueError):
    pass


class LoginError(ValueError):
    pass


class RateLimited(LoginError):
    pass


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class RuntimeDB:
    def __init__(self, directory: Path, identity: str):
        self.directory = directory
        self.path = directory / "research.sqlite3"
        self.identity = identity

    @contextmanager
    def connection(self, *, write=False):
        if self.path.is_symlink():
            raise RuntimeMismatch("Runtime database cannot be a symlink")
        uri = self.path.resolve().as_uri() + "?mode=rw"
        conn = sqlite3.connect(uri, uri=True, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            if write:
                conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self):
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.directory.chmod(0o700)
        if self.path.is_symlink():
            raise RuntimeMismatch("Runtime database cannot be a symlink")
        # Inspect existing metadata before any schema/journal change.
        if self.path.exists():
            with self.connection() as conn:
                self._check_identity(conn)
        else:
            with self.path.open("xb"):
                pass
        self.path.chmod(0o600)
        ignore = self.directory / ".gitignore"
        if ignore.is_symlink():
            raise RuntimeMismatch("Runtime ignore file cannot be a symlink")
        ignore.write_text("# Local authentication and research state; never distribute.\n*\n", encoding="utf-8")
        ignore.chmod(0o600)
        conn = sqlite3.connect(str(self.path))
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
            conn.execute("INSERT OR IGNORE INTO metadata(key,value) VALUES ('dataset_identity',?)", (self.identity,))
            conn.execute("INSERT OR IGNORE INTO metadata(key,value) VALUES ('schema_version','1')")
            conn.commit()
        finally:
            conn.close()
        self.check()

    def _check_identity(self, conn):
        try:
            metadata = dict(conn.execute("SELECT key,value FROM metadata"))
        except sqlite3.DatabaseError as exc:
            raise RuntimeMismatch("Existing runtime is not an initialized research database") from exc
        if metadata.get("dataset_identity") != self.identity or metadata.get("schema_version") != "1":
            raise RuntimeMismatch("Runtime belongs to another case, source directory, snapshot or schema; use a separate NYERI_RUNTIME_DIR")

    def check(self):
        with self.connection() as conn:
            self._check_identity(conn)
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or conn.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeMismatch("SQLite integrity check failed")
            previous = "0" * 64
            count = 0
            for row in conn.execute("SELECT * FROM audit_log ORDER BY id"):
                payload = {k: row[k] for k in ("recorded_at", "actor", "action", "target", "details")}
                digest = hashlib.sha256((previous + canonical(payload)).encode()).hexdigest()
                if row["previous_hash"] != previous or row["entry_hash"] != digest:
                    raise RuntimeMismatch("Audit hash-chain check failed")
                previous = row["entry_hash"]
                count += 1
            return {"integrity": "ok", "audit_entries": count,
                    "users": conn.execute("SELECT count(*) FROM users").fetchone()[0],
                    "requests": conn.execute("SELECT count(*) FROM research_requests").fetchone()[0]}

    @staticmethod
    def _audit(conn, actor, action, target, details):
        last = conn.execute("SELECT entry_hash FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
        previous = last[0] if last else "0" * 64
        payload = {"recorded_at": utcnow(), "actor": actor, "action": action, "target": target, "details": canonical(details)}
        digest = hashlib.sha256((previous + canonical(payload)).encode()).hexdigest()
        conn.execute("INSERT INTO audit_log(recorded_at,actor,action,target,details,previous_hash,entry_hash) VALUES (?,?,?,?,?,?,?)",
                     (*payload.values(), previous, digest))

    def create_user(self, username, password, role):
        if not USERNAME.fullmatch(username):
            raise ValueError("Username must be 3–64 ASCII letters/digits/underscore/dot/hyphen, starting with a letter/digit")
        if role not in ROLES:
            raise ValueError("Unknown role")
        encoded = password_hash(password)
        with self.connection(write=True) as conn:
            try:
                conn.execute("INSERT INTO users(username,password_hash,role,created_at) VALUES (?,?,?,?)", (username, encoded, role, utcnow()))
            except sqlite3.IntegrityError as exc:
                raise ValueError("Username already exists") from exc
            self._audit(conn, "local_cli", "create_user", username, {"role": role})

    def login(self, username, password, lifetime, previous_token=None):
        now = time.time()
        subject = token_hash(username.casefold())
        # Hashing occurs outside the write transaction, then user is checked again.
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
            failures = conn.execute("SELECT count(*) FROM login_failures WHERE subject_hash=? AND occurred_at>?", (subject, now - 600)).fetchone()[0]
        if failures >= 8:
            raise RateLimited("Too many login attempts; try again in ten minutes")
        valid = verify_password(password, row["password_hash"] if row else DUMMY_HASH)
        denied = not valid or row is None or not row["enabled"]
        raw = new_token()
        with self.connection(write=True) as conn:
            conn.execute("DELETE FROM login_failures WHERE occurred_at<?", (now - 600,))
            if not denied:
                current = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
                denied = current is None or not current["enabled"] or current["password_hash"] != row["password_hash"]
            if denied:
                conn.execute("INSERT INTO login_failures(subject_hash,occurred_at) VALUES (?,?)", (subject, now))
                self._audit(conn, "anonymous", "login_failed", subject, {})
            else:
                conn.execute("DELETE FROM login_failures WHERE subject_hash=?", (subject,))
                conn.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
                if previous_token:
                    conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash(previous_token),))
                conn.execute("INSERT INTO sessions VALUES (?,?,?,?)", (token_hash(raw), username, now, now + lifetime))
                self._audit(conn, username, "login", username, {})
        if denied:
            raise LoginError("Invalid username or password")
        return raw, {"username": username, "role": current["role"]}

    def session_user(self, token):
        if not token or len(token) != 43 or not re.fullmatch(r"[A-Za-z0-9_-]+", token):
            return None
        with self.connection() as conn:
            row = conn.execute("SELECT u.username,u.role FROM sessions s JOIN users u ON u.username=s.username WHERE s.token_hash=? AND s.expires_at>? AND u.enabled=1",
                               (token_hash(token), time.time())).fetchone()
        return dict(row) if row else None

    def logout(self, token, user):
        with self.connection(write=True) as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash(token),))
            self._audit(conn, user["username"], "logout", user["username"], {})

    @staticmethod
    def _request(conn, request_id):
        row = conn.execute("SELECT r.*,e.to_status AS status,e.created_at AS updated_at FROM research_requests r JOIN request_events e ON e.id=(SELECT MAX(e2.id) FROM request_events e2 WHERE e2.request_id=r.id) WHERE r.id=?", (request_id,)).fetchone()
        if not row:
            raise KeyError(request_id)
        return {**dict(row), "not_legal_approval": True}

    def requests(self):
        with self.connection() as conn:
            ids = [row[0] for row in conn.execute("SELECT id FROM research_requests ORDER BY created_at DESC,id")]
            return [self._request(conn, request_id) for request_id in ids]

    def request_detail(self, request_id):
        with self.connection() as conn:
            request = self._request(conn, request_id)
            events = [{**dict(row), "not_legal_event": True} for row in conn.execute("SELECT * FROM request_events WHERE request_id=? ORDER BY id", (request_id,))]
            return {"request": request, "events": events}

    def create_request(self, user, parcel_uid, request_type, summary, evidence_ref):
        request_id = uuid.uuid4().hex
        stamp = utcnow()
        with self.connection(write=True) as conn:
            conn.execute("INSERT INTO research_requests VALUES (?,?,?,?,?,?,?)", (request_id, parcel_uid, request_type, summary, evidence_ref, user["username"], stamp))
            conn.execute("INSERT INTO request_events(request_id,action,notes,evidence_ref,from_status,to_status,actor,created_at) VALUES (?,?,?,?,?,?,?,?)",
                         (request_id, "create", summary, evidence_ref, None, "submitted", user["username"], stamp))
            self._audit(conn, user["username"], "create_request", request_id,
                        {"parcel_uid": parcel_uid, "request_type": request_type, "summary": summary, "evidence_ref": evidence_ref})
            return self._request(conn, request_id)

    def append_event(self, user, request_id, action, notes, evidence_ref):
        with self.connection(write=True) as conn:
            request = self._request(conn, request_id)
            if action not in TRANSITIONS or request["status"] not in TRANSITIONS[action][0]:
                raise TransitionError("Action is not permitted from the current research review state")
            if action == "close_review" and (not notes.strip() or not evidence_ref or not evidence_ref.strip()):
                raise TransitionError("Closing a research review requires both a reason and an evidence reference")
            stamp = utcnow()
            target = TRANSITIONS[action][1]
            cursor = conn.execute("INSERT INTO request_events(request_id,action,notes,evidence_ref,from_status,to_status,actor,created_at) VALUES (?,?,?,?,?,?,?,?)",
                                  (request_id, action, notes, evidence_ref, request["status"], target, user["username"], stamp))
            event = dict(conn.execute("SELECT * FROM request_events WHERE id=?", (cursor.lastrowid,)).fetchone())
            self._audit(conn, user["username"], "request_event", request_id, event)
            return {"request": self._request(conn, request_id), "event": {**event, "not_legal_event": True}}

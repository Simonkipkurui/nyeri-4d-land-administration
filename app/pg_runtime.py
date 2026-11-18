"""PostgreSQL auth and research ledger; migrations/provisioning are operator-only.

The supplied pool must use dict_row, prepare_threshold=None and READ COMMITTED.
Users/sessions are application-wide; every research lookup is dataset-scoped.
"""
from contextlib import contextmanager
import hashlib
import math
import re
import time
import uuid

from psycopg import errors

from app.runtime import (LoginError, RateLimited, RuntimeMismatch, TransitionError,
                         TRANSITIONS, USERNAME, canonical, utcnow)
from app.security import DUMMY_HASH, ROLES, new_token, password_hash, token_hash, verify_password

AUDIT_LOCK = 78193042012341  # Shared with deploy/pg_auth.sql; never dataset-specific.
REQUEST_LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtextextended('research-request:' || %s || ':' || %s, 0))"
REQUEST_SELECT = """SELECT r.*, e.to_status AS status, e.created_at AS updated_at
    FROM research_auth.research_requests r
    JOIN LATERAL (SELECT to_status,created_at FROM research_auth.request_events
                  WHERE dataset_id=r.dataset_id AND request_id=r.id ORDER BY id DESC LIMIT 1) e ON true
    WHERE r.dataset_id=%s"""
TRIGGERS = {
    "research_requests": {"immutable_requests", "immutable_requests_truncate", "validate_request", "request_has_creation"},
    "request_events": {"immutable_events", "immutable_events_truncate", "validate_event"},
    "audit_log": {"immutable_audit", "immutable_audit_truncate", "validate_audit"},
}


class PgRuntime:
    def __init__(self, pool, identity):
        self.pool, self.identity = pool, identity

    @contextmanager
    def connection(self, *, write=False):
        with self.pool.connection() as conn:
            with conn.transaction():
                if write:
                    conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                yield conn

    def initialize(self):
        """Validate an explicitly migrated database. Never create/alter schema."""
        return self.check()

    def _validate_schema(self, conn):
        version = conn.execute("SELECT value FROM research_auth.metadata WHERE key='schema_version'").fetchone()
        if not version or version["value"] != "1":
            raise RuntimeMismatch("Unsupported PostgreSQL auth schema; apply deploy/pg_auth.sql explicitly")
        if not conn.execute("SELECT 1 FROM research_data.datasets WHERE dataset_id=%s", (self.identity,)).fetchone():
            raise RuntimeMismatch("Dataset has not been imported into PostgreSQL")
        columns = conn.execute("""SELECT table_name,column_name FROM information_schema.columns
            WHERE table_schema='research_auth'""").fetchall()
        actual_columns = {(r["table_name"], r["column_name"]) for r in columns}
        required_columns = {
            "metadata": "key value", "users": "username password_hash role enabled created_at",
            "sessions": "token_hash username created_at expires_at", "login_failures": "subject_hash occurred_at",
            "login_budget": "bucket window_start attempt_count",
            "research_requests": "id dataset_id parcel_uid request_type summary evidence_ref created_by created_at",
            "request_events": "id dataset_id request_id action notes evidence_ref from_status to_status actor created_at",
            "audit_log": "id recorded_at actor action target details previous_hash entry_hash",
        }
        if any((table, col) not in actual_columns for table, names in required_columns.items() for col in names.split()):
            raise RuntimeMismatch("PostgreSQL auth schema has missing tables or columns")
        fks = conn.execute("""SELECT c.relname,k.conname FROM pg_catalog.pg_constraint k
            JOIN pg_catalog.pg_class c ON c.oid=k.conrelid
            JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='research_auth' AND k.contype='f' AND k.convalidated""").fetchall()
        required_fks = {("research_requests", "research_requests_dataset_id_fkey"),
                        ("research_requests", "research_requests_dataset_id_parcel_uid_fkey"),
                        ("request_events", "request_events_dataset_id_fkey"),
                        ("request_events", "request_events_dataset_id_request_id_fkey")}
        if not required_fks <= {(r["relname"], r["conname"]) for r in fks}:
            raise RuntimeMismatch("Validated dataset/parcel foreign keys are missing")
        enabled = conn.execute("""SELECT c.relname,t.tgname FROM pg_catalog.pg_trigger t
            JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid
            JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='research_auth' AND t.tgenabled IN ('O','A')""").fetchall()
        actual = {(r["relname"], r["tgname"]) for r in enabled}
        if any((table, name) not in actual for table, names in TRIGGERS.items() for name in names):
            raise RuntimeMismatch("Required PostgreSQL ledger guards are missing or disabled")
        if conn.execute("SHOW session_replication_role").fetchone()["session_replication_role"] != "origin":
            raise RuntimeMismatch("PostgreSQL ledger guards must not be bypassed")

    def check(self):
        try:
            with self.connection() as conn:
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                self._validate_schema(conn)
                previous, count = "0" * 64, 0
                # A named cursor avoids loading a growing application-wide audit into memory.
                with conn.cursor(name="research_audit_check") as cursor:
                    cursor.execute("SELECT * FROM research_auth.audit_log ORDER BY id")
                    for row in cursor:
                        payload = {k: row[k] for k in ("recorded_at", "actor", "action", "target", "details")}
                        digest = hashlib.sha256((previous + canonical(payload)).encode()).hexdigest()
                        if row["previous_hash"] != previous or row["entry_hash"] != digest:
                            raise RuntimeMismatch("Audit hash-chain check failed")
                        previous, count = row["entry_hash"], count + 1
                users = conn.execute("SELECT count(*) AS n FROM research_auth.users").fetchone()["n"]
                requests = conn.execute("SELECT count(*) AS n FROM research_auth.research_requests WHERE dataset_id=%s", (self.identity,)).fetchone()["n"]
                return {"integrity": "ok", "audit_entries": count, "users": users, "requests": requests}
        except (errors.UndefinedTable, errors.UndefinedColumn, errors.InvalidSchemaName) as exc:
            raise RuntimeMismatch("PostgreSQL runtime is not migrated; apply deploy/pg_auth.sql explicitly") from exc

    @staticmethod
    def _audit(conn, actor, action, target, details):
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (AUDIT_LOCK,))
        last = conn.execute("SELECT entry_hash FROM research_auth.audit_log ORDER BY id DESC LIMIT 1").fetchone()
        previous = last["entry_hash"] if last else "0" * 64
        payload = {"recorded_at": utcnow(), "actor": actor, "action": action, "target": target, "details": canonical(details)}
        digest = hashlib.sha256((previous + canonical(payload)).encode()).hexdigest()
        conn.execute("""INSERT INTO research_auth.audit_log
            (recorded_at,actor,action,target,details,previous_hash,entry_hash) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
            (*payload.values(), previous, digest))

    def create_user(self, username, password, role):
        """Operator/provisioning connection only: the web DB role cannot insert users."""
        if not isinstance(username, str) or not USERNAME.fullmatch(username):
            raise ValueError("Username must be 3–64 ASCII letters/digits/underscore/dot/hyphen, starting with a letter/digit")
        if role not in ROLES:
            raise ValueError("Unknown role")
        encoded = password_hash(password)
        try:
            with self.connection(write=True) as conn:
                conn.execute("INSERT INTO research_auth.users(username,password_hash,role,created_at) VALUES (%s,%s,%s,%s)",
                             (username, encoded, role, utcnow()))
                self._audit(conn, "operator_cli", "create_user", username, {"role": role})
        except errors.UniqueViolation as exc:
            raise ValueError("Username already exists") from exc

    def _login_budget(self):
        now=time.time();allowed=True
        with self.connection(write=True) as conn:
            for bucket,window,maximum in [('minute',60,20),('hour',3600,120)]:
                row=conn.execute('''INSERT INTO research_auth.login_budget(bucket,window_start,attempt_count)
                    VALUES (%s,%s,1) ON CONFLICT(bucket) DO UPDATE SET
                    window_start=CASE WHEN research_auth.login_budget.window_start<=%s THEN EXCLUDED.window_start ELSE research_auth.login_budget.window_start END,
                    attempt_count=CASE WHEN research_auth.login_budget.window_start<=%s THEN 1 ELSE research_auth.login_budget.attempt_count+1 END
                    WHERE research_auth.login_budget.window_start<=%s OR research_auth.login_budget.attempt_count<%s RETURNING attempt_count''',
                    (bucket,now,now-window,now-window,now-window,maximum)).fetchone()
                if not row:allowed=False;break
        if not allowed:raise RateLimited('Application login budget reached; try again later. No password verification was performed.')

    def login(self, username, password, lifetime, previous_token=None):
        if not isinstance(username, str) or not isinstance(password, str) or len(password) > 256:
            raise LoginError("Invalid username or password")
        if not isinstance(lifetime, (int, float)) or not math.isfinite(lifetime) or lifetime <= 0:
            raise ValueError("Session lifetime must be finite and positive")
        self._login_budget()  # Global persistent guard also covers rotating/unknown usernames.
        subject, now = token_hash(username.casefold()), time.time()
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM research_auth.users WHERE username=%s", (username,)).fetchone()
            failures = self._failures(conn, subject, now)
        if failures >= 8:
            raise RateLimited("Too many login attempts; try again in ten minutes")
        # PBKDF2 is outside both the global audit lock and the write transaction.
        valid = verify_password(password, row["password_hash"] if row else DUMMY_HASH)
        raw, denied = new_token(), True
        with self.connection(write=True) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('research-login:' || %s, 0))", (subject,))
            now = time.time()
            if self._failures(conn, subject, now) >= 8:
                raise RateLimited("Too many login attempts; try again in ten minutes")
            # Only one opportunistic expiry sweep runs at a time; authentication
            # subjects still serialize independently, without global row-delete races.
            sweep = conn.execute("SELECT pg_try_advisory_xact_lock(%s) AS locked", (AUDIT_LOCK + 1,)).fetchone()["locked"]
            if sweep:
                conn.execute("DELETE FROM research_auth.login_failures WHERE occurred_at<=%s", (now - 600,))
            current = conn.execute("SELECT * FROM research_auth.users WHERE username=%s", (username,)).fetchone()
            denied = not (valid and row and current and current["enabled"] and current.get("local_login_allowed", True) and
                          current["password_hash"] == row["password_hash"] and current["role"] in ROLES)
            if denied:
                conn.execute("INSERT INTO research_auth.login_failures(subject_hash,occurred_at) VALUES (%s,%s)", (subject, now))
                self._audit(conn, "anonymous", "login_failed", subject, {})
            else:
                conn.execute("DELETE FROM research_auth.login_failures WHERE subject_hash=%s", (subject,))
                if sweep:
                    conn.execute("DELETE FROM research_auth.sessions WHERE expires_at<=%s", (now,))
                if previous_token:
                    conn.execute("DELETE FROM research_auth.sessions WHERE token_hash=%s", (token_hash(previous_token),))
                conn.execute("INSERT INTO research_auth.sessions(token_hash,username,created_at,expires_at) VALUES (%s,%s,%s,%s)",
                             (token_hash(raw), username, now, now + lifetime))
                self._audit(conn, username, "login", username, {})
        # Raise only after committing the failure and its audit entry.
        if denied:
            raise LoginError("Invalid username or password")
        return raw, {"username": current["username"], "role": current["role"]}

    @staticmethod
    def _failures(conn, subject, now):
        return conn.execute("SELECT count(*) AS n FROM research_auth.login_failures WHERE subject_hash=%s AND occurred_at>%s",
                            (subject, now - 600)).fetchone()["n"]

    def session_user(self, token):
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            return None
        with self.connection() as conn:
            row = conn.execute("""SELECT u.username,u.role FROM research_auth.sessions s
                JOIN research_auth.users u ON u.username=s.username
                WHERE s.token_hash=%s AND s.expires_at>%s AND u.enabled""", (token_hash(token), time.time())).fetchone()
        return dict(row) if row else None

    def logout(self, token, user):
        with self.connection(write=True) as conn:
            conn.execute("DELETE FROM research_auth.sessions WHERE token_hash=%s", (token_hash(token),))
            self._audit(conn, user["username"], "logout", user["username"], {})

    def _request(self, conn, request_id):
        row = conn.execute(REQUEST_SELECT + " AND r.id=%s", (self.identity, request_id)).fetchone()
        if not row:
            raise KeyError(request_id)
        return {**row, "not_legal_approval": True}

    def requests(self, limit=200, offset=0):
        """Newest-first, bounded to 200; optional offset supports explicit pagination."""
        if type(limit) is not int or not 1 <= limit <= 200 or type(offset) is not int or offset < 0:
            raise ValueError("Request pagination requires limit 1–200 and nonnegative offset")
        with self.connection() as conn:
            rows = conn.execute(REQUEST_SELECT + " ORDER BY r.created_at DESC,r.id LIMIT %s OFFSET %s",
                                (self.identity, limit, offset)).fetchall()
            return [{**row, "not_legal_approval": True} for row in rows]

    def request_detail(self, request_id):
        with self.connection() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            request = self._request(conn, request_id)
            events = conn.execute("SELECT * FROM research_auth.request_events WHERE dataset_id=%s AND request_id=%s ORDER BY id",
                                  (self.identity, request_id)).fetchall()
            return {"request": request, "events": [{**row, "not_legal_event": True} for row in events]}

    def create_request(self, user, parcel_uid, request_type, summary, evidence_ref):
        request_id, stamp = uuid.uuid4().hex, utcnow()
        try:
            with self.connection(write=True) as conn:
                conn.execute("""INSERT INTO research_auth.research_requests
                    (id,dataset_id,parcel_uid,request_type,summary,evidence_ref,created_by,created_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (request_id, self.identity, parcel_uid, request_type, summary, evidence_ref, user["username"], stamp))
                conn.execute("""INSERT INTO research_auth.request_events
                    (dataset_id,request_id,action,notes,evidence_ref,from_status,to_status,actor,created_at)
                    VALUES (%s,%s,'create',%s,%s,NULL,'submitted',%s,%s)""",
                    (self.identity, request_id, summary, evidence_ref, user["username"], stamp))
                self._audit(conn, user["username"], "create_request", request_id,
                            {"dataset_id": self.identity, "parcel_uid": parcel_uid, "request_type": request_type,
                             "summary": summary, "evidence_ref": evidence_ref})
                return self._request(conn, request_id)
        except errors.CheckViolation as exc:
            raise TransitionError("Research request rejected: valid fields and an enabled reviewer are required") from exc
        except errors.ForeignKeyViolation as exc:
            raise ValueError("Unknown parcel or actor for this dataset") from exc

    def append_event(self, user, request_id, action, notes, evidence_ref):
        try:
            with self.connection(write=True) as conn:
                # Lock before reading/allocating the event id, also used by the DB trigger.
                conn.execute(REQUEST_LOCK_SQL, (self.identity, request_id))
                request = self._request(conn, request_id)
                if action not in TRANSITIONS or request["status"] not in TRANSITIONS[action][0]:
                    raise TransitionError("Action is not permitted from the current research review state")
                if action == "close_review" and (not notes or not notes.strip() or not evidence_ref or not evidence_ref.strip()):
                    raise TransitionError("Closing a research review requires both a reason and an evidence reference")
                event = conn.execute("""INSERT INTO research_auth.request_events
                    (dataset_id,request_id,action,notes,evidence_ref,from_status,to_status,actor,created_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                    (self.identity, request_id, action, notes, evidence_ref, request["status"],
                     TRANSITIONS[action][1], user["username"], utcnow())).fetchone()
                self._audit(conn, user["username"], "request_event", request_id, event)
                return {"request": self._request(conn, request_id), "event": {**event, "not_legal_event": True}}
        except errors.CheckViolation as exc:
            raise TransitionError("Research event rejected: reviewer, transition, reason and evidence requirements apply") from exc

"""Opt-in integration tests against a dedicated, operator-migrated test database.

Set PG_RUNTIME_TEST_DSN (provisioning/owner role) and PG_RUNTIME_TEST_DATASET
(an imported dataset containing a parcel). Tests append data, never erase ledgers.
No server or database is created; the normal offline suite skips these tests.
"""
from concurrent.futures import ThreadPoolExecutor
import os
import unittest
import uuid


@unittest.skipUnless(os.environ.get("PG_RUNTIME_TEST_DSN") and os.environ.get("PG_RUNTIME_TEST_DATASET"),
                     "Dedicated PostgreSQL integration database not configured")
class PgRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool
        from app.pg_runtime import PgRuntime
        cls.pool = ConnectionPool(os.environ["PG_RUNTIME_TEST_DSN"], min_size=1, max_size=12,
                                  kwargs={"row_factory": dict_row, "prepare_threshold": None})
        cls.addClassCleanup(cls.pool.close)
        cls.identity = os.environ["PG_RUNTIME_TEST_DATASET"]
        cls.db = PgRuntime(cls.pool, cls.identity)
        cls.db.initialize()
        with cls.pool.connection() as conn:
            parcel = conn.execute("SELECT uid FROM research_data.parcels WHERE dataset_id=%s ORDER BY uid LIMIT 1",
                                  (cls.identity,)).fetchone()
        if not parcel:
            raise RuntimeError("Test dataset must contain an imported parcel")
        cls.parcel_uid = parcel["uid"]
        cls.password = "integration-only-" + uuid.uuid4().hex
        cls.reviewer = {"username": "test_r_" + uuid.uuid4().hex, "role": "reviewer"}
        cls.viewer = {"username": "test_v_" + uuid.uuid4().hex, "role": "viewer"}
        for user in (cls.reviewer, cls.viewer):
            cls.db.create_user(user["username"], cls.password, user["role"])

    def setUp(self):
        # Only the dedicated fixture owner resets the mutable throttle counters;
        # ledger/source history is never deleted and web permissions cannot do this.
        with self.pool.connection() as conn:conn.execute('DELETE FROM research_auth.login_budget')

    def new_request(self):
        return self.db.create_request(self.reviewer, self.parcel_uid, "boundary_discrepancy",
                                      "Review source overlap; no cadastral change.", "sheet:test")

    def test_sessions_are_hashed_rotated_and_revocable(self):
        from app.security import token_hash
        token, user = self.db.login(self.reviewer["username"], self.password, 3600)
        self.assertEqual(user, self.reviewer)
        self.assertEqual(self.db.session_user(token), self.reviewer)
        with self.pool.connection() as conn:
            stored = conn.execute("SELECT token_hash FROM research_auth.sessions WHERE token_hash=%s", (token_hash(token),)).fetchone()
            password = conn.execute("SELECT password_hash FROM research_auth.users WHERE username=%s", (user["username"],)).fetchone()
        self.assertNotEqual(stored["token_hash"], token)
        self.assertTrue(password["password_hash"].startswith("pbkdf2_sha256$"))
        new, _ = self.db.login(user["username"], self.password, 3600, token)
        self.assertIsNone(self.db.session_user(token))
        self.db.logout(new, user)
        self.assertIsNone(self.db.session_user(new))
        self.assertIsNone(self.db.session_user("invalid"))

    def test_disabled_and_forged_role_are_rejected(self):
        from app.runtime import LoginError, TransitionError
        forged = {**self.viewer, "role": "admin"}
        with self.assertRaises(TransitionError):
            self.db.create_request(forged, self.parcel_uid, "information_request", "Research only", None)
        token, _ = self.db.login(self.viewer["username"], self.password, 3600)
        with self.pool.connection() as conn:
            conn.execute("UPDATE research_auth.users SET enabled=false WHERE username=%s", (self.viewer["username"],))
        try:
            self.assertIsNone(self.db.session_user(token))
            with self.assertRaises(LoginError):
                self.db.login(self.viewer["username"], self.password, 3600)
        finally:
            with self.pool.connection() as conn:
                conn.execute("UPDATE research_auth.users SET enabled=true WHERE username=%s", (self.viewer["username"],))

    def test_scoped_reads_and_parcel_fk(self):
        from app.pg_runtime import PgRuntime
        request = self.new_request()
        other = PgRuntime(self.pool, "nonexistent_" + uuid.uuid4().hex)
        self.assertEqual(other.requests(), [])
        with self.assertRaises(KeyError):
            other.request_detail(request["id"])
        with self.assertRaises(KeyError):
            other.append_event(self.reviewer, request["id"], "start_review", "Review", None)
        with self.assertRaises(ValueError):
            self.db.create_request(self.reviewer, "missing_" + uuid.uuid4().hex, "information_request", "Research only", None)
        self.assertTrue(request["not_legal_approval"])
        self.assertEqual(request["dataset_id"], self.identity)

    def test_concurrent_transition_has_exactly_one_winner(self):
        from app.runtime import TransitionError
        request = self.new_request()

        def start(_):
            try:
                self.db.append_event(self.reviewer, request["id"], "start_review", "Independent review", None)
                return "ok"
            except TransitionError:
                return "rejected"

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(start, range(2)))
        self.assertCountEqual(outcomes, ["ok", "rejected"])
        detail = self.db.request_detail(request["id"])
        self.assertEqual(detail["request"]["status"], "in_review")
        self.assertEqual(len(detail["events"]), 2)
        with self.assertRaises(TransitionError):
            self.db.append_event(self.reviewer, request["id"], "close_review", "Reason", " \n\t")
        closed = self.db.append_event(self.reviewer, request["id"], "close_review", "Reason retained", "sheet:test")
        self.assertEqual(closed["request"]["status"], "closed")
        with self.assertRaises(TransitionError):
            self.db.append_event(self.reviewer, request["id"], "start_review", "Cannot reopen", None)
        self.assertEqual(self.db.check()["integrity"], "ok")

    def test_postgresql_guards_cannot_be_skipped_by_direct_insert(self):
        from psycopg import errors
        request = self.new_request()
        values = (self.identity, request["id"], self.reviewer["username"], "2026-11-16T00:00:00+00:00")
        sql = """INSERT INTO research_auth.request_events
            (dataset_id,request_id,action,notes,evidence_ref,from_status,to_status,actor,created_at)
            VALUES (%s,%s,'close_review','Reason','sheet:test','submitted','closed',%s,%s)"""
        with self.assertRaises(errors.CheckViolation):
            with self.pool.connection() as conn:
                conn.execute(sql, values)
        self.db.append_event(self.reviewer, request["id"], "start_review", "Review", None)
        with self.assertRaises(errors.CheckViolation):
            with self.pool.connection() as conn:
                conn.execute(sql.replace("'sheet:test','submitted'", "' \t','in_review'"), values)
        for table, command in (("research_requests", "UPDATE research_auth.research_requests SET summary='tamper' WHERE id=%s"),
                               ("request_events", "DELETE FROM research_auth.request_events WHERE request_id=%s")):
            with self.subTest(table=table), self.assertRaises(errors.CheckViolation):
                with self.pool.connection() as conn:
                    conn.execute(command, (request["id"],))
        with self.assertRaises(errors.CheckViolation):
            with self.pool.connection() as conn:
                conn.execute("UPDATE research_auth.audit_log SET details='{}'")
        with self.assertRaises(errors.CheckViolation):
            with self.pool.connection() as conn:
                conn.execute("TRUNCATE research_auth.audit_log")
        with self.assertRaises(errors.CheckViolation):
            with self.pool.connection() as conn:
                conn.execute("""INSERT INTO research_auth.audit_log
                    (recorded_at,actor,action,target,details,previous_hash,entry_hash)
                    VALUES ('now','test','tamper','test','{}',%s,%s)""", ("0" * 64, "1" * 64))
        self.assertEqual(self.db.check()["integrity"], "ok")

    def test_unicode_and_escaped_audit_payloads_are_identical(self):
        summary = 'Évidence / "quotes" \\ newline\n tab\t Kenya — ㎡  '
        request = self.db.create_request(self.reviewer, self.parcel_uid, "source_correction", summary, "sheet:é")
        self.assertEqual(self.db.request_detail(request["id"])["request"]["summary"], summary)
        self.assertEqual(self.db.check()["integrity"], "ok")

    def test_concurrent_login_throttle_commits_eight_failures(self):
        from app.runtime import LoginError, RateLimited
        from app.security import token_hash
        username = "unknown_" + uuid.uuid4().hex

        def fail(_):
            try:
                self.db.login(username, "not-a-valid-password", 3600)
                return "unexpected_success"
            except RateLimited:
                return "limited"
            except LoginError:
                return "denied"

        with ThreadPoolExecutor(max_workers=9) as executor:
            results = list(executor.map(fail, range(9)))
        self.assertEqual(results.count("denied"), 8)
        self.assertEqual(results.count("limited"), 1)
        with self.pool.connection() as conn:
            n = conn.execute("SELECT count(*) AS n FROM research_auth.login_failures WHERE subject_hash=%s",
                             (token_hash(username.casefold()),)).fetchone()["n"]
        self.assertEqual(n, 8)
        self.assertEqual(self.db.check()["integrity"], "ok")

-- Operator-only migration, AFTER postgis_schema.sql. PostgreSQL 14+; no accounts/passwords.
-- Apply as a non-web schema owner. Re-running is transactional and idempotent.
BEGIN;
CREATE SCHEMA IF NOT EXISTS research_auth;
CREATE TABLE IF NOT EXISTS research_auth.metadata (key text PRIMARY KEY, value text NOT NULL);
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM research_auth.metadata WHERE key='schema_version' AND value<>'1') THEN
        RAISE EXCEPTION 'Unsupported research_auth schema version';
    END IF;
END $$;
CREATE TABLE IF NOT EXISTS research_auth.users (
    username text PRIMARY KEY CHECK (username ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{2,63}$'),
    password_hash text NOT NULL CHECK (password_hash ~ '^pbkdf2_sha256\$[0-9]+\$[A-Za-z0-9+/]{32}\$[A-Za-z0-9+/]{43}=$'),
    role text NOT NULL CHECK (role IN ('viewer','reviewer','admin')),
    enabled boolean NOT NULL DEFAULT true,
    created_at text NOT NULL
);
CREATE TABLE IF NOT EXISTS research_auth.sessions (
    token_hash text PRIMARY KEY CHECK (token_hash ~ '^[0-9a-f]{64}$'),
    username text NOT NULL REFERENCES research_auth.users(username),
    created_at double precision NOT NULL CHECK (created_at > 0 AND created_at < 'Infinity'::double precision),
    expires_at double precision NOT NULL CHECK (expires_at > created_at AND expires_at < 'Infinity'::double precision)
);
CREATE INDEX IF NOT EXISTS sessions_expiry ON research_auth.sessions(expires_at);
CREATE TABLE IF NOT EXISTS research_auth.login_budget (
 bucket text PRIMARY KEY,
 window_start double precision NOT NULL,
 attempt_count integer NOT NULL CHECK (attempt_count>0)
);
CREATE TABLE IF NOT EXISTS research_auth.login_failures (
    subject_hash text NOT NULL CHECK (subject_hash ~ '^[0-9a-f]{64}$'),
    occurred_at double precision NOT NULL CHECK (occurred_at > 0 AND occurred_at < 'Infinity'::double precision)
);
CREATE INDEX IF NOT EXISTS login_failures_subject ON research_auth.login_failures(subject_hash,occurred_at);
CREATE TABLE IF NOT EXISTS research_auth.research_requests (
    id text PRIMARY KEY,
    dataset_id text NOT NULL REFERENCES research_data.datasets(dataset_id),
    parcel_uid text NOT NULL,
    request_type text NOT NULL CHECK (request_type IN ('boundary_discrepancy','source_correction','information_request')),
    summary text NOT NULL CHECK (length(summary) BETWEEN 1 AND 2000 AND summary ~ '[^[:space:]]'),
    evidence_ref text CHECK (evidence_ref IS NULL OR length(evidence_ref) <= 1000),
    created_by text NOT NULL REFERENCES research_auth.users(username),
    created_at text NOT NULL,
    UNIQUE (dataset_id,id),
    FOREIGN KEY (dataset_id,parcel_uid) REFERENCES research_data.parcels(dataset_id,uid)
);
CREATE INDEX IF NOT EXISTS research_requests_dataset ON research_auth.research_requests(dataset_id,created_at DESC,id);
CREATE TABLE IF NOT EXISTS research_auth.request_events (
    id bigint PRIMARY KEY,
    dataset_id text NOT NULL REFERENCES research_data.datasets(dataset_id),
    request_id text NOT NULL,
    action text NOT NULL CHECK (action IN ('create','start_review','request_evidence','refer_survey','refer_registrar','close_review')),
    notes text NOT NULL CHECK (length(notes) BETWEEN 1 AND 4000 AND notes ~ '[^[:space:]]'),
    evidence_ref text CHECK (evidence_ref IS NULL OR length(evidence_ref) <= 1000),
    from_status text,
    to_status text NOT NULL CHECK (to_status IN ('submitted','in_review','awaiting_evidence','referred_survey','referred_registrar','closed')),
    actor text NOT NULL REFERENCES research_auth.users(username),
    created_at text NOT NULL,
    FOREIGN KEY (dataset_id,request_id) REFERENCES research_auth.research_requests(dataset_id,id),
    CHECK (action <> 'close_review' OR coalesce(evidence_ref,'') ~ '[^[:space:]]')
);
CREATE SEQUENCE IF NOT EXISTS research_auth.request_events_id_seq OWNED BY research_auth.request_events.id;
CREATE INDEX IF NOT EXISTS request_events_request ON research_auth.request_events(dataset_id,request_id,id);
CREATE TABLE IF NOT EXISTS research_auth.audit_log (
    id bigint PRIMARY KEY,
    recorded_at text NOT NULL,
    actor text NOT NULL,
    action text NOT NULL,
    target text NOT NULL,
    -- Canonical JSON encoded as text preserves byte-for-byte Python hash compatibility.
    details text NOT NULL CHECK (jsonb_typeof(details::jsonb)='object'),
    previous_hash text NOT NULL CHECK (previous_hash ~ '^[0-9a-f]{64}$'),
    entry_hash text NOT NULL UNIQUE CHECK (entry_hash ~ '^[0-9a-f]{64}$')
);
CREATE SEQUENCE IF NOT EXISTS research_auth.audit_log_id_seq OWNED BY research_auth.audit_log.id;

-- SECURITY DEFINER is needed only for row locks/sequence allocation inside guards;
-- the web role has no UPDATE privilege on users or the append-only ledger.
CREATE OR REPLACE FUNCTION research_auth.immutable_ledger() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'Research requests, events and audit are append-only' USING ERRCODE='23514';
END $$;
CREATE OR REPLACE FUNCTION research_auth.validate_request() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    PERFORM 1 FROM research_auth.users
        WHERE username=NEW.created_by AND enabled AND role IN ('reviewer','admin') FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Enabled reviewer role required' USING ERRCODE='23514'; END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION research_auth.request_has_creation() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM research_auth.request_events
                   WHERE dataset_id=NEW.dataset_id AND request_id=NEW.id AND action='create') THEN
        RAISE EXCEPTION 'Research request requires its creation event in the same transaction' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END $$;
CREATE OR REPLACE FUNCTION research_auth.validate_event() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE prior text; request_row research_auth.research_requests%ROWTYPE;
BEGIN
    -- READ COMMITTED gives the query after a waited advisory lock a fresh snapshot.
    -- Higher isolation levels are rejected rather than permitting a stale transition.
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Ledger writes require READ COMMITTED' USING ERRCODE='23514';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('research-request:' || NEW.dataset_id || ':' || NEW.request_id,0));
    SELECT * INTO request_row FROM research_auth.research_requests
        WHERE dataset_id=NEW.dataset_id AND id=NEW.request_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'Unknown request for dataset' USING ERRCODE='23514'; END IF;
    PERFORM 1 FROM research_auth.users
        WHERE username=NEW.actor AND enabled AND role IN ('reviewer','admin') FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Enabled reviewer role required' USING ERRCODE='23514'; END IF;
    SELECT to_status INTO prior FROM research_auth.request_events
        WHERE dataset_id=NEW.dataset_id AND request_id=NEW.request_id ORDER BY id DESC LIMIT 1;
    IF NEW.from_status IS DISTINCT FROM prior THEN
        RAISE EXCEPTION 'Stale review state' USING ERRCODE='23514';
    END IF;
    IF NOT coalesce((
        (NEW.action='create' AND prior IS NULL AND NEW.to_status='submitted') OR
        (NEW.action='start_review' AND prior IN ('submitted','awaiting_evidence','referred_survey','referred_registrar') AND NEW.to_status='in_review') OR
        (NEW.action='request_evidence' AND prior='in_review' AND NEW.to_status='awaiting_evidence') OR
        (NEW.action='refer_survey' AND prior='in_review' AND NEW.to_status='referred_survey') OR
        (NEW.action='refer_registrar' AND prior='in_review' AND NEW.to_status='referred_registrar') OR
        (NEW.action='close_review' AND prior='in_review' AND NEW.to_status='closed')
    ),false) THEN RAISE EXCEPTION 'Invalid research transition' USING ERRCODE='23514'; END IF;
    IF NEW.action='create' AND (NEW.actor IS DISTINCT FROM request_row.created_by OR
        NEW.notes IS DISTINCT FROM request_row.summary OR NEW.evidence_ref IS DISTINCT FROM request_row.evidence_ref OR
        NEW.created_at IS DISTINCT FROM request_row.created_at) THEN
        RAISE EXCEPTION 'Creation event must match its immutable request' USING ERRCODE='23514';
    END IF;
    IF NEW.action='close_review' AND (NOT coalesce(NEW.notes ~ '[^[:space:]]',false) OR
                                    NOT coalesce(NEW.evidence_ref ~ '[^[:space:]]',false)) THEN
        RAISE EXCEPTION 'Closing requires a reason and evidence reference' USING ERRCODE='23514';
    END IF;
    -- Allocate AFTER locking; caller-supplied/default ids cannot reorder history.
    NEW.id := nextval('research_auth.request_events_id_seq'::regclass);
    RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION research_auth.validate_audit() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE previous text; payload text; expected text;
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Ledger writes require READ COMMITTED' USING ERRCODE='23514';
    END IF;
    -- This constant MUST match app.pg_runtime.AUDIT_LOCK. One application-wide chain.
    PERFORM pg_advisory_xact_lock(78193042012341::bigint);
    SELECT entry_hash INTO previous FROM research_auth.audit_log ORDER BY id DESC LIMIT 1;
    previous := coalesce(previous,repeat('0',64));
    -- Sorted keys, no whitespace, UTF-8; matches runtime.canonical(ensure_ascii=False).
    payload := '{"action":' || to_json(NEW.action)::text || ',"actor":' || to_json(NEW.actor)::text ||
               ',"details":' || to_json(NEW.details)::text || ',"recorded_at":' || to_json(NEW.recorded_at)::text ||
               ',"target":' || to_json(NEW.target)::text || '}';
    expected := encode(sha256(convert_to(previous || payload,'UTF8')),'hex');
    IF NEW.previous_hash IS DISTINCT FROM previous OR NEW.entry_hash IS DISTINCT FROM expected THEN
        RAISE EXCEPTION 'Invalid audit hash chain' USING ERRCODE='23514';
    END IF;
    NEW.id := nextval('research_auth.audit_log_id_seq'::regclass);
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS immutable_requests ON research_auth.research_requests;
CREATE TRIGGER immutable_requests BEFORE UPDATE OR DELETE ON research_auth.research_requests
    FOR EACH ROW EXECUTE FUNCTION research_auth.immutable_ledger();
DROP TRIGGER IF EXISTS immutable_requests_truncate ON research_auth.research_requests;
CREATE TRIGGER immutable_requests_truncate BEFORE TRUNCATE ON research_auth.research_requests
    FOR EACH STATEMENT EXECUTE FUNCTION research_auth.immutable_ledger();
DROP TRIGGER IF EXISTS immutable_events ON research_auth.request_events;
CREATE TRIGGER immutable_events BEFORE UPDATE OR DELETE ON research_auth.request_events
    FOR EACH ROW EXECUTE FUNCTION research_auth.immutable_ledger();
DROP TRIGGER IF EXISTS immutable_events_truncate ON research_auth.request_events;
CREATE TRIGGER immutable_events_truncate BEFORE TRUNCATE ON research_auth.request_events
    FOR EACH STATEMENT EXECUTE FUNCTION research_auth.immutable_ledger();
DROP TRIGGER IF EXISTS immutable_audit ON research_auth.audit_log;
CREATE TRIGGER immutable_audit BEFORE UPDATE OR DELETE ON research_auth.audit_log
    FOR EACH ROW EXECUTE FUNCTION research_auth.immutable_ledger();
DROP TRIGGER IF EXISTS immutable_audit_truncate ON research_auth.audit_log;
CREATE TRIGGER immutable_audit_truncate BEFORE TRUNCATE ON research_auth.audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION research_auth.immutable_ledger();
DROP TRIGGER IF EXISTS validate_request ON research_auth.research_requests;
CREATE TRIGGER validate_request BEFORE INSERT ON research_auth.research_requests
    FOR EACH ROW EXECUTE FUNCTION research_auth.validate_request();
DROP TRIGGER IF EXISTS request_has_creation ON research_auth.research_requests;
CREATE CONSTRAINT TRIGGER request_has_creation AFTER INSERT ON research_auth.research_requests
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION research_auth.request_has_creation();
DROP TRIGGER IF EXISTS validate_event ON research_auth.request_events;
CREATE TRIGGER validate_event BEFORE INSERT ON research_auth.request_events
    FOR EACH ROW EXECUTE FUNCTION research_auth.validate_event();
DROP TRIGGER IF EXISTS validate_audit ON research_auth.audit_log;
CREATE TRIGGER validate_audit BEFORE INSERT ON research_auth.audit_log
    FOR EACH ROW EXECUTE FUNCTION research_auth.validate_audit();

INSERT INTO research_auth.metadata(key,value) VALUES ('schema_version','1') ON CONFLICT (key) DO NOTHING;
REVOKE ALL ON SCHEMA research_auth FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA research_auth FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA research_auth FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA research_auth FROM PUBLIC;
ALTER DEFAULT PRIVILEGES IN SCHEMA research_auth REVOKE ALL ON TABLES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES IN SCHEMA research_auth REVOKE ALL ON SEQUENCES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES IN SCHEMA research_auth REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
-- Optional pre-created web role. Never creates a login/default password or grants user provisioning.
-- For a differently named role, the operator must apply these same least-privilege grants.
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='research_app') THEN
        REVOKE ALL ON SCHEMA research_auth FROM research_app;
        REVOKE ALL ON ALL TABLES IN SCHEMA research_auth FROM research_app;
        REVOKE ALL ON ALL SEQUENCES IN SCHEMA research_auth FROM research_app;
        REVOKE ALL ON ALL FUNCTIONS IN SCHEMA research_auth FROM research_app;
        GRANT USAGE ON SCHEMA research_auth TO research_app;
        GRANT SELECT ON research_auth.metadata,research_auth.users,research_auth.research_requests,
            research_auth.request_events,research_auth.audit_log TO research_app;
        GRANT SELECT,INSERT,UPDATE ON research_auth.login_budget TO research_app;
        GRANT SELECT,INSERT,UPDATE,DELETE ON research_auth.sessions,research_auth.login_failures TO research_app;
        GRANT INSERT ON research_auth.research_requests,research_auth.request_events,research_auth.audit_log TO research_app;
        GRANT USAGE ON ALL SEQUENCES IN SCHEMA research_auth TO research_app;
    END IF;
END $$;
COMMENT ON SCHEMA research_auth IS 'Private application authentication and non-authoritative research reviews; not a legal registry.';
COMMIT;

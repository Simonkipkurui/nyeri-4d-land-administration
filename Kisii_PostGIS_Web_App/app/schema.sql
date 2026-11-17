PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users (
  username TEXT PRIMARY KEY,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('viewer','reviewer','admin')),
  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1)),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  username TEXT NOT NULL REFERENCES users(username),
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL CHECK (expires_at > created_at)
);
CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires_at);
CREATE TABLE IF NOT EXISTS login_failures (subject_hash TEXT NOT NULL, occurred_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS login_failures_subject ON login_failures(subject_hash, occurred_at);
CREATE TABLE IF NOT EXISTS research_requests (
  id TEXT PRIMARY KEY,
  parcel_uid TEXT NOT NULL,
  request_type TEXT NOT NULL CHECK (request_type IN ('boundary_discrepancy','source_correction','information_request')),
  summary TEXT NOT NULL CHECK (length(trim(summary)) BETWEEN 1 AND 2000),
  evidence_ref TEXT CHECK (evidence_ref IS NULL OR length(evidence_ref) <= 1000),
  created_by TEXT NOT NULL REFERENCES users(username),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS request_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  request_id TEXT NOT NULL REFERENCES research_requests(id),
  action TEXT NOT NULL CHECK (action IN ('create','start_review','request_evidence','refer_survey','refer_registrar','close_review')),
  notes TEXT NOT NULL CHECK (length(trim(notes)) BETWEEN 1 AND 4000),
  evidence_ref TEXT CHECK (evidence_ref IS NULL OR length(evidence_ref) <= 1000),
  from_status TEXT,
  to_status TEXT NOT NULL CHECK (to_status IN ('submitted','in_review','awaiting_evidence','referred_survey','referred_registrar','closed')),
  actor TEXT NOT NULL REFERENCES users(username),
  created_at TEXT NOT NULL,
  CHECK (action != 'close_review' OR length(trim(coalesce(evidence_ref,''))) > 0)
);
CREATE INDEX IF NOT EXISTS request_events_request ON request_events(request_id,id);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  recorded_at TEXT NOT NULL,
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  target TEXT NOT NULL,
  details TEXT NOT NULL,
  previous_hash TEXT NOT NULL,
  entry_hash TEXT NOT NULL UNIQUE
);
CREATE TRIGGER IF NOT EXISTS immutable_requests_update BEFORE UPDATE ON research_requests
BEGIN SELECT RAISE(ABORT, 'Research requests are append-only'); END;
CREATE TRIGGER IF NOT EXISTS immutable_requests_delete BEFORE DELETE ON research_requests
BEGIN SELECT RAISE(ABORT, 'Research requests are append-only'); END;
CREATE TRIGGER IF NOT EXISTS immutable_events_update BEFORE UPDATE ON request_events
BEGIN SELECT RAISE(ABORT, 'Research events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS immutable_events_delete BEFORE DELETE ON request_events
BEGIN SELECT RAISE(ABORT, 'Research events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS immutable_audit_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'Audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS immutable_audit_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'Audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS validate_event BEFORE INSERT ON request_events
BEGIN
  SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM users WHERE username=NEW.actor AND enabled=1 AND role IN ('reviewer','admin'))
    THEN RAISE(ABORT, 'Reviewer role required') END;
  SELECT CASE WHEN NEW.from_status IS NOT (SELECT to_status FROM request_events WHERE request_id=NEW.request_id ORDER BY id DESC LIMIT 1)
    THEN RAISE(ABORT, 'Stale review state') END;
  SELECT CASE WHEN (
    (NEW.action='create' AND NEW.from_status IS NULL AND NEW.to_status='submitted') OR
    (NEW.action='start_review' AND NEW.from_status IN ('submitted','awaiting_evidence','referred_survey','referred_registrar') AND NEW.to_status='in_review') OR
    (NEW.action='request_evidence' AND NEW.from_status='in_review' AND NEW.to_status='awaiting_evidence') OR
    (NEW.action='refer_survey' AND NEW.from_status='in_review' AND NEW.to_status='referred_survey') OR
    (NEW.action='refer_registrar' AND NEW.from_status='in_review' AND NEW.to_status='referred_registrar') OR
    (NEW.action='close_review' AND NEW.from_status='in_review' AND NEW.to_status='closed')
  ) IS NOT TRUE THEN RAISE(ABORT, 'Invalid research transition') END;
END;

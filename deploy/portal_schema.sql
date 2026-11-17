-- Operator-only, apply to the canonical NYERI DB after postgis_schema.sql / pg_auth.sql.
-- No accounts, passwords, grant mappings, source edits or historical actor rewrites.
BEGIN;
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM research_auth.metadata WHERE key='portal_schema_version' AND value<>'1') THEN
        RAISE EXCEPTION 'Unsupported portal schema version';
    END IF;
END $$;
CREATE TABLE IF NOT EXISTS research_auth.portal_access (
    username text NOT NULL REFERENCES research_auth.users(username),
    study_key text NOT NULL CHECK (study_key IN ('nyeri','kisii')),
    -- Explicit real account in the study DB; intentionally not a cross-database FK.
    actor_username text NOT NULL CHECK (actor_username ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{2,63}$'),
    role_limit text NOT NULL CHECK (role_limit IN ('viewer','reviewer','admin')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(username,study_key)
);
CREATE TABLE IF NOT EXISTS research_auth.portal_feedback (
    id text PRIMARY KEY CHECK (id ~ '^[0-9a-f]{32}$'),
    study_key text NOT NULL CHECK (study_key IN ('nyeri','kisii')),
    dataset_id text NOT NULL CHECK (dataset_id ~ '^[0-9a-f]{64}$'),
    username text NOT NULL REFERENCES research_auth.users(username),
    parcel_uid text CHECK (parcel_uid IS NULL OR length(parcel_uid) BETWEEN 1 AND 200),
    topic text NOT NULL CHECK (length(topic) BETWEEN 1 AND 100 AND topic ~ '[^[:space:]]'),
    text text NOT NULL CHECK (length(text) BETWEEN 1 AND 4000 AND text ~ '[^[:space:]]'),
    evidence_ref text CHECK (evidence_ref IS NULL OR length(evidence_ref)<=1000),
    created_at text NOT NULL
    -- No grant FK: a revoked grant must not force deletion of immutable feedback.
    -- Kisii parcel/dataset identity is validated in its own DB by the API, not a fake central FK.
);
CREATE INDEX IF NOT EXISTS portal_feedback_author ON research_auth.portal_feedback(username,study_key,created_at DESC,id);
CREATE OR REPLACE FUNCTION research_auth.validate_portal_feedback() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    PERFORM 1 FROM research_auth.users WHERE username=NEW.username AND enabled AND role IN ('viewer','reviewer','admin') FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Enabled canonical account required' USING ERRCODE='23514'; END IF;
    PERFORM 1 FROM research_auth.portal_access WHERE username=NEW.username AND study_key=NEW.study_key FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Study grant required' USING ERRCODE='23514'; END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS portal_feedback_validate ON research_auth.portal_feedback;
CREATE TRIGGER portal_feedback_validate BEFORE INSERT ON research_auth.portal_feedback
    FOR EACH ROW EXECUTE FUNCTION research_auth.validate_portal_feedback();
DROP TRIGGER IF EXISTS portal_feedback_immutable ON research_auth.portal_feedback;
CREATE TRIGGER portal_feedback_immutable BEFORE UPDATE OR DELETE ON research_auth.portal_feedback
    FOR EACH ROW EXECUTE FUNCTION research_auth.immutable_ledger();
DROP TRIGGER IF EXISTS portal_feedback_truncate ON research_auth.portal_feedback;
CREATE TRIGGER portal_feedback_truncate BEFORE TRUNCATE ON research_auth.portal_feedback
    FOR EACH STATEMENT EXECUTE FUNCTION research_auth.immutable_ledger();
REVOKE ALL ON research_auth.portal_access,research_auth.portal_feedback FROM PUBLIC;
REVOKE ALL ON FUNCTION research_auth.validate_portal_feedback() FROM PUBLIC;
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='research_app') THEN
        REVOKE ALL ON research_auth.portal_access,research_auth.portal_feedback FROM research_app;
        GRANT SELECT ON research_auth.portal_access TO research_app;
        GRANT SELECT,INSERT ON research_auth.portal_feedback TO research_app;
    END IF;
END $$;
INSERT INTO research_auth.metadata(key,value) VALUES ('portal_schema_version','1') ON CONFLICT(key) DO NOTHING;
COMMENT ON TABLE research_auth.portal_access IS 'Operator-managed canonical-to-source access mappings; effective permissions never exceed source actor permissions.';
COMMENT ON TABLE research_auth.portal_feedback IS 'Append-only research feedback, not parcel edits or legal/government transactions. Read visibility is restricted by the portal to author and authorised study.';
COMMIT;

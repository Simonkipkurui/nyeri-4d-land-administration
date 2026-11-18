-- Operator-only managed-identity migration in the canonical auth database.
-- No source geometry, evidence or historical review/audit rows are changed.
BEGIN;
ALTER TABLE research_auth.users ADD COLUMN IF NOT EXISTS local_login_allowed boolean NOT NULL DEFAULT true;
CREATE TABLE IF NOT EXISTS research_auth.portal_oidc_flows (
    state_hash text PRIMARY KEY CHECK(state_hash ~ '^[0-9a-f]{64}$'),
    binding_hash text NOT NULL CHECK(binding_hash ~ '^[0-9a-f]{64}$'),
    nonce text NOT NULL CHECK(length(nonce) BETWEEN 20 AND 128),
    purpose text NOT NULL DEFAULT 'login' CHECK(purpose IN ('login','logout')),
    previous_session_hash text CHECK(previous_session_hash IS NULL OR previous_session_hash ~ '^[0-9a-f]{64}$'),
    expires_at double precision NOT NULL
);
CREATE TABLE IF NOT EXISTS research_auth.portal_oidc_cache (
    key_hash text PRIMARY KEY CHECK(key_hash ~ '^[0-9a-f]{64}$'),
    body text NOT NULL CHECK(octet_length(body)<=32768),
    expires_at double precision NOT NULL
);
CREATE TABLE IF NOT EXISTS research_auth.portal_oidc_budget (
    bucket text PRIMARY KEY CHECK(bucket IN ('start_minute','start_hour','callback_minute','callback_hour') OR bucket ~ '^start_[0-9a-f]{64}_(minute|hour)$'),
    window_start double precision NOT NULL,
    attempt_count integer NOT NULL CHECK(attempt_count>0)
);
CREATE TABLE IF NOT EXISTS research_auth.portal_oidc_identities (
    issuer text NOT NULL,
    subject text NOT NULL CHECK(length(subject) BETWEEN 1 AND 512),
    username text NOT NULL UNIQUE REFERENCES research_auth.users(username),
    verified_email text NOT NULL CHECK(length(verified_email) BETWEEN 3 AND 320),
    display_name text NOT NULL CHECK(length(display_name) BETWEEN 1 AND 80),
    created_at timestamptz NOT NULL DEFAULT now(),
    last_seen timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(issuer,subject)
);
CREATE TABLE IF NOT EXISTS research_auth.portal_oidc_sessions (
    token_hash text PRIMARY KEY REFERENCES research_auth.sessions(token_hash) ON DELETE CASCADE,
    issuer text NOT NULL,
    subject text NOT NULL,
    FOREIGN KEY(issuer,subject) REFERENCES research_auth.portal_oidc_identities(issuer,subject)
);
CREATE INDEX IF NOT EXISTS portal_oidc_flows_expiry ON research_auth.portal_oidc_flows(expires_at);
CREATE INDEX IF NOT EXISTS portal_oidc_cache_expiry ON research_auth.portal_oidc_cache(expires_at);
CREATE OR REPLACE FUNCTION research_auth.enroll_oidc_identity(
    p_issuer text,p_subject text,p_email text,p_display text,p_unused_hash text
) RETURNS TABLE(username text,role text,display_name text,new_identity boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE canonical_name text;existing_name text;study text;created boolean:=false;policy jsonb;
BEGIN
    IF p_issuer IS DISTINCT FROM (SELECT m.value FROM research_auth.metadata m WHERE m.key='portal_oidc_issuer')
       OR p_issuer IS NULL OR p_subject IS NULL OR length(p_subject) NOT BETWEEN 1 AND 512
       OR p_subject ~ '[[:cntrl:]]' OR p_subject !~ '[^[:space:]]'
       OR p_email IS NULL OR length(p_email) NOT BETWEEN 3 AND 320 OR strpos(p_email,'@')=0
       OR p_display IS NULL OR length(p_display) NOT BETWEEN 1 AND 80
       OR p_unused_hash IS NULL OR length(p_unused_hash)>512 OR p_unused_hash NOT LIKE 'pbkdf2_sha256$%' THEN
        RAISE EXCEPTION 'Managed identity policy rejected' USING ERRCODE='23514';
    END IF;
    canonical_name:='oidc_'||substring(encode(sha256(convert_to(p_issuer||E'\n'||p_subject,'UTF8')),'hex'),1,48);
    PERFORM pg_advisory_xact_lock(hashtextextended('portal-identity:'||canonical_name,0));
    SELECT i.username INTO existing_name FROM research_auth.portal_oidc_identities i
      WHERE i.issuer=p_issuer AND i.subject=p_subject;
    IF FOUND THEN
        IF existing_name<>canonical_name THEN RAISE EXCEPTION 'Managed identity mismatch' USING ERRCODE='23514'; END IF;
        PERFORM 1 FROM research_auth.users u WHERE u.username=canonical_name AND u.enabled FOR SHARE;
        IF NOT FOUND THEN RAISE EXCEPTION 'Managed account is disabled' USING ERRCODE='23514'; END IF;
        UPDATE research_auth.portal_oidc_identities i SET verified_email=p_email,display_name=p_display,last_seen=now()
          WHERE i.issuer=p_issuer AND i.subject=p_subject;
        -- Existing roles and grants are intentionally not reset or re-created.
    ELSE
        IF EXISTS(SELECT 1 FROM research_auth.users u WHERE u.username=canonical_name) THEN
            RAISE EXCEPTION 'Reserved identity collision' USING ERRCODE='23514';
        END IF;
        policy:=(SELECT m.value::jsonb FROM research_auth.metadata m WHERE m.key='portal_oidc_auto_studies');
        IF policy IS NULL OR jsonb_typeof(policy)<>'array' THEN
            RAISE EXCEPTION 'Registration study policy is missing' USING ERRCODE='23514';
        END IF;
        INSERT INTO research_auth.users(username,password_hash,role,enabled,local_login_allowed,created_at)
          VALUES(canonical_name,p_unused_hash,'viewer',true,false,to_char(clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'));
        INSERT INTO research_auth.portal_oidc_identities(issuer,subject,username,verified_email,display_name)
          VALUES(p_issuer,p_subject,canonical_name,p_email,p_display);
        FOR study IN SELECT jsonb_array_elements_text(policy) LOOP
            IF study NOT IN ('nyeri','kisii') THEN RAISE EXCEPTION 'Unknown registration study' USING ERRCODE='23514'; END IF;
            INSERT INTO research_auth.portal_access(username,study_key,actor_username,role_limit)
              VALUES(canonical_name,study,'portal_reader','viewer') ON CONFLICT DO NOTHING;
        END LOOP;
        created:=true;
    END IF;
    RETURN QUERY SELECT u.username,u.role,i.display_name,created
      FROM research_auth.users u JOIN research_auth.portal_oidc_identities i ON i.username=u.username
      WHERE i.issuer=p_issuer AND i.subject=p_subject AND u.enabled;
END $$;
CREATE OR REPLACE FUNCTION research_auth.validate_oidc_session() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    PERFORM 1 FROM research_auth.sessions s JOIN research_auth.portal_oidc_identities i ON i.username=s.username
      WHERE s.token_hash=NEW.token_hash AND i.issuer=NEW.issuer AND i.subject=NEW.subject;
    IF NOT FOUND THEN RAISE EXCEPTION 'Managed session identity mismatch' USING ERRCODE='23514'; END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS portal_oidc_session_identity ON research_auth.portal_oidc_sessions;
CREATE TRIGGER portal_oidc_session_identity BEFORE INSERT ON research_auth.portal_oidc_sessions
  FOR EACH ROW EXECUTE FUNCTION research_auth.validate_oidc_session();
REVOKE ALL ON research_auth.portal_oidc_flows,research_auth.portal_oidc_cache,research_auth.portal_oidc_budget,
  research_auth.portal_oidc_identities,research_auth.portal_oidc_sessions FROM PUBLIC;
REVOKE ALL ON FUNCTION research_auth.enroll_oidc_identity(text,text,text,text,text),research_auth.validate_oidc_session() FROM PUBLIC;
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='research_app') THEN
        REVOKE ALL ON research_auth.portal_oidc_flows,research_auth.portal_oidc_cache,research_auth.portal_oidc_budget,
          research_auth.portal_oidc_identities,research_auth.portal_oidc_sessions FROM research_app;
        GRANT SELECT,INSERT,DELETE ON research_auth.portal_oidc_flows TO research_app;
        GRANT SELECT,INSERT,UPDATE,DELETE ON research_auth.portal_oidc_cache,research_auth.portal_oidc_budget TO research_app;
        GRANT SELECT ON research_auth.portal_oidc_identities TO research_app;
        GRANT SELECT,INSERT ON research_auth.portal_oidc_sessions TO research_app;
        GRANT EXECUTE ON FUNCTION research_auth.enroll_oidc_identity(text,text,text,text,text) TO research_app;
    END IF;
END $$;
INSERT INTO research_auth.metadata(key,value) VALUES('portal_oidc_version','1') ON CONFLICT(key) DO NOTHING;
-- Operator activation separately sets portal_oidc_issuer and portal_oidc_auto_studies.
COMMIT;

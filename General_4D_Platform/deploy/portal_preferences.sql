-- Operator-only migration in the canonical Nyeri auth database.
-- Preferences are per account; this does not alter study grants, sources or ledgers.
BEGIN;
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM research_auth.metadata WHERE key='portal_preferences_version' AND value<>'1') THEN
        RAISE EXCEPTION 'Unsupported portal preferences version';
    END IF;
END $$;
CREATE TABLE IF NOT EXISTS research_auth.portal_preferences (
    username text PRIMARY KEY REFERENCES research_auth.users(username) ON DELETE CASCADE,
    theme text NOT NULL DEFAULT 'system' CHECK (theme IN ('system','light','dark','contrast')),
    map_palette text NOT NULL DEFAULT 'standard' CHECK (map_palette IN ('standard','colour_safe','monochrome')),
    updated_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON research_auth.portal_preferences FROM PUBLIC;
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='research_app') THEN
        REVOKE ALL ON research_auth.portal_preferences FROM research_app;
        GRANT SELECT,INSERT,UPDATE ON research_auth.portal_preferences TO research_app;
    END IF;
END $$;
INSERT INTO research_auth.metadata(key,value) VALUES ('portal_preferences_version','1') ON CONFLICT(key) DO NOTHING;
COMMENT ON TABLE research_auth.portal_preferences IS 'Per-account display preferences, not permissions or cadastral source changes. API access is restricted to the signed-in account.';
COMMIT;

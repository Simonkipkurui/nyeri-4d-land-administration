SET client_min_messages = warning;
-- Self-service accounts: identity (stored as a keyed hash), verified phone, profession requests, one-time codes.
-- Idempotent: applied by deploy/bootstrap.py on every start.
ALTER TABLE app.account ADD COLUMN IF NOT EXISTS account_type text NOT NULL DEFAULT 'individual';
ALTER TABLE app.account ADD COLUMN IF NOT EXISTS id_type text;
ALTER TABLE app.account ADD COLUMN IF NOT EXISTS id_hash text;
ALTER TABLE app.account ADD COLUMN IF NOT EXISTS id_hint text;
ALTER TABLE app.account ADD COLUMN IF NOT EXISTS first_name text;
ALTER TABLE app.account ADD COLUMN IF NOT EXISTS last_name text;
ALTER TABLE app.account ADD COLUMN IF NOT EXISTS birth_year int;
ALTER TABLE app.account ADD COLUMN IF NOT EXISTS phone_verified_at timestamptz;
ALTER TABLE app.account ADD COLUMN IF NOT EXISTS email_verified_at timestamptz;
ALTER TABLE app.account ADD COLUMN IF NOT EXISTS profession text;
ALTER TABLE app.account ADD COLUMN IF NOT EXISTS profession_reg_no text;
ALTER TABLE app.account ADD COLUMN IF NOT EXISTS profession_status text;
ALTER TABLE app.account ADD COLUMN IF NOT EXISTS self_registered boolean NOT NULL DEFAULT false;
CREATE UNIQUE INDEX IF NOT EXISTS account_id_hash_uq ON app.account (id_hash) WHERE id_hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS account_phone_ix ON app.account (phone);
CREATE INDEX IF NOT EXISTS account_email_lower_ix ON app.account (lower(email));

CREATE TABLE IF NOT EXISTS app.verification (
  ver_id text PRIMARY KEY,
  purpose text NOT NULL CHECK (purpose IN ('register', 'reset')),
  user_id int REFERENCES app.account ON DELETE CASCADE,
  payload jsonb NOT NULL DEFAULT '{}',
  phone text NOT NULL,
  code_hash text NOT NULL,
  attempts int NOT NULL DEFAULT 0,
  sends int NOT NULL DEFAULT 1,
  created timestamptz NOT NULL DEFAULT now(),
  expires timestamptz NOT NULL,
  verified_at timestamptz,
  used_at timestamptz);
-- personal details held for an unfinished registration are kept for one day at most
DELETE FROM app.verification WHERE created < now() - interval '1 day';
GRANT SELECT, INSERT, UPDATE, DELETE ON app.verification TO web_app;
GRANT SELECT, INSERT, UPDATE ON app.account TO web_app;
GRANT USAGE ON SEQUENCE app.account_user_id_seq TO web_app;

-- per-deployment key for hashing identity numbers (never leaves the database server and this service)
CREATE TABLE IF NOT EXISTS app.keyring (name text PRIMARY KEY, value text NOT NULL);
INSERT INTO app.keyring VALUES ('id_hash', encode(gen_random_bytes(32), 'hex')) ON CONFLICT (name) DO NOTHING;
GRANT SELECT ON app.keyring TO web_app;

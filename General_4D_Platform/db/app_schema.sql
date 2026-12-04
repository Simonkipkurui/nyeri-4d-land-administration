-- Platform schema: users and roles, service requests, payments, feedback, audit trail.
DROP SCHEMA IF EXISTS app CASCADE; CREATE SCHEMA app;
CREATE TABLE app.role(code text PRIMARY KEY, label text NOT NULL, rank int NOT NULL);
INSERT INTO app.role VALUES ('public','Public visitor',0),('citizen','Registered citizen / landowner',1),('surveyor','Licensed surveyor',2),('registrar','Land registrar',3),('admin','System administrator',4);
CREATE TABLE app.account(user_id serial PRIMARY KEY, username text UNIQUE NOT NULL, display_name text NOT NULL, email text UNIQUE NOT NULL, role text NOT NULL REFERENCES app.role,
  password_hash text NOT NULL, active boolean NOT NULL DEFAULT true, created_at timestamptz NOT NULL DEFAULT now(), failed_logins int NOT NULL DEFAULT 0, locked_until timestamptz);
CREATE TABLE app.fee_schedule(service text PRIMARY KEY, label text NOT NULL, fee_kes numeric NOT NULL, note text);
INSERT INTO app.fee_schedule VALUES
 ('official_search','Official search of a parcel',500,'Illustrative fee for the test platform'),
 ('map_extract','Certified RIM extract (map copy)',1000,'Illustrative fee'),
 ('boundary_query','Boundary query / dispute lodgement',1000,'Illustrative fee'),
 ('amendment_check','Check of a registered amendment against the map',0,'No fee');
CREATE TABLE app.service_request(request_id text PRIMARY KEY, user_id int NOT NULL REFERENCES app.account, service text NOT NULL REFERENCES app.fee_schedule,
  feature_id text NOT NULL REFERENCES gaz.feature, description text, status text NOT NULL DEFAULT 'submitted'
  CHECK (status IN ('submitted','awaiting_payment','paid','in_review','completed','rejected','cancelled')),
  assigned_to int REFERENCES app.account, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(), result jsonb);
CREATE TABLE app.request_event(event_id serial PRIMARY KEY, request_id text NOT NULL REFERENCES app.service_request, at timestamptz NOT NULL DEFAULT now(),
  actor int REFERENCES app.account, from_status text, to_status text NOT NULL, note text);
CREATE TABLE app.payment(payment_id serial PRIMARY KEY, request_id text NOT NULL REFERENCES app.service_request, provider text NOT NULL, bill_ref text UNIQUE NOT NULL,
  amount_kes numeric NOT NULL, status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','paid','failed','expired','reversed')),
  created_at timestamptz NOT NULL DEFAULT now(), paid_at timestamptz, provider_ref text, callback jsonb);
CREATE TABLE app.feedback(feedback_id serial PRIMARY KEY, user_id int NOT NULL REFERENCES app.account, kind text NOT NULL
  CHECK (kind IN ('name_correction','missing_name','attribute_error','geometry_issue','other')), feature_id text REFERENCES gaz.feature, proposed_name text,
  comment text NOT NULL, geom geometry(Geometry,4326), status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','accepted','rejected','applied')),
  reviewer int REFERENCES app.account, decision_note text, created_at timestamptz NOT NULL DEFAULT now(), decided_at timestamptz, applied_ref text);
CREATE TABLE app.audit_log(seq bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT clock_timestamp(), user_id int, role text, action text NOT NULL,
  object_type text, object_id text, details jsonb, prev_hash text NOT NULL, hash text NOT NULL);
CREATE FUNCTION app.audit_hash() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE p text;
BEGIN
  SELECT hash INTO p FROM app.audit_log ORDER BY seq DESC LIMIT 1;
  NEW.prev_hash := coalesce(p, repeat('0', 64));
  NEW.hash := encode(sha256(convert_to(NEW.prev_hash || '|' || NEW.at::text || '|' || coalesce(NEW.user_id::text,'') || '|' || NEW.action || '|' ||
              coalesce(NEW.object_type,'') || '|' || coalesce(NEW.object_id,'') || '|' || coalesce(NEW.details::text,''), 'UTF8')), 'hex');
  RETURN NEW;
END $$;
CREATE TRIGGER audit_chain BEFORE INSERT ON app.audit_log FOR EACH ROW EXECUTE FUNCTION app.audit_hash();
CREATE FUNCTION app.audit_no_change() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'audit log is append-only'; END $$;
CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE ON app.audit_log FOR EACH ROW EXECUTE FUNCTION app.audit_no_change();
CREATE FUNCTION app.audit_verify() RETURNS TABLE(rows bigint, broken_at bigint) LANGUAGE plpgsql AS $$
DECLARE r record; p text := repeat('0', 64); n bigint := 0; h text;
BEGIN
  FOR r IN SELECT * FROM app.audit_log ORDER BY seq LOOP
    n := n + 1;
    h := encode(sha256(convert_to(r.prev_hash || '|' || r.at::text || '|' || coalesce(r.user_id::text,'') || '|' || r.action || '|' ||
         coalesce(r.object_type,'') || '|' || coalesce(r.object_id,'') || '|' || coalesce(r.details::text,''), 'UTF8')), 'hex');
    IF r.prev_hash <> p OR r.hash <> h THEN rows := n; broken_at := r.seq; RETURN NEXT; RETURN; END IF;
    p := r.hash;
  END LOOP;
  rows := n; broken_at := NULL; RETURN NEXT;
END $$;
-- database roles and row-level security: citizens see only their own requests and feedback
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'web_app') THEN CREATE ROLE web_app LOGIN PASSWORD 'web_app_pw'; END IF;
END $$;
GRANT USAGE ON SCHEMA app, gaz, cadastre TO web_app;
GRANT SELECT ON ALL TABLES IN SCHEMA gaz, cadastre TO web_app;
GRANT INSERT ON gaz.name TO web_app; GRANT USAGE ON ALL SEQUENCES IN SCHEMA gaz TO web_app;
GRANT INSERT ON cadastre.la_spatialunit_version TO web_app; GRANT USAGE ON ALL SEQUENCES IN SCHEMA cadastre TO web_app;
GRANT SELECT, INSERT, UPDATE ON app.account, app.service_request, app.request_event, app.payment, app.feedback TO web_app;
GRANT SELECT ON app.role, app.fee_schedule TO web_app; GRANT SELECT, INSERT ON app.audit_log TO web_app; GRANT USAGE ON ALL SEQUENCES IN SCHEMA app TO web_app;
GRANT EXECUTE ON FUNCTION app.audit_verify() TO web_app;
ALTER TABLE app.service_request ENABLE ROW LEVEL SECURITY; ALTER TABLE app.feedback ENABLE ROW LEVEL SECURITY; ALTER TABLE app.payment ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.request_event ENABLE ROW LEVEL SECURITY;
CREATE POLICY own_or_staff ON app.service_request USING (user_id = nullif(current_setting('app.user_id', true), '')::int OR current_setting('app.role', true) IN ('surveyor','registrar','admin'))
  WITH CHECK (user_id = nullif(current_setting('app.user_id', true), '')::int OR current_setting('app.role', true) IN ('registrar','admin'));
CREATE POLICY own_or_staff ON app.feedback USING (user_id = nullif(current_setting('app.user_id', true), '')::int OR current_setting('app.role', true) IN ('surveyor','registrar','admin'))
  WITH CHECK (user_id = nullif(current_setting('app.user_id', true), '')::int OR current_setting('app.role', true) IN ('surveyor','registrar','admin'));
CREATE POLICY via_request ON app.payment USING (EXISTS (SELECT 1 FROM app.service_request r WHERE r.request_id = payment.request_id));
CREATE POLICY via_request ON app.request_event USING (EXISTS (SELECT 1 FROM app.service_request r WHERE r.request_id = request_event.request_id));
CREATE INDEX ON app.service_request(user_id); CREATE INDEX ON app.feedback(status); CREATE INDEX ON app.audit_log(object_type, object_id);

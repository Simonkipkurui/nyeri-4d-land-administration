-- Objective Three, national readiness: features drawn from the worldwide review for use of the platform across Kenya.
-- 1) Kenya Unique Parcel Identifier (KE-UPI) with an ISO 7064 MOD 97-10 check, after Rwanda's UPI and India's ULPIN
-- 2) SMS / USSD channel: phone watch list and an SMS outbox (cf. Rwanda *651# and SMS alerts, eCitizen *2222#)
-- 3) Data Protection Act 2019: consent record, data-subject requests
-- 4) service charter targets for requests (cf. Ghana's one-month target, Indonesia's application tracking)
-- 5) recurring (seasonal) rights, after the pastoral spatio-temporal rights proposed for the Kenyan LADM profile
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ---------- 1. KE-UPI ----------
CREATE TABLE IF NOT EXISTS ladm.ke_county (code char(3) PRIMARY KEY, name text UNIQUE NOT NULL);
INSERT INTO ladm.ke_county VALUES
 ('001','Mombasa'),('002','Kwale'),('003','Kilifi'),('004','Tana River'),('005','Lamu'),('006','Taita-Taveta'),('007','Garissa'),('008','Wajir'),
 ('009','Mandera'),('010','Marsabit'),('011','Isiolo'),('012','Meru'),('013','Tharaka-Nithi'),('014','Embu'),('015','Kitui'),('016','Machakos'),
 ('017','Makueni'),('018','Nyandarua'),('019','Nyeri'),('020','Kirinyaga'),('021','Murang''a'),('022','Kiambu'),('023','Turkana'),('024','West Pokot'),
 ('025','Samburu'),('026','Trans Nzoia'),('027','Uasin Gishu'),('028','Elgeyo-Marakwet'),('029','Nandi'),('030','Baringo'),('031','Laikipia'),
 ('032','Nakuru'),('033','Narok'),('034','Kajiado'),('035','Kericho'),('036','Bomet'),('037','Kakamega'),('038','Vihiga'),('039','Bungoma'),
 ('040','Busia'),('041','Siaya'),('042','Kisumu'),('043','Homa Bay'),('044','Migori'),('045','Kisii'),('046','Nyamira'),('047','Nairobi')
ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS ladm.ke_section_code (
  town text NOT NULL, block text NOT NULL, county char(3) NOT NULL REFERENCES ladm.ke_county, section char(3) NOT NULL, block_no char(2) NOT NULL,
  section_name text NOT NULL, block_name text NOT NULL, PRIMARY KEY (town, block), UNIQUE (county, section, block_no));
INSERT INTO ladm.ke_section_code VALUES
 ('Nyeri','I','019','001','01','Old Nyeri Town','Old Nyeri Town Block I'),
 ('Nyeri','II','019','001','02','Old Nyeri Town','Old Nyeri Town Block II'),
 ('Nyeri','III','019','001','03','Old Nyeri Town','Old Nyeri Town Block III'),
 ('Nyeri','M1','019','002','01','Nyeri Municipality','Nyeri Municipality Block 1'),
 ('Nyeri','M4','019','002','04','Nyeri Municipality','Nyeri Municipality Block 4'),
 ('Nyeri','M11','019','002','11','Nyeri Municipality','Nyeri Municipality Block 11'),
 ('Nyeri','M12','019','002','12','Nyeri Municipality','Nyeri Municipality Block 12'),
 ('Kisii','I','045','001','01','Kisii Municipality','Kisii Municipality Block I'),
 ('Kisii','II','045','001','02','Kisii Municipality','Kisii Municipality Block II'),
 ('Kisii','III','045','001','03','Kisii Municipality','Kisii Municipality Block III'),
 ('Kisii','IV','045','001','04','Kisii Municipality','Kisii Municipality Block IV'),
 ('Kitale','Gatua','026','001','13','Kitale Municipality','Kitale Municipality Block 13'),
 ('Kitale','Bikeke','026','002','13','Waitaluk Mabonde','Waitaluk Mabonde Block 13')
ON CONFLICT DO NOTHING;

-- ISO 7064 MOD 97-10 check digits over a numeric string (detects all single substitutions and adjacent transpositions)
CREATE OR REPLACE FUNCTION ladm.mod97_check(p text) RETURNS char(2) LANGUAGE sql IMMUTABLE STRICT AS
$$ SELECT lpad((98 - ((p || '00')::numeric % 97))::int::text, 2, '0') $$;
CREATE OR REPLACE FUNCTION ladm.ke_upi(p_county char(3), p_section char(3), p_block char(2), p_parcel int) RETURNS text LANGUAGE sql IMMUTABLE STRICT AS
$$ SELECT p_county || '-' || p_section || '-' || p_block || '-' || lpad(p_parcel::text, 6, '0') || '-' ||
          ladm.mod97_check(p_county || p_section || p_block || lpad(p_parcel::text, 6, '0')) $$;
CREATE OR REPLACE FUNCTION ladm.ke_upi_valid(p text) RETURNS boolean LANGUAGE sql IMMUTABLE STRICT AS
$$ SELECT p ~ '^\d{3}-\d{3}-\d{2}-\d{6}-\d{2}$' AND ((replace(p, '-', ''))::numeric % 97) = 1 $$;
CREATE OR REPLACE VIEW ladm.ke_parcel_upi AS
 SELECT DISTINCT ON (v.town, v.block, v.parcel_no) ladm.ke_upi(s.county, s.section, s.block_no, v.parcel_no) AS upi,
        'P-' || CASE v.town WHEN 'Nyeri' THEN 'NY' WHEN 'Kisii' THEN 'KS' ELSE 'KT' END || '-' || v.block || '-' || v.parcel_no AS feature_id,
        v.town, v.block, v.parcel_no, s.block_name, c.name AS county
   FROM cadastre.la_spatialunit_version v JOIN ladm.ke_section_code s USING (town, block) JOIN ladm.ke_county c ON c.code = s.county
  WHERE v.kind <> 'proposed'
  ORDER BY v.town, v.block, v.parcel_no;

-- ---------- 2. SMS / USSD ----------
CREATE TABLE IF NOT EXISTS app.sms_watch (
  phone text NOT NULL CHECK (phone ~ '^\+2547\d{8}$|^\+2541\d{8}$'), feature_id text NOT NULL REFERENCES gaz.feature, lang text NOT NULL DEFAULT 'en' CHECK (lang IN ('en','sw')),
  created timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (phone, feature_id));
CREATE TABLE IF NOT EXISTS app.sms_outbox (
  sms_id bigserial PRIMARY KEY, phone text NOT NULL, message text NOT NULL CHECK (length(message) <= 160), feature_id text, kind text, ref text,
  created timestamptz NOT NULL DEFAULT now(), sent_at timestamptz, provider_ref text);
CREATE TABLE IF NOT EXISTS app.ussd_session (
  session_id text PRIMARY KEY, phone text NOT NULL, lang text NOT NULL DEFAULT 'en', started timestamptz NOT NULL DEFAULT now(), last_seen timestamptz NOT NULL DEFAULT now(), steps int NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS sms_watch_feature ON app.sms_watch (feature_id);
-- web and SMS watchers are both told; SMS text is kept within one 160-character segment
CREATE OR REPLACE FUNCTION app.notify_watchers(p_feature text, p_kind text, p_message text, p_ref text, p_actor int)
RETURNS int LANGUAGE plpgsql SECURITY DEFINER SET search_path = app, public AS $$
DECLARE n int; m int;
BEGIN
  INSERT INTO app.notification (user_id, feature_id, kind, message, ref)
    SELECT user_id, p_feature, p_kind, p_message, p_ref FROM app.watch WHERE feature_id = p_feature AND user_id IS DISTINCT FROM p_actor;
  GET DIAGNOSTICS n = ROW_COUNT;
  INSERT INTO app.sms_outbox (phone, message, feature_id, kind, ref)
    SELECT phone, left(CASE lang WHEN 'sw' THEN 'Ardhi: ' || CASE p_kind WHEN 'request.lodged' THEN 'ombi limewasilishwa kuhusu ' WHEN 'request.completed' THEN 'ombi limekamilika kuhusu '
                                                     WHEN 'feedback.decided' THEN 'ripoti imeamuliwa kuhusu ' ELSE 'tukio kuhusu ' END || p_feature || '. Ref ' || coalesce(p_ref, '-') || '. STOP ' || p_feature
                              ELSE 'Land alert: ' || p_message || '. Ref ' || coalesce(p_ref, '-') || '. Reply STOP ' || p_feature END, 160),
           p_feature, p_kind, p_ref FROM app.sms_watch WHERE feature_id = p_feature;
  GET DIAGNOSTICS m = ROW_COUNT;
  RETURN n + m;
END $$;

-- ---------- 3. Data Protection Act 2019 ----------
ALTER TABLE app.account ADD COLUMN IF NOT EXISTS consent_version text;
ALTER TABLE app.account ADD COLUMN IF NOT EXISTS consent_at timestamptz;
ALTER TABLE app.account ADD COLUMN IF NOT EXISTS phone text;
ALTER TABLE app.account ADD COLUMN IF NOT EXISTS lang text NOT NULL DEFAULT 'en';
CREATE TABLE IF NOT EXISTS app.dsr (
  dsr_id serial PRIMARY KEY, user_id int NOT NULL REFERENCES app.account, kind text NOT NULL CHECK (kind IN ('access','rectification','erasure','objection')),
  status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','completed','refused')), note text, created timestamptz NOT NULL DEFAULT now(), decided timestamptz, decision_note text);
ALTER TABLE app.dsr ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS own_or_admin ON app.dsr;
CREATE POLICY own_or_admin ON app.dsr USING (user_id = nullif(current_setting('app.user_id', true), '')::int OR current_setting('app.role', true) = 'admin')
  WITH CHECK (user_id = nullif(current_setting('app.user_id', true), '')::int OR current_setting('app.role', true) = 'admin');

-- ---------- 4. service charter ----------
ALTER TABLE app.fee_schedule ADD COLUMN IF NOT EXISTS target_days int;
UPDATE app.fee_schedule SET target_days = CASE service WHEN 'official_search' THEN 1 WHEN 'map_extract' THEN 3 WHEN 'boundary_query' THEN 30 ELSE 7 END WHERE target_days IS NULL;
ALTER TABLE app.fee_schedule ADD COLUMN IF NOT EXISTS label_sw text;
UPDATE app.fee_schedule SET label_sw = CASE service WHEN 'official_search' THEN 'Upekuzi rasmi wa kipande' WHEN 'map_extract' THEN 'Nakala ya ramani (RIM) iliyothibitishwa'
  WHEN 'boundary_query' THEN 'Swali au mzozo wa mpaka' ELSE 'Ukaguzi wa marekebisho dhidi ya ramani' END;

-- ---------- 5. recurring (seasonal) rights ----------
-- A right that recurs every year inside its overall validity, e.g. dry-season grazing or water access across registered land.
CREATE TABLE IF NOT EXISTS ladm.ke_recurringright (
  right_id text PRIMARY KEY, right_type text NOT NULL CHECK (right_type IN ('grazing','water_access','passage','cultivation','other')),
  holder text NOT NULL, holder_type text NOT NULL CHECK (holder_type IN ('community','group','person')),
  season_start char(5) NOT NULL CHECK (season_start ~ '^\d{2}-\d{2}$'), season_end char(5) NOT NULL CHECK (season_end ~ '^\d{2}-\d{2}$'),
  valid_time daterange NOT NULL, recorded_time tstzrange NOT NULL DEFAULT tstzrange(now(), NULL), source text, g geometry(MultiPolygon, 4326) NOT NULL, test_fixture boolean NOT NULL DEFAULT false);
CREATE INDEX IF NOT EXISTS ke_recurringright_g ON ladm.ke_recurringright USING gist (g);
-- active on day d: inside the overall validity, recorded as known at k, and inside the season (seasons may cross the new year)
CREATE OR REPLACE FUNCTION ladm.in_season(d date, s char(5), e char(5)) RETURNS boolean LANGUAGE sql IMMUTABLE STRICT AS
$$ SELECT CASE WHEN s <= e THEN to_char(d, 'MM-DD') BETWEEN s AND e ELSE to_char(d, 'MM-DD') >= s OR to_char(d, 'MM-DD') <= e END $$;
CREATE OR REPLACE FUNCTION ladm.rights_active(d date, k timestamptz DEFAULT now()) RETURNS SETOF ladm.ke_recurringright LANGUAGE sql STABLE AS
$$ SELECT * FROM ladm.ke_recurringright WHERE valid_time @> d AND recorded_time @> k AND ladm.in_season(d, season_start, season_end) $$;

GRANT USAGE ON SCHEMA ladm TO web_app;
GRANT SELECT ON ALL TABLES IN SCHEMA ladm TO web_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON app.sms_watch TO web_app;
GRANT SELECT, INSERT, UPDATE ON app.sms_outbox, app.ussd_session, app.dsr TO web_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA app TO web_app;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA ladm TO web_app;
-- request status for USSD/SMS tracking: answered only when the phone is the one on the requester's account
CREATE OR REPLACE FUNCTION app.request_status_for_phone(p_request text, p_phone text)
RETURNS TABLE(request_id text, status text, created_at timestamptz) LANGUAGE sql STABLE SECURITY DEFINER SET search_path = app, public AS
$$ SELECT r.request_id, r.status, r.created_at FROM app.service_request r JOIN app.account a USING (user_id) WHERE r.request_id = p_request AND a.phone = p_phone AND a.active $$;
GRANT EXECUTE ON FUNCTION app.request_status_for_phone(text, text) TO web_app;

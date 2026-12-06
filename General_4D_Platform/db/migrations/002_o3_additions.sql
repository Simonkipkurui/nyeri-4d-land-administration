SET client_min_messages = warning;
-- Objective 3 additions drawn from comparable platforms (December 2026). Idempotent: applied by deploy/bootstrap.py on every start.
-- 1 EO discrepancy flags from Objective 2, routed as in the methodology flowchart (general -> registrar review, fixed -> survey verification)
-- 2 RIM sheet scans with georeferencing (IIIF Image API + Georeference Annotation)
-- 6 verifiable research extracts (W3C Verifiable Credentials 2.0, Ed25519)
-- 7 LandVoc / AGROVOC term mapping for the English and Kiswahili interface
-- 8 spatial plan information after ISO 19152-5:2025 (plans, plan blocks, plan units) and parcel restrictions
-- 9 social tenure relationships for non-formal claims (STDM, continuum of land rights)
-- 10 sketch maps aligned to the map
-- 11 national addresses (National Addressing System, when enacted)

-- ---------------- 1 EO discrepancy flags ----------------
CREATE TABLE IF NOT EXISTS cadastre.eo_flag (
  flag_id serial PRIMARY KEY,
  o2_uid text UNIQUE NOT NULL,                  -- source representation in the Objective 2 dataset
  town text NOT NULL,
  feature_id text NOT NULL,                     -- parcel in the gazetteer (matched by area overlap)
  source_note text,                             -- boundary note carried by the source map (not a legal classification)
  boundary_type text NOT NULL DEFAULT 'unconfirmed' CHECK (boundary_type IN ('general', 'fixed', 'unconfirmed')),
  route text NOT NULL DEFAULT 'type_assessment' CHECK (route IN ('type_assessment', 'registrar_review', 'survey_verification')),
  signal jsonb NOT NULL,                        -- valid pixels, changed fraction, mean NDVI change, coverage
  overlap_o2 real, overlap_o3 real,             -- shares of the two outlines that overlap
  status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'no_change', 'change_confirmed', 'boundary_determined', 'survey_verified', 'survey_not_verified', 'dismissed')),
  decided_by int REFERENCES app.account, decided_at timestamptz, decision_note text, evidence_ref text,
  created timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS eo_flag_feature_ix ON cadastre.eo_flag (feature_id);
CREATE INDEX IF NOT EXISTS eo_flag_route_ix ON cadastre.eo_flag (route, status);
CREATE TABLE IF NOT EXISTS cadastre.eo_flag_event (
  event_id serial PRIMARY KEY, flag_id int NOT NULL REFERENCES cadastre.eo_flag ON DELETE CASCADE,
  at timestamptz NOT NULL DEFAULT now(), actor int REFERENCES app.account, action text NOT NULL,
  from_value text, to_value text, note text);
-- the dated image pairs behind each town's flags (Objective 2 epoch files)
CREATE TABLE IF NOT EXISTS cadastre.eo_epoch (
  town text PRIMARY KEY, method text NOT NULL, first_dates date[] NOT NULL, second_dates date[] NOT NULL, threshold real NOT NULL, grid_m int NOT NULL);
INSERT INTO cadastre.eo_epoch VALUES
 ('Nyeri', 'Sentinel-2 L2A per-band median of clear observations (>= 2 clear dates); NDVI absolute change threshold per 10 m pixel; parcel flagged when changed pixels exceed the screen',
  ARRAY['2020-02-03','2020-02-08','2020-02-28']::date[], ARRAY['2025-01-07','2025-02-21','2025-03-03']::date[], 0.2, 10),
 ('Kisii', 'Sentinel-2 L2A per-band median of clear observations (>= 2 clear dates); NDVI absolute change threshold per 10 m pixel; parcel flagged when changed pixels exceed the screen',
  ARRAY['2020-01-07','2020-02-11','2020-02-16']::date[], ARRAY['2025-01-05','2025-02-19','2025-03-01']::date[], 0.2, 10)
ON CONFLICT (town) DO UPDATE SET first_dates = EXCLUDED.first_dates, second_dates = EXCLUDED.second_dates;

-- ---------------- 2 RIM sheet scans ----------------
CREATE TABLE IF NOT EXISTS gaz.rim_image (
  sheet_id text PRIMARY KEY,                    -- the rim_sheet feature in the gazetteer, e.g. SHT-NY-Block_12_Sheet_1
  title text NOT NULL,
  image bytea NOT NULL,                         -- JPEG kept at most 6000 px on the long side
  width int NOT NULL, height int NOT NULL,      -- of the stored image
  orig_width int NOT NULL, orig_height int NOT NULL,
  crs int NOT NULL,                             -- EPSG code of the world file / control points (e.g. 21037 Arc 1960 / UTM 37S)
  affine float8[] NOT NULL,                     -- x = a*col + b*row + c ; y = d*col + e*row + f (stored-image pixels, pixel centre convention)
  gcps jsonb NOT NULL DEFAULT '[]',             -- control points used for the fit, with residuals in metres
  rms_m real,                                   -- root-mean-square residual of the fit (0 for a world file)
  method text NOT NULL,                         -- 'world_file' or 'control_points'
  footprint geometry(Polygon, 4326),
  source text, uploaded_by int REFERENCES app.account, uploaded_at timestamptz NOT NULL DEFAULT now());

-- ---------------- 6 verifiable research extracts ----------------
INSERT INTO app.keyring VALUES ('vc_ed25519_seed', encode(gen_random_bytes(32), 'hex')) ON CONFLICT (name) DO NOTHING;
CREATE TABLE IF NOT EXISTS app.extract (
  code text PRIMARY KEY,                        -- short code printed on the extract, checked by web, USSD or SMS
  feature_id text NOT NULL, upi text,
  issued_at timestamptz NOT NULL DEFAULT now(), issued_by int REFERENCES app.account,
  credential jsonb NOT NULL, credential_hash text NOT NULL, state_hash text NOT NULL,
  revoked_at timestamptz, revoked_reason text);
CREATE INDEX IF NOT EXISTS extract_feature_ix ON app.extract (feature_id);

-- ---------------- 7 LandVoc term mapping ----------------
CREATE TABLE IF NOT EXISTS app.term (
  term_key text PRIMARY KEY, en text NOT NULL, sw_platform text,
  landvoc_uri text, landvoc_en text, landvoc_sw text,
  match text NOT NULL CHECK (match IN ('exact', 'close', 'broader', 'none')),
  review_status text NOT NULL DEFAULT 'machine_lookup' CHECK (review_status IN ('machine_lookup', 'approved', 'needs_review')),
  note text, reviewed_by int REFERENCES app.account, reviewed_at timestamptz);
-- concept URIs and labels from the AGROVOC/LandVoc REST service, looked up on 2026-12-04; to be confirmed by a professional translator
INSERT INTO app.term(term_key, en, sw_platform, landvoc_uri, landvoc_en, landvoc_sw, match, note) VALUES
 ('subdivision', 'subdivision', 'ugawaji', 'http://aims.fao.org/aos/agrovoc/c_a79c0bb8', 'land subdivision', 'ugawanyaji wa ardhi', 'exact', NULL),
 ('amalgamation', 'amalgamation', 'uunganishaji', 'http://aims.fao.org/aos/agrovoc/c_4173', 'land consolidation', 'uimarishaji wa ardhi', 'close', 'LandVoc consolidation is broader than parcel amalgamation; its Kiswahili label reads as "strengthening" and needs review'),
 ('registration', 'land registration', 'usajili', 'http://aims.fao.org/aos/agrovoc/c_9000098', 'land registration', 'usajili wa ardhi', 'exact', NULL),
 ('register', 'land register', 'rejista ya ardhi', 'http://aims.fao.org/aos/agrovoc/c_a72beecd', 'land register', 'kitabu cha usajili wa ardhi', 'exact', NULL),
 ('records', 'land records', 'kumbukumbu za ardhi', 'http://aims.fao.org/aos/agrovoc/c_32a959b0', 'land records', 'rekodi ya ardhi', 'exact', NULL),
 ('freehold', 'freehold', 'umiliki huru', 'http://aims.fao.org/aos/agrovoc/c_b972e0ea', 'freehold', 'umiliki huru wa ardhi (umiliki wa ardhi usio na masharti)', 'exact', NULL),
 ('leasehold', 'leasehold', 'ukodishaji wa muda mrefu', 'http://aims.fao.org/aos/agrovoc/c_d80e0cd0', 'leaseholds', 'shamba lililopangishwa', 'exact', 'LandVoc Kiswahili label means "leased farm"; too narrow for urban leaseholds'),
 ('tenure', 'land tenure', 'umiliki wa ardhi', 'http://aims.fao.org/aos/agrovoc/c_12069', 'land tenure', 'kumiliki ardhi', 'exact', NULL),
 ('customary', 'customary tenure', 'umiliki wa kimila', 'http://aims.fao.org/aos/agrovoc/c_56c34d4d', 'customary tenure', 'umiliki wa kimila', 'exact', NULL),
 ('informal', 'informal tenure', 'umiliki usio rasmi', 'http://aims.fao.org/aos/agrovoc/c_bd898e7e', 'informal tenure regimes', NULL, 'close', 'no Kiswahili label found in the lookup'),
 ('tenure_security', 'tenure security', 'usalama wa umiliki', 'http://aims.fao.org/aos/agrovoc/c_7fc44e33', 'tenure security', 'usalama wa umiliki wa ardhi', 'exact', NULL),
 ('rights', 'land rights', 'haki za ardhi', 'http://aims.fao.org/aos/agrovoc/c_37898', 'land rights', 'haki za ardhi', 'exact', NULL),
 ('community_rights', 'community land rights', 'haki za ardhi ya jamii', 'http://aims.fao.org/aos/agrovoc/c_ff890f6b', 'community land rights', 'haki za ardhi ya jamii', 'exact', NULL),
 ('pastoral_rights', 'pastoral land rights', 'haki za ardhi ya wafugaji', 'http://aims.fao.org/aos/agrovoc/c_4d6b6100', 'pastoral land rights', 'haki za ardhi ya wafugaji', 'exact', NULL),
 ('continuum', 'continuum of land rights', 'mwendelezo wa haki za ardhi', 'http://aims.fao.org/aos/agrovoc/c_ffd74ae5', 'continuum of land rights', 'mwendelezo katika haki za ardhi', 'exact', NULL),
 ('survey', 'land survey', 'upimaji', 'http://aims.fao.org/aos/agrovoc/c_3f55b7d6', 'land surveying', 'upimaji wa ardhi', 'exact', NULL),
 ('surveyor', 'surveyor', 'mpima ardhi', 'http://aims.fao.org/aos/agrovoc/c_26e30c73', 'surveyors', NULL, 'exact', 'no Kiswahili label found in the lookup'),
 ('cadastre', 'cadastre', 'kadastra', 'http://aims.fao.org/aos/agrovoc/c_1177', 'cadastres', 'kadastresi', 'exact', 'spelling differs from the platform (kadastra)'),
 ('cadastral_map', 'registry index map', 'ramani ya usajili', 'http://aims.fao.org/aos/agrovoc/c_fdee7675', 'cadastral maps', 'ramani ya kadastrol', 'close', 'a RIM is a kind of cadastral map; LandVoc Kiswahili spelling needs review'),
 ('parcel', 'parcel', 'kipande', 'http://aims.fao.org/aos/agrovoc/c_2ee25bd9', 'parcel plan', 'mpango wa sehemu ya ardhi', 'broader', 'no LandVoc concept for a land parcel itself was found; parcel plan is the nearest'),
 ('boundary', 'boundary', 'mpaka', 'http://aims.fao.org/aos/agrovoc/c_15686', 'boundaries', NULL, 'close', 'AGROVOC boundaries is general, not specific to cadastral boundaries'),
 ('title', 'land title', 'hati miliki', 'http://aims.fao.org/aos/agrovoc/c_119678e7', 'land titling', 'umilikishaji wa haki miliki za ardhi', 'close', 'LandVoc has titling (the process), not the title document'),
 ('transfer', 'transfer', 'uhamisho', 'http://aims.fao.org/aos/agrovoc/c_4181', 'land transfers', 'uhamishaji wa ardhi', 'exact', NULL),
 ('lease', 'lease', 'ukodishaji', 'http://aims.fao.org/aos/agrovoc/c_331068', 'land leases', 'kukodisha ardhi', 'exact', NULL),
 ('public_land', 'public land', 'ardhi ya umma', 'http://aims.fao.org/aos/agrovoc/c_1782', 'public land', 'ardhi ya umma', 'exact', NULL),
 ('dispute', 'land dispute', 'mgogoro wa ardhi', 'http://aims.fao.org/aos/agrovoc/c_1ada969a', 'land dispute', 'bishana ya ardhi', 'exact', NULL),
 ('land_use_planning', 'land-use planning', 'mipango ya matumizi ya ardhi', 'http://aims.fao.org/aos/agrovoc/c_37899', 'land-use planning', 'upangaji wa matumizi ardhi', 'exact', NULL),
 ('land_use', 'land use', 'matumizi ya ardhi', 'http://aims.fao.org/aos/agrovoc/c_4182', 'land use', 'matumizi ya ardhi', 'exact', NULL),
 ('encroachment', 'encroachment', 'uvamizi', 'http://aims.fao.org/aos/agrovoc/c_a245096c', 'encroachment', NULL, 'exact', 'no Kiswahili label found in the lookup'),
 ('lis', 'land information system', 'mfumo wa taarifa za ardhi', 'http://aims.fao.org/aos/agrovoc/c_9000096', 'land information systems', 'mifumo ya taarifa za ardhi', 'exact', NULL),
 ('ladm', 'Land Administration Domain Model', 'LADM', 'http://aims.fao.org/aos/agrovoc/c_1abcaf51', 'Land Administration Domain Model', 'Mfano wa Kikoa cha Utawala wa Ardhi', 'exact', NULL),
 ('valuation', 'land valuation', 'tathmini ya thamani ya ardhi', 'http://aims.fao.org/aos/agrovoc/c_72dd6860', 'land valuation', 'ukadiriaji wa thamani ya ardhi', 'exact', NULL),
 ('resurvey', 'resurvey', 'upimaji upya', NULL, NULL, NULL, 'none', 'no LandVoc concept found'),
 ('caution', 'caution (registry entry)', 'tahadhari', NULL, NULL, NULL, 'none', 'Kenyan registry term; no LandVoc concept found'),
 ('easement', 'easement', 'haki ya njia', NULL, NULL, NULL, 'none', 'no LandVoc concept found'),
 ('official_search', 'official search', 'upekuzi rasmi', NULL, NULL, NULL, 'none', 'Kenyan registry service; no LandVoc concept found'),
 ('block', 'registration block', 'block ya usajili', NULL, NULL, NULL, 'none', 'Kenyan registration unit; no LandVoc concept found')
ON CONFLICT (term_key) DO NOTHING;

-- ---------------- 8 spatial plan information (ISO 19152-5) ----------------
CREATE TABLE IF NOT EXISTS ladm.sp_spatialplan (
  plan_id text PRIMARY KEY, title text NOT NULL,
  plan_level text NOT NULL CHECK (plan_level IN ('national', 'county', 'local', 'reserve_declaration')),
  plan_type text NOT NULL,                      -- e.g. local physical and land use development plan, zoning plan, gazetted reserve
  authority text NOT NULL, approval_ref text, approved_on date,
  status text NOT NULL DEFAULT 'approved' CHECK (status IN ('draft', 'approved', 'superseded', 'test')),
  valid_time daterange NOT NULL DEFAULT daterange(NULL, NULL), recorded_time tstzrange NOT NULL DEFAULT tstzrange(now(), NULL),
  source_doc text NOT NULL, created_by int REFERENCES app.account);
CREATE TABLE IF NOT EXISTS ladm.sp_planblock (
  block_id text PRIMARY KEY, plan_id text NOT NULL REFERENCES ladm.sp_spatialplan ON DELETE CASCADE,
  label text NOT NULL, function text, g geometry(MultiPolygon, 4326));
CREATE TABLE IF NOT EXISTS ladm.sp_planunit (
  unit_id text PRIMARY KEY, plan_id text NOT NULL REFERENCES ladm.sp_spatialplan ON DELETE CASCADE,
  block_id text REFERENCES ladm.sp_planblock ON DELETE SET NULL,
  label text NOT NULL,
  function text NOT NULL,                       -- assigned use, e.g. residential, commercial, public purpose, riparian reserve
  restriction_type text NOT NULL CHECK (restriction_type IN ('land_use_zone', 'riparian_reserve', 'road_reserve', 'wayleave', 'building_line', 'heritage', 'other')),
  restriction_text text NOT NULL, min_plot_m2 numeric, max_coverage numeric, max_floors int,
  valid_time daterange NOT NULL DEFAULT daterange(NULL, NULL), recorded_time tstzrange NOT NULL DEFAULT tstzrange(now(), NULL),
  g geometry(MultiPolygon, 4326) NOT NULL);
CREATE INDEX IF NOT EXISTS sp_planunit_g_ix ON ladm.sp_planunit USING gist (g);
-- restrictions on a parcel version are the plan units in force on the same date that overlap it by more than a sliver
CREATE OR REPLACE FUNCTION ladm.parcel_restrictions(p_feature text, p_on date DEFAULT current_date)
RETURNS TABLE (unit_id text, plan_id text, plan_title text, authority text, approval_ref text, label text, function text, restriction_type text,
               restriction_text text, min_plot_m2 numeric, max_coverage numeric, max_floors int, overlap_m2 numeric, overlap_share numeric, plan_status text)
LANGUAGE sql STABLE AS $$
  WITH p AS (SELECT v.g FROM cadastre.la_spatialunit_version v
             WHERE 'P-' || CASE v.town WHEN 'Nyeri' THEN 'NY' WHEN 'Kisii' THEN 'KS' ELSE 'KT' END || '-' || v.block || '-' || v.parcel_no = p_feature
               AND v.kind <> 'proposed' AND v.valid_time @> p_on AND v.recorded_time @> now() LIMIT 1)
  SELECT u.unit_id, s.plan_id, s.title, s.authority, s.approval_ref, u.label, u.function, u.restriction_type, u.restriction_text, u.min_plot_m2, u.max_coverage, u.max_floors,
         round(ST_Area(ST_Intersection(u.g, p.g)::geography)::numeric, 1), round((ST_Area(ST_Intersection(u.g, p.g)::geography) / NULLIF(ST_Area(p.g::geography), 0))::numeric, 4), s.status
  FROM p JOIN ladm.sp_planunit u ON ST_Intersects(u.g, p.g) JOIN ladm.sp_spatialplan s USING (plan_id)
  WHERE u.valid_time @> p_on AND s.valid_time @> p_on AND u.recorded_time @> now() AND s.recorded_time @> now() AND s.status IN ('approved', 'test')
    AND ST_Area(ST_Intersection(u.g, p.g)::geography) > 1.0
  ORDER BY 13 DESC $$;

-- ---------------- 9 social tenure relationships (STDM) ----------------
CREATE TABLE IF NOT EXISTS ladm.st_claim (
  claim_id serial PRIMARY KEY, ref text UNIQUE NOT NULL, town text,
  tenure_type text NOT NULL CHECK (tenure_type IN ('occupancy', 'customary', 'tenancy', 'informal_ownership', 'use_right', 'seasonal_use', 'family_claim', 'other')),
  party_ref text NOT NULL,                      -- pseudonymous reference; names and identity numbers are not stored here (Data Protection Act, 2019)
  party_type text NOT NULL CHECK (party_type IN ('individual', 'household', 'group', 'community')),
  evidence_level text NOT NULL DEFAULT 'claimed' CHECK (evidence_level IN ('claimed', 'witnessed', 'documented', 'verified')),
  evidence jsonb NOT NULL DEFAULT '[]',         -- [{type: witness|letter_from_chief|receipt|agreement|photo|survey, ref, added_by, at}]
  recurrence text,                              -- for seasonal use: e.g. 'Jan-Mar yearly'
  g geometry(Geometry, 4326) NOT NULL,
  parcel_feature_id text,                       -- registered parcel the claim overlaps most, if any (the claim never changes it)
  valid_time daterange NOT NULL DEFAULT daterange(NULL, NULL), recorded_time tstzrange NOT NULL DEFAULT tstzrange(now(), NULL),
  status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'active', 'disputed', 'withdrawn', 'test')),
  source text NOT NULL CHECK (source IN ('self', 'enumeration', 'sketch', 'survey')),
  sketch_id int, note text, submitted_by int REFERENCES app.account, created timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS st_claim_g_ix ON ladm.st_claim USING gist (g);
CREATE TABLE IF NOT EXISTS ladm.st_claim_event (
  event_id serial PRIMARY KEY, claim_id int NOT NULL REFERENCES ladm.st_claim ON DELETE CASCADE, at timestamptz NOT NULL DEFAULT now(),
  actor int REFERENCES app.account, action text NOT NULL, from_value text, to_value text, note text);
CREATE SEQUENCE IF NOT EXISTS ladm.st_claim_ref_seq;

-- ---------------- 10 sketch maps ----------------
CREATE TABLE IF NOT EXISTS app.sketch (
  sketch_id serial PRIMARY KEY, user_id int REFERENCES app.account, created timestamptz NOT NULL DEFAULT now(),
  sketch jsonb NOT NULL,                        -- polygon and anchors in sketch-pad pixels
  transform jsonb NOT NULL, rms_m real, g geometry(Polygon, 4326), candidates jsonb);

-- ---------------- 11 national addresses ----------------
INSERT INTO gaz.feature_class(code, label, rank, branch) VALUES ('address', 'Address (National Addressing System)', 7, 'addressing') ON CONFLICT (code) DO NOTHING;
INSERT INTO gaz.source(source_id, kind, title, publisher, note) VALUES ('NAS', 'external', 'National Addressing System of Kenya', 'Communications Authority of Kenya', 'Loaded only when the addressing law is in force and the data are released') ON CONFLICT (source_id) DO NOTHING;
CREATE TABLE IF NOT EXISTS gaz.address (
  address_id text PRIMARY KEY,                  -- the address code issued under the National Addressing System
  feature_id text NOT NULL REFERENCES gaz.feature ON DELETE CASCADE,
  full_address text NOT NULL, components jsonb NOT NULL DEFAULT '{}',   -- county, town, street, building number, unit, postcode
  parcel_feature_id text, valid_time daterange NOT NULL DEFAULT daterange(NULL, NULL),
  status text NOT NULL DEFAULT 'official' CHECK (status IN ('official', 'provisional', 'test')), loaded_at timestamptz NOT NULL DEFAULT now());


-- ---------------- OGC API - Processes jobs and personal API keys (reconciliation clients such as OpenRefine) ----------------
CREATE TABLE IF NOT EXISTS app.job (
  job_id text PRIMARY KEY, process_id text NOT NULL, status text NOT NULL CHECK (status IN ('accepted', 'running', 'successful', 'failed', 'dismissed')),
  user_id int REFERENCES app.account, inputs jsonb NOT NULL DEFAULT '{}', results jsonb, message text,
  created timestamptz NOT NULL DEFAULT now(), started timestamptz, finished timestamptz);
DELETE FROM app.job WHERE created < now() - interval '7 days';
CREATE TABLE IF NOT EXISTS app.api_key (
  key_hash text PRIMARY KEY, user_id int NOT NULL REFERENCES app.account ON DELETE CASCADE, label text, created timestamptz NOT NULL DEFAULT now(), last_used timestamptz, revoked_at timestamptz);

-- discrepancy flags with the parcel outline, for OGC API - Features and the map
CREATE OR REPLACE VIEW cadastre.eo_flag_v AS
  SELECT f.flag_id, f.o2_uid, f.town, f.feature_id, g.preferred_name AS parcel, f.source_note, f.boundary_type, f.route, f.status,
         (f.signal->>'changed_fraction')::float8 AS changed_fraction, (f.signal->>'mean_ndvi_change')::float8 AS mean_ndvi_change,
         (f.signal->>'valid_pixels')::int AS valid_pixels, f.overlap_o2, f.overlap_o3, f.decided_at::date AS decided_on, g.geom AS geometry
  FROM cadastre.eo_flag f JOIN gaz.feature g USING (feature_id);
CREATE OR REPLACE VIEW ladm.sp_planunit_v AS
  SELECT u.unit_id, u.plan_id, s.title AS plan_title, s.plan_level, s.authority, s.approval_ref, s.status AS plan_status, u.label, u.function, u.restriction_type,
         u.restriction_text, u.min_plot_m2, u.max_coverage, u.max_floors, lower(u.valid_time) AS "validFrom", upper(u.valid_time) AS "validTo", u.g AS geometry
  FROM ladm.sp_planunit u JOIN ladm.sp_spatialplan s USING (plan_id) WHERE upper_inf(u.recorded_time) AND upper_inf(s.recorded_time);

-- ---------------- grants for the application role ----------------
GRANT SELECT, INSERT, UPDATE ON cadastre.eo_flag TO web_app;
GRANT SELECT, INSERT ON cadastre.eo_flag_event TO web_app;
GRANT SELECT ON cadastre.eo_epoch TO web_app;
GRANT USAGE ON SEQUENCE cadastre.eo_flag_event_event_id_seq, cadastre.eo_flag_flag_id_seq TO web_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON gaz.rim_image TO web_app;
GRANT SELECT, INSERT, UPDATE ON app.extract TO web_app;
GRANT SELECT, UPDATE ON app.term TO web_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ladm.sp_spatialplan, ladm.sp_planblock, ladm.sp_planunit TO web_app;
GRANT EXECUTE ON FUNCTION ladm.parcel_restrictions(text, date) TO web_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ladm.st_claim TO web_app;
GRANT SELECT, INSERT ON ladm.st_claim_event TO web_app;
GRANT USAGE ON SEQUENCE ladm.st_claim_claim_id_seq, ladm.st_claim_event_event_id_seq, ladm.st_claim_ref_seq TO web_app;
GRANT SELECT, INSERT, UPDATE ON app.sketch TO web_app;
GRANT USAGE ON SEQUENCE app.sketch_sketch_id_seq TO web_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON gaz.address TO web_app;
GRANT SELECT, INSERT ON gaz.feature TO web_app;   -- address features are added by the import; existing features are never changed here
GRANT USAGE ON SCHEMA ladm TO web_app;
GRANT SELECT, INSERT, UPDATE ON app.job TO web_app;
GRANT SELECT, INSERT, UPDATE ON app.api_key TO web_app;
GRANT SELECT ON cadastre.eo_flag_v, ladm.sp_planunit_v TO web_app;

-- Objective 3 additions, December 2026 (see docs/O3_ADDITIONS.md, items 12 and 13). Idempotent.
--
-- 12 Survey plan lodgement with automatic checks, after Victoria's ePlan/SPEAR and Singapore's SG LandXML pre-validation.
--    A surveyor lodges a plan as GeoJSON or LandXML. The platform checks it against the 4D cadastre on a date and stores
--    the report. An examiner's decision is recorded; it never changes a registered parcel.
CREATE TABLE IF NOT EXISTS cadastre.plan_lodgement (
  lodgement_id serial PRIMARY KEY,
  ref text UNIQUE NOT NULL,                                   -- PL-NY-000001
  town text NOT NULL CHECK (town IN ('Nyeri', 'Kisii', 'Kitale')),
  plan_type text NOT NULL CHECK (plan_type IN ('subdivision', 'amalgamation', 'resurvey', 'new_grant', 'boundary_correction')),
  plan_no text, surveyor_licence text,
  format text NOT NULL CHECK (format IN ('geojson', 'landxml')),
  source_epsg int,
  parents text[] NOT NULL DEFAULT '{}',                       -- gazetteer parcel ids the plan replaces or corrects
  checked_on date NOT NULL,                                   -- the cadastre was checked as valid on this date, as recorded at lodgement
  result text NOT NULL CHECK (result IN ('pass', 'warn', 'fail')),
  report jsonb NOT NULL,
  status text NOT NULL DEFAULT 'lodged' CHECK (status IN ('lodged', 'under_examination', 'approved', 'returned', 'withdrawn', 'test')),
  submitted_by int REFERENCES app.account, examiner int REFERENCES app.account, decided_at timestamptz, decision_note text,
  file_sha256 text, created timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS plan_lodgement_status_ix ON cadastre.plan_lodgement (town, status);
CREATE INDEX IF NOT EXISTS plan_lodgement_parents_ix ON cadastre.plan_lodgement USING gin (parents);
CREATE TABLE IF NOT EXISTS cadastre.plan_parcel (
  lodgement_id int NOT NULL REFERENCES cadastre.plan_lodgement ON DELETE CASCADE,
  seq int NOT NULL, label text NOT NULL,
  stated_area_m2 numeric, computed_area_m2 numeric,
  g geometry(MultiPolygon, 4326) NOT NULL,
  PRIMARY KEY (lodgement_id, seq));
CREATE INDEX IF NOT EXISTS plan_parcel_g_ix ON cadastre.plan_parcel USING gist (g);
CREATE TABLE IF NOT EXISTS cadastre.plan_lodgement_event (
  event_id serial PRIMARY KEY, lodgement_id int NOT NULL REFERENCES cadastre.plan_lodgement ON DELETE CASCADE,
  at timestamptz NOT NULL DEFAULT now(), actor int REFERENCES app.account, action text NOT NULL, from_value text, to_value text, note text);
CREATE SEQUENCE IF NOT EXISTS cadastre.plan_lodgement_ref_seq;

-- 13 Land value records after ISO 19152-4:2025 (LADM Part 4, valuation information): values with their date, method and
--    source, and transaction prices. Both are bitemporal: valuation_date / transaction_date is when the value applied,
--    recorded_time is when the platform knew it. A withdrawn record keeps its history. Nothing here is estimated by the platform.
CREATE TABLE IF NOT EXISTS ladm.vm_valuation (
  valuation_id serial PRIMARY KEY,
  feature_id text NOT NULL REFERENCES gaz.feature, town text NOT NULL,
  value_type text NOT NULL CHECK (value_type IN ('market', 'rating', 'compensation', 'land_value_index')),
  amount_kes numeric NOT NULL CHECK (amount_kes > 0),
  basis text NOT NULL CHECK (basis IN ('whole_parcel', 'per_m2', 'per_hectare', 'per_acre')),
  valuation_date date NOT NULL,
  method text NOT NULL CHECK (method IN ('comparable_sales', 'income', 'cost', 'residual', 'mass_valuation', 'index')),
  source_ref text NOT NULL,                                   -- valuation report, valuation roll, gazette notice or index table
  valuer text,                                                -- registered valuer or office named in the source
  recorded_by int REFERENCES app.account,
  recorded_time tstzrange NOT NULL DEFAULT tstzrange(now(), NULL),
  status text NOT NULL DEFAULT 'recorded' CHECK (status IN ('recorded', 'withdrawn', 'test')),
  note text);
CREATE INDEX IF NOT EXISTS vm_valuation_feature_ix ON ladm.vm_valuation (feature_id, valuation_date);
CREATE TABLE IF NOT EXISTS ladm.vm_transactionprice (
  price_id serial PRIMARY KEY,
  feature_id text NOT NULL REFERENCES gaz.feature, town text NOT NULL,
  transaction_type text NOT NULL CHECK (transaction_type IN ('sale', 'lease_premium', 'compensation_award')),
  price_kes numeric NOT NULL CHECK (price_kes > 0),
  transaction_date date NOT NULL,
  source_ref text NOT NULL,                                   -- transfer instrument, stamp duty assessment or award
  recorded_by int REFERENCES app.account,
  recorded_time tstzrange NOT NULL DEFAULT tstzrange(now(), NULL),
  status text NOT NULL DEFAULT 'recorded' CHECK (status IN ('recorded', 'withdrawn', 'test')),
  note text);
CREATE INDEX IF NOT EXISTS vm_price_feature_ix ON ladm.vm_transactionprice (feature_id, transaction_date);

GRANT SELECT, INSERT, UPDATE ON cadastre.plan_lodgement TO web_app;
GRANT SELECT, INSERT ON cadastre.plan_parcel, cadastre.plan_lodgement_event TO web_app;
GRANT USAGE ON SEQUENCE cadastre.plan_lodgement_lodgement_id_seq, cadastre.plan_lodgement_event_event_id_seq, cadastre.plan_lodgement_ref_seq TO web_app;
GRANT SELECT, INSERT, UPDATE ON ladm.vm_valuation, ladm.vm_transactionprice TO web_app;
GRANT USAGE ON SEQUENCE ladm.vm_valuation_valuation_id_seq, ladm.vm_transactionprice_price_id_seq TO web_app;

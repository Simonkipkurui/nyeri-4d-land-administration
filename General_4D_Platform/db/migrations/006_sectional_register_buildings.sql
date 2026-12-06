-- Objective 3 addition 15 (December 2026): sectional plans as the Sectional Properties Regulations 2021 describe them,
-- the registration steps of regulations 9 and 10, and real building footprints from OpenStreetMap. Idempotent.
--
-- Regulations 6 and 7: units are numbered 1..N; a unit may have several parts; the unit schedule (Form SP 4) gives each unit its
-- unit factor (Form SP 5, all factors add up to 10,000), approximate floor area and use. Exclusive use areas are parts of the
-- common property allocated to a unit.
ALTER TABLE cadastre.plan_parcel DROP CONSTRAINT IF EXISTS plan_parcel_unit_kind_check;
ALTER TABLE cadastre.plan_parcel ADD CONSTRAINT plan_parcel_unit_kind_check CHECK (unit_kind IS NULL OR unit_kind IN ('unit', 'common', 'exclusive_use'));
ALTER TABLE cadastre.plan_parcel ADD COLUMN IF NOT EXISTS unit_no int;
ALTER TABLE cadastre.plan_parcel ADD COLUMN IF NOT EXISTS unit_factor int;
ALTER TABLE cadastre.plan_parcel ADD COLUMN IF NOT EXISTS unit_use text;

-- Regulations 9 and 10: on registration the registrar enters the plan in the sectional plan register with a progressive number
-- that includes the parcel number, registers the corporation, closes the parent register and opens one register per unit,
-- and notifies the county government within 21 days (regulation 12). On the platform these are research records that
-- follow those steps; they are not entries in the Land Registry.
CREATE TABLE IF NOT EXISTS cadastre.sectional_plan_register (
  sp_id serial PRIMARY KEY,
  sp_no text UNIQUE NOT NULL,                                  -- e.g. P-NY-II-183/SP1
  lodgement_id int UNIQUE NOT NULL REFERENCES cadastre.plan_lodgement,
  parent_fid text NOT NULL, town text NOT NULL,
  tenure text NOT NULL DEFAULT 'leasehold' CHECK (tenure IN ('freehold', 'leasehold')),   -- register form SP 8 or SP 9
  corporation_name text NOT NULL, corporation_cert text NOT NULL,                       -- certificate form SP 10
  units int NOT NULL, unit_factor_total int NOT NULL,
  registered_by int REFERENCES app.account, registered_at timestamptz NOT NULL DEFAULT now(),
  county_notice_due date NOT NULL, county_notified_at timestamptz,
  parent_register_closed boolean NOT NULL DEFAULT true,
  status text NOT NULL DEFAULT 'registered' CHECK (status IN ('registered', 'test', 'cancelled')),
  note text);
CREATE TABLE IF NOT EXISTS cadastre.sectional_unit_register (
  sp_id int NOT NULL REFERENCES cadastre.sectional_plan_register ON DELETE CASCADE,
  unit_no int NOT NULL,
  title_no text UNIQUE NOT NULL,                               -- e.g. P-NY-II-183/SP1/U3 (forms SP 11/12, certificate SP 13/14)
  unit_factor int NOT NULL, floor_area_m2 numeric, unit_use text, levels int[], parts int NOT NULL,
  g geometry(MultiPolygon, 4326),                              -- outline of the unit's parts (2D); heights stay on plan_parcel
  PRIMARY KEY (sp_id, unit_no));
CREATE INDEX IF NOT EXISTS sectional_unit_register_g_ix ON cadastre.sectional_unit_register USING gist (g);

-- Building footprints from OpenStreetMap (ODbL 1.0, (c) OpenStreetMap contributors). Levels and heights are copied as tagged;
-- most buildings have neither, and the platform does not guess them in the data.
CREATE TABLE IF NOT EXISTS cadastre.building (
  building_id serial PRIMARY KEY,
  town text NOT NULL CHECK (town IN ('Nyeri', 'Kisii', 'Kitale')),
  source text NOT NULL DEFAULT 'osm', source_id text NOT NULL,             -- osm: way/123 or relation/456
  name text, building text, levels int, height_m numeric, min_level int, roof_levels int, addr text,
  g geometry(MultiPolygon, 4326) NOT NULL,
  source_version int, retrieved_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (source, source_id));
CREATE INDEX IF NOT EXISTS building_g_ix ON cadastre.building USING gist (g);
CREATE INDEX IF NOT EXISTS building_town_ix ON cadastre.building (town);
CREATE TABLE IF NOT EXISTS cadastre.building_import (
  import_id serial PRIMARY KEY, town text NOT NULL, source text NOT NULL, bbox text, buildings int, with_levels int, with_height int,
  imported_by int REFERENCES app.account, at timestamptz NOT NULL DEFAULT now(), note text);

GRANT SELECT, INSERT, UPDATE ON cadastre.sectional_plan_register, cadastre.sectional_unit_register TO web_app;
GRANT USAGE ON SEQUENCE cadastre.sectional_plan_register_sp_id_seq TO web_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON cadastre.building TO web_app;
GRANT SELECT, INSERT ON cadastre.building_import TO web_app;
GRANT USAGE ON SEQUENCE cadastre.building_building_id_seq, cadastre.building_import_import_id_seq TO web_app;

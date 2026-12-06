-- Objective 3 addition 14, December 2026 (docs/O3_ADDITIONS.md): sectional plans as 3D legal spaces. Idempotent.
--
-- After ISO 19152-2:2025 (LADM Part 2: legal spaces of buildings above and below the surface) and the Sectional Properties
-- Act, 2020 (geo-referenced sectional plans with unit numbers and approximate floor areas). A sectional plan is lodged like
-- any survey plan; each unit is a prism: its floor outline with a floor and a ceiling height. Heights are in metres above the
-- reference named in height_datum; the platform does not convert between height systems.
ALTER TABLE cadastre.plan_lodgement DROP CONSTRAINT IF EXISTS plan_lodgement_plan_type_check;
ALTER TABLE cadastre.plan_lodgement ADD CONSTRAINT plan_lodgement_plan_type_check
  CHECK (plan_type IN ('subdivision', 'amalgamation', 'resurvey', 'new_grant', 'boundary_correction', 'sectional'));
ALTER TABLE cadastre.plan_lodgement ADD COLUMN IF NOT EXISTS height_datum text
  CHECK (height_datum IS NULL OR height_datum IN ('ground', 'msl', 'ellipsoid'));
ALTER TABLE cadastre.plan_parcel ADD COLUMN IF NOT EXISTS unit_kind text CHECK (unit_kind IS NULL OR unit_kind IN ('unit', 'common'));
ALTER TABLE cadastre.plan_parcel ADD COLUMN IF NOT EXISTS level int;
ALTER TABLE cadastre.plan_parcel ADD COLUMN IF NOT EXISTS z_floor numeric;
ALTER TABLE cadastre.plan_parcel ADD COLUMN IF NOT EXISTS z_ceiling numeric;
ALTER TABLE cadastre.plan_parcel DROP CONSTRAINT IF EXISTS plan_parcel_z_check;
ALTER TABLE cadastre.plan_parcel ADD CONSTRAINT plan_parcel_z_check CHECK (z_floor IS NULL OR z_ceiling IS NULL OR z_ceiling > z_floor);

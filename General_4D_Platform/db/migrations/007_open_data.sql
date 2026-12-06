-- Objective 3 addition 16 (December 2026): free open data for the 3D/4D view. Idempotent.
-- Buildings from Overture Maps (OpenStreetMap, Esri, Google and Microsoft footprints, conflated), yearly heights from Google Open
-- Buildings 2.5D Temporal (2016-2023, derived from Sentinel-2), and the Copernicus DEM GLO-30 for the ground. Files are produced by
-- tools/open_data/fetch.py (GitHub Actions) and loaded by api/opendata.py; every source, release and date is in data/open/manifest.json.
ALTER TABLE cadastre.building ADD COLUMN IF NOT EXISTS dataset text;            -- primary source within Overture: OpenStreetMap, Google Open Buildings, ...
ALTER TABLE cadastre.building ADD COLUMN IF NOT EXISTS overture_id text;
ALTER TABLE cadastre.building ADD COLUMN IF NOT EXISTS overture_height_m numeric;
ALTER TABLE cadastre.building ADD COLUMN IF NOT EXISTS overture_floors int;
CREATE INDEX IF NOT EXISTS building_overture_ix ON cadastre.building (overture_id);

-- one height per building and year, as the source estimated it (Google: model estimate at about 4 m effective resolution)
CREATE TABLE IF NOT EXISTS cadastre.building_height (
  building_id int NOT NULL REFERENCES cadastre.building ON DELETE CASCADE,
  year int NOT NULL CHECK (year BETWEEN 1900 AND 2100),
  height_m numeric NOT NULL,
  source text NOT NULL DEFAULT 'google-2.5d-temporal-v1',
  PRIMARY KEY (building_id, year, source));

-- ground elevation grid per study area (Copernicus DEM GLO-30 is a surface model; heights in metres above EGM2008)
CREATE TABLE IF NOT EXISTS cadastre.dem_grid (
  town text PRIMARY KEY CHECK (town IN ('Nyeri', 'Kisii', 'Kitale')),
  west float8 NOT NULL, south float8 NOT NULL, east float8 NOT NULL, north float8 NOT NULL,
  nx int NOT NULL, ny int NOT NULL, heights real[] NOT NULL,                  -- row by row from the north
  source text NOT NULL, loaded_at timestamptz NOT NULL DEFAULT now());

GRANT SELECT, INSERT, UPDATE, DELETE ON cadastre.building_height, cadastre.dem_grid TO web_app;

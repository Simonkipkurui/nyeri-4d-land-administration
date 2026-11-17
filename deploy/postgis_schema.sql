-- OPTIONAL spatial read replica only, NOT the auth/review runtime or an official registry.
-- Operator applies this explicitly to a dedicated database using psql. No passwords here.
BEGIN;
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE SCHEMA IF NOT EXISTS research_data;
CREATE TABLE IF NOT EXISTS research_data.datasets (
    dataset_id text PRIMARY KEY,
    case_study text NOT NULL,
    manifest jsonb NOT NULL,
    source_hashes jsonb NOT NULL,
    imported_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS research_data.parcels (
    dataset_id text NOT NULL REFERENCES research_data.datasets(dataset_id),
    uid text NOT NULL,
    properties jsonb NOT NULL,
    geom geometry(Geometry,4326) NOT NULL,
    PRIMARY KEY(dataset_id,uid),
    CHECK (GeometryType(geom) IN ('POLYGON','MULTIPOLYGON')),
    CHECK (properties->>'record_status' IN ('PREPARED','REVIEW'))
);
CREATE TABLE IF NOT EXISTS research_data.reference_representations (
    dataset_id text NOT NULL REFERENCES research_data.datasets(dataset_id),
    uid text NOT NULL,
    properties jsonb NOT NULL,
    geom geometry(Geometry,4326) NOT NULL,
    PRIMARY KEY(dataset_id,uid),
    CHECK (GeometryType(geom) IN ('POLYGON','MULTIPOLYGON'))
);
CREATE TABLE IF NOT EXISTS research_data.observations (
    dataset_id text NOT NULL REFERENCES research_data.datasets(dataset_id),
    uid text NOT NULL,
    properties jsonb NOT NULL,
    geom geometry(Point,4326) NOT NULL,
    PRIMARY KEY(dataset_id,uid)
);
CREATE TABLE IF NOT EXISTS research_data.gazetteer (
    dataset_id text NOT NULL REFERENCES research_data.datasets(dataset_id),
    entity_id text NOT NULL,
    source_entity jsonb NOT NULL,
    PRIMARY KEY(dataset_id,entity_id)
);
CREATE TABLE IF NOT EXISTS research_data.processing_lineage (
    dataset_id text NOT NULL REFERENCES research_data.datasets(dataset_id),
    event_id text NOT NULL,
    uid text NOT NULL,
    source_event jsonb NOT NULL,
    PRIMARY KEY(dataset_id,event_id)
);
CREATE INDEX IF NOT EXISTS parcels_geom_idx ON research_data.parcels USING gist(geom);
CREATE INDEX IF NOT EXISTS observations_geom_idx ON research_data.observations USING gist(geom);
CREATE INDEX IF NOT EXISTS references_geom_idx ON research_data.reference_representations USING gist(geom);
CREATE INDEX IF NOT EXISTS parcels_id_idx ON research_data.parcels ((properties->>'parcel_id'));
COMMENT ON SCHEMA research_data IS 'Non-authoritative source representations. No automatic geometry repair, cadastral approval or legal changes.';
COMMENT ON TABLE research_data.reference_representations IS 'Archived/reference representations, excluded from active candidates.';
COMMENT ON TABLE research_data.processing_lineage IS 'Processing/source-version events, not asserted legal boundary events.';
REVOKE ALL ON SCHEMA research_data FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA research_data FROM PUBLIC;
-- Optional GeoServer access: the operator creates a dedicated LOGIN role/password separately,
-- then grants only CONNECT to this database, USAGE on this schema and SELECT on its tables.
-- Do not give GeoServer the importing or superuser role. Disable transactional WFS.
COMMIT;

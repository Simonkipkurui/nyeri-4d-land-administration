-- Apply with the schema owner, after postgis_schema.sql. Never in web startup.
BEGIN;
ALTER TABLE research_data.datasets ADD COLUMN IF NOT EXISTS documents jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE research_data.parcels ADD COLUMN IF NOT EXISTS source_order integer NOT NULL DEFAULT 0;
ALTER TABLE research_data.parcels ADD COLUMN IF NOT EXISTS search_text text NOT NULL DEFAULT '';
ALTER TABLE research_data.observations ADD COLUMN IF NOT EXISTS source_order integer NOT NULL DEFAULT 0;
ALTER TABLE research_data.reference_representations ADD COLUMN IF NOT EXISTS source_order integer NOT NULL DEFAULT 0;
ALTER TABLE research_data.gazetteer ADD COLUMN IF NOT EXISTS source_order integer NOT NULL DEFAULT 0;
ALTER TABLE research_data.processing_lineage ADD COLUMN IF NOT EXISTS source_order integer NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS parcels_snapshot_order ON research_data.parcels(dataset_id,source_order);
CREATE INDEX IF NOT EXISTS observations_snapshot_order ON research_data.observations(dataset_id,source_order);
CREATE INDEX IF NOT EXISTS observations_candidate ON research_data.observations(dataset_id,(properties->>'nearest_parcel_uid'));
CREATE INDEX IF NOT EXISTS lineage_candidate ON research_data.processing_lineage(dataset_id,uid,source_order);
CREATE OR REPLACE FUNCTION research_data.immutable_snapshot() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog AS $$ BEGIN
 RAISE EXCEPTION 'Imported research snapshots are immutable; import a new dataset version' USING ERRCODE='23514';
END $$;
DO $$ DECLARE name text; BEGIN
 FOREACH name IN ARRAY ARRAY['datasets','parcels','observations','reference_representations','gazetteer','processing_lineage'] LOOP
  EXECUTE format('DROP TRIGGER IF EXISTS immutable_snapshot ON research_data.%I',name);
  EXECUTE format('CREATE TRIGGER immutable_snapshot BEFORE UPDATE OR DELETE ON research_data.%I FOR EACH ROW EXECUTE FUNCTION research_data.immutable_snapshot()',name);
 END LOOP;
END $$;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA research_data FROM PUBLIC;
DO $$ BEGIN
 IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='research_app') THEN
  REVOKE ALL ON SCHEMA research_data FROM research_app;
  REVOKE ALL ON ALL TABLES IN SCHEMA research_data FROM research_app;
  GRANT USAGE ON SCHEMA research_data TO research_app;
  GRANT SELECT ON ALL TABLES IN SCHEMA research_data TO research_app;
 END IF;
END $$;
COMMIT;

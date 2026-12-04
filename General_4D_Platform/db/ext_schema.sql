-- Objective Three extension: standard views over the 4D model and the gazetteer, and parcel watch / notifications.
-- 1) ladm.*      LADM (ISO 19152) Kenya-profile views, in the manner of a country profile (KE_ prefix)
-- 2) inspire.*   INSPIRE Cadastral Parcels and Geographical Names views (validFrom/validTo = valid time,
--                beginLifespanVersion/endLifespanVersion = recorded time)
-- 3) app.watch / app.notification  parcel watch list and notification outbox
BEGIN;
CREATE SCHEMA IF NOT EXISTS ladm;
CREATE SCHEMA IF NOT EXISTS inspire;

-- ---------- LADM Kenya profile views ----------
-- KE_SpatialUnit: one row per parcel version (LADM VersionedObject: begin/endLifespanVersion; valid time added as in LADM Ed. II proposals)
DROP VIEW IF EXISTS inspire.cp_cadastralparcel;
DROP VIEW IF EXISTS ladm.ke_spatialunit;
CREATE VIEW ladm.ke_spatialunit AS
SELECT v.version_id AS "versionID",
       'P-' || CASE v.town WHEN 'Nyeri' THEN 'NY' WHEN 'Kisii' THEN 'KS' ELSE 'KT' END || '-' || v.block || '-' || v.parcel_no AS "suID",
       v.town, v.block, v.parcel_no AS "parcelNo",
       CASE v.kind WHEN 'mapped' THEN 'mapped' WHEN 'reconstructed' THEN 'reconstructed' ELSE 'proposed' END AS "spatialUnitStatus",
       round(ST_Area(v.g::geography)::numeric, 1) AS "computedArea",
       lower(v.valid_time) AS "validFrom", upper(v.valid_time) AS "validTo",
       lower(v.recorded_time) AS "beginLifespanVersion", upper(v.recorded_time) AS "endLifespanVersion",
       s.regime AS "boundaryRegime", v.event_id AS "registrationProcess",
       isempty(v.valid_time) AS "neverValid", isempty(v.recorded_time) AS "neverRecorded", v.g AS geometry
FROM cadastre.la_spatialunit_version v LEFT JOIN cadastre.la_spatialunit s ON s.su_id = v.su_id;

-- KE_SpatialUnitGroup: municipality > registration section > registration block (LA_SpatialUnitGroup with hierarchyLevel)
CREATE OR REPLACE VIEW ladm.ke_spatialunitgroup AS
SELECT f.feature_id AS "sugID", f.preferred_name AS label, fc.rank - 2 AS "hierarchyLevel", f.class AS "groupType",
       f.parent_id AS "parentSugID", f.town, f.attrs->>'regime' AS "boundaryRegime", f.geom AS geometry
FROM gaz.feature f JOIN gaz.feature_class fc ON fc.code = f.class
WHERE f.class IN ('municipality', 'registration_section', 'registration_block');

-- KE_AdministrativeSource: amendment register entries (LA_AdministrativeSource; acceptance = file decision, recordation = map amendment)
CREATE OR REPLACE VIEW ladm.ke_administrativesource AS
SELECT source_id AS "sID", town, sheet, entry, 'amendmentRegisterEntry' AS type,
       file_date AS "acceptance", map_date AS "recordation", conf AS "readingConfidence", file_ref AS "fileReference"
FROM cadastre.la_administrativesource;

-- KE_RegistrationProcess: event view of the transactions (cf. TR_RegistrationProcess, Gursoy Surmeneli et al. 2022)
CREATE OR REPLACE VIEW ladm.ke_registrationprocess AS
SELECT e.event_id AS "processID", e.town, e.block,
       CASE e.type WHEN 'subdivision/creation' THEN 'subdivision' ELSE e.type END AS "geometryProcessType",
       e.type AS "registerWording", e.parents, e.children, cardinality(e.parents) AS "nParents", cardinality(e.children) AS "nChildren",
       e.valid_date AS "registerDate", e.recorded_date AS "recordedDate", e.source_id AS "sID", s.sheet, s.entry
FROM cadastre.lineage_event e LEFT JOIN cadastre.la_administrativesource s USING (source_id);

-- KE_RequiredRelationshipSpatialUnit (lineage between spatial units, from the gazetteer successor_of relations)
CREATE OR REPLACE VIEW ladm.ke_spatialunit_lineage AS
SELECT a AS "childSuID", b AS "parentSuID", lower(valid_time) AS "since", source_id AS "sID"
FROM gaz.relation WHERE rel = 'successor_of';

-- ---------- INSPIRE Cadastral Parcels ----------
DROP VIEW IF EXISTS inspire.cp_cadastralparcel;
CREATE VIEW inspire.cp_cadastralparcel AS
SELECT v.version_id,
       'KE.O3.CP.' || replace(k."suID", 'P-', '') AS "inspireId_localId", k."versionID"::text AS "inspireId_versionId",
       'KE.O3.CP' AS "inspireId_namespace",
       v.parcel_no::text AS label,
       coalesce((SELECT n.name FROM gaz.name n WHERE n.feature_id = k."suID" AND n.name_type = 'registry' LIMIT 1), k."suID") AS "nationalCadastralReference",
       k."computedArea" AS "areaValue", k."validFrom", k."validTo", k."beginLifespanVersion", k."endLifespanVersion",
       'BLK-' || CASE v.town WHEN 'Nyeri' THEN 'NY' WHEN 'Kisii' THEN 'KS' ELSE 'KT' END || '-' || v.block AS "zoning",
       ST_PointOnSurface(v.g) AS "referencePoint", v.g AS geometry, v.town, v.kind
FROM cadastre.la_spatialunit_version v JOIN ladm.ke_spatialunit k ON k."versionID" = v.version_id
WHERE v.kind <> 'proposed' AND NOT isempty(v.valid_time) AND NOT isempty(v.recorded_time);  -- empty ranges: versions corrected away, never valid or never believed

CREATE OR REPLACE VIEW inspire.cp_cadastralzoning AS
SELECT "sugID" AS "inspireId_localId", label, CASE "groupType" WHEN 'registration_block' THEN '2ndOrder' WHEN 'registration_section' THEN '1stOrder' ELSE '1stOrder' END AS level,
       "groupType" AS "levelName", "parentSugID" AS "upperLevelUnit", geometry
FROM ladm.ke_spatialunitgroup WHERE "groupType" <> 'municipality';

-- ---------- INSPIRE / UNGEGN Geographical Names ----------
CREATE OR REPLACE VIEW inspire.gn_geographicalname AS
SELECT n.name_id, n.feature_id AS "namedPlace", n.name AS spelling, coalesce(n.lang, 'eng') AS language,
       CASE WHEN n.name_type = 'historical' THEN 'historical'
            WHEN n.source_id = 'FEEDBACK' THEN 'other'
            WHEN n.name_type IN ('official', 'registry') THEN 'official'
            WHEN n.name_type = 'preferred' AND f.class IN ('county', 'constituency', 'ward', 'province', 'country') THEN 'official'
            WHEN n.name_type = 'preferred' AND f.class IN ('registration_block', 'registration_section', 'parcel', 'rim_sheet', 'municipality') THEN 'official'
            ELSE 'other' END AS "nameStatus",
       CASE WHEN n.name_type = 'translation' THEN 'exonym' ELSE 'endonym' END AS nativeness,
       coalesce(s.title, n.source_id) AS "sourceOfName", n.name_type AS "o3NameType",
       lower(n.valid_time) AS "validFrom", upper(n.valid_time) AS "validTo"
FROM gaz.name n JOIN gaz.feature f USING (feature_id) LEFT JOIN gaz.source s ON s.source_id = n.source_id;

CREATE OR REPLACE VIEW inspire.gn_namedplace AS
SELECT f.feature_id AS "inspireId_localId", f.class AS "localType", f.preferred_name AS "name", lower(f.valid_time) AS "beginLifespanVersion_valid",
       lower(f.valid_time) AS "validFrom", upper(f.valid_time) AS "validTo", f.status, coalesce(f.pt, ST_PointOnSurface(f.geom)) AS geometry
FROM gaz.feature f WHERE f.class <> 'parcel';

-- ---------- parcel watch and notifications (cf. owner notification on searches in Ardhisasa) ----------
CREATE TABLE IF NOT EXISTS app.watch (
  user_id int NOT NULL REFERENCES app.account(user_id), feature_id text NOT NULL, created timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, feature_id));
CREATE TABLE IF NOT EXISTS app.notification (
  notification_id bigserial PRIMARY KEY, user_id int NOT NULL REFERENCES app.account(user_id), feature_id text, kind text NOT NULL,
  message text NOT NULL, ref text, created timestamptz NOT NULL DEFAULT now(), read_at timestamptz);
CREATE INDEX IF NOT EXISTS notification_user ON app.notification (user_id, created DESC);
ALTER TABLE app.watch ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.notification ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS own ON app.watch;
CREATE POLICY own ON app.watch USING (user_id = NULLIF(current_setting('app.user_id', true), '')::int);
DROP POLICY IF EXISTS own_read ON app.notification;
CREATE POLICY own_read ON app.notification FOR SELECT USING (user_id = NULLIF(current_setting('app.user_id', true), '')::int);
DROP POLICY IF EXISTS own_update ON app.notification;
CREATE POLICY own_update ON app.notification FOR UPDATE USING (user_id = NULLIF(current_setting('app.user_id', true), '')::int);
DROP POLICY IF EXISTS system_insert ON app.notification;
CREATE POLICY system_insert ON app.notification FOR INSERT WITH CHECK (true);
-- watchers of a feature, readable regardless of RLS so that events can fan out notifications
CREATE OR REPLACE FUNCTION app.notify_watchers(p_feature text, p_kind text, p_message text, p_ref text, p_actor int)
RETURNS int LANGUAGE sql SECURITY DEFINER SET search_path = app, public AS $$
  WITH w AS (SELECT user_id FROM app.watch WHERE feature_id = p_feature AND user_id IS DISTINCT FROM p_actor)
  INSERT INTO app.notification (user_id, feature_id, kind, message, ref) SELECT user_id, p_feature, p_kind, p_message, p_ref FROM w
  RETURNING 1
$$;
CREATE OR REPLACE FUNCTION app.watcher_count(p_feature text) RETURNS int LANGUAGE sql SECURITY DEFINER SET search_path = app, public AS
$$ SELECT count(*)::int FROM app.watch WHERE feature_id = p_feature $$;

GRANT USAGE ON SCHEMA ladm, inspire TO web_app;
GRANT SELECT ON ALL TABLES IN SCHEMA ladm, inspire TO web_app;
GRANT SELECT, INSERT, DELETE ON app.watch TO web_app;
GRANT SELECT, INSERT, UPDATE ON app.notification TO web_app;
GRANT USAGE ON SEQUENCE app.notification_notification_id_seq TO web_app;
GRANT EXECUTE ON FUNCTION app.notify_watchers(text, text, text, text, int), app.watcher_count(text) TO web_app;
COMMIT;

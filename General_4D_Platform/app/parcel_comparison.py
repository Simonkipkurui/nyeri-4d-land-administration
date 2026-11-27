"""Compare two explicitly selected source representations; never infer parcel identity."""
from math import isfinite


# Reviewed projected, metre-based CRS of each deployed study, not a fallback CRS.
ANALYSIS = {"nyeri": ("Nyeri", 32737), "kisii": ("Kisii", 32736)}


def analysis_srid(study):
    expected = ANALYSIS.get(study.key)
    m = study.store.manifest
    if not study.store.comparison_manifest_verified or not expected or not isinstance(m, dict):
        return None
    label, srid = expected
    if (m.get("case_study") != label or m.get("map_crs") != "EPSG:4326"
            or m.get("analysis_crs") != f"EPSG:{srid}"):
        return None
    # Kisii also declares the native source and the transformation chain. The
    # native source CRS is NOT the SRID of the imported GeoJSON geometry.
    if study.key == "kisii" or "coordinate_transformation" in m:
        chain = m.get("coordinate_transformation")
        if (not isinstance(chain, dict) or not m.get("source_crs")
                or any(chain.get(k) != m.get(k) for k in ("map_crs", "analysis_crs", "source_crs"))):
            return None
    return srid


# Each branch is a bounded PK lookup in precisely the selected immutable snapshot.
CANDIDATES = """WITH candidates AS (
    SELECT uid, properties, geom, 'active' AS representation FROM research_data.parcels
    WHERE dataset_id = %(dataset)s AND uid IN (%(first)s, %(second)s)
    UNION ALL
    SELECT uid, properties, geom, 'reference' AS representation FROM research_data.reference_representations
    WHERE dataset_id = %(dataset)s AND uid IN (%(first)s, %(second)s)
)"""
IDENTITIES = CANDIDATES + """
SELECT uid, representation, properties->'map_sheet' AS map_sheet, properties->'parcel_id' AS parcel_id,
       properties->'source' AS source, properties #> '{source_attributes,INSET}' AS inset,
       properties->'dataset_version' AS dataset_version FROM candidates"""

MEASURE = CANDIDATES + """,
crs AS MATERIALIZED (
    SELECT EXISTS (SELECT 1 FROM spatial_ref_sys WHERE srid = 4326 AND auth_name = 'EPSG'
        AND auth_srid = srid AND string_to_array(trim(proj4text), ' ') @> ARRAY['+proj=longlat','+datum=WGS84'])
       AND EXISTS (SELECT 1 FROM spatial_ref_sys WHERE srid = %(srid)s AND auth_name = 'EPSG'
        AND auth_srid = srid AND string_to_array(trim(proj4text), ' ') @>
            ARRAY['+proj=utm',%(zone)s::text,'+south','+datum=WGS84','+units=m']) AS verified
),
projected AS MATERIALIZED (
    SELECT uid, CASE WHEN (SELECT verified FROM crs) AND ST_SRID(geom) = 4326
        AND GeometryType(geom) IN ('POLYGON','MULTIPOLYGON') AND NOT ST_IsEmpty(geom)
        AND ST_IsValid(geom, 0) AND geom @ ST_MakeEnvelope(-180, -90, 180, 90, 4326)
        THEN ST_Transform(geom, %(srid)s::integer) END AS geom FROM candidates
),
usable AS MATERIALIZED (
    SELECT uid, geom FROM projected WHERE ST_SRID(geom) = %(srid)s
        AND GeometryType(geom) IN ('POLYGON','MULTIPOLYGON') AND NOT ST_IsEmpty(geom) AND ST_IsValid(geom, 0)
),
areas AS (
    SELECT ST_Area(a.geom) AS area_a_m2, ST_Area(b.geom) AS area_b_m2,
        ST_Area(ST_Difference(a.geom, b.geom)) AS a_only_m2,
        ST_Area(ST_Difference(b.geom, a.geom)) AS b_only_m2,
        ST_Area(ST_Intersection(a.geom, b.geom)) AS overlap_m2
    FROM usable a CROSS JOIN usable b WHERE a.uid = %(first)s AND b.uid = %(second)s
)
SELECT crs.verified, areas.* FROM crs LEFT JOIN areas ON true"""


def compare_representations(study, first, second):
    """Caller supplies an authorized Study. None means a missing or ambiguous UID."""
    bind = {"dataset": study.store.identity, "first": first, "second": second}
    with study.runtime.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        rows = conn.execute(IDENTITIES, bind).fetchall()
        by_uid = {row["uid"]: row for row in rows}
        if len(rows) != 2 or len(by_uid) != 2 or first not in by_uid or second not in by_uid or first == second:
            return None
        result = {"study": study.key, "comparison_type": "spatial_only", "first": by_uid[first],
                  "second": by_uid[second], "analysis_crs": None, "metrics": None, "reason": None}
        srid = analysis_srid(study)
        if srid is None:
            return {**result, "reason": "analysis_crs_unverified"}
        try:
            # A GEOS/PROJ operation can still fail on ostensibly valid input.
            # Roll back just that statement; never return raw DB details or retry with repairs.
            with conn.transaction():
                areas = conn.execute(MEASURE, {**bind, "srid": srid, "zone": f"+zone={srid % 100}"}).fetchone()
        except Exception as exc:
            # Only spatial/data operation errors here. Timeouts, unavailable DB or
            # permissions must still reach the portal's existing service-error handler.
            if getattr(exc, "sqlstate", None) not in {"XX000", "22000", "22003", "22023"}:
                raise
            return {**result, "reason": "spatial_operation_failed"}
    if not areas.pop("verified"):
        return {**result, "reason": "analysis_crs_unverified"}
    result["analysis_crs"] = f"EPSG:{srid}"
    if any(x is None or not isfinite(x) or x < 0 for x in areas.values()) or min(areas["area_a_m2"], areas["area_b_m2"]) <= 0:
        return {**result, "reason": "geometry_unusable"}
    areas["difference_m2"] = areas["a_only_m2"] + areas["b_only_m2"]
    if not isfinite(areas["difference_m2"]):
        return {**result, "reason": "spatial_operation_failed"}
    return {**result, "metrics": areas}

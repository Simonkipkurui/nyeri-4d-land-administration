"""Read-only selection of archived outlines within an already-authorized study."""

CANDIDATE_CRITERION = (
    "Exact nonblank parcel_id, registration_area and map_sheet; candidates only, not parcel identity."
)
OPTION_LIMIT = 20
READ_ONLY = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"

ACTIVE_CONTEXT = """SELECT properties->'parcel_id' AS parcel_id,
    properties->'registration_area' AS registration_area, properties->'map_sheet' AS map_sheet
    FROM research_data.parcels WHERE dataset_id = %(dataset)s AND uid = %(uid)s"""

# Only these five source fields are returned, never the full attributes or geometry in lists.
SUMMARY = """uid, properties->'parcel_id' AS parcel_id, properties->'map_sheet' AS map_sheet,
    properties->'source' AS source, properties->'dataset_version' AS dataset_version"""
OPTIONS = "SELECT " + SUMMARY + """ FROM research_data.reference_representations
    WHERE dataset_id = %(dataset)s AND properties @> jsonb_build_object(
        'parcel_id', %(parcel_id)s::text, 'registration_area', %(registration_area)s::text,
        'map_sheet', %(map_sheet)s::text)
    ORDER BY uid COLLATE "C" LIMIT %(limit)s"""

# The source table has a 4326 typmod. Emit its coordinates, without transforming or repairing them.
REFERENCE = "SELECT " + SUMMARY + """, ST_AsGeoJSON(geom, 17, 0)::jsonb AS geometry
    FROM research_data.reference_representations WHERE dataset_id = %(dataset)s AND uid = %(uid)s"""


def reference_options(study, active):
    dataset = study.store.identity
    with study.runtime.connection() as conn:
        conn.execute(READ_ONLY)
        context = conn.execute(ACTIVE_CONTEXT, {"dataset": dataset, "uid": active}).fetchone()
        if context is None:
            return None
        # Test for blankness only; bind the original strings (including case and spacing).
        if not all(isinstance(v, str) and v.strip() for v in context.values()):
            return {"study": study.key, "items": [], "truncated": False}
        rows = conn.execute(OPTIONS, {**context, "dataset": dataset, "limit": OPTION_LIMIT + 1}).fetchall()
    return {"study": study.key, "items": rows[:OPTION_LIMIT], "truncated": len(rows) > OPTION_LIMIT}


def reference_feature(study, uid):
    with study.runtime.connection() as conn:
        conn.execute(READ_ONLY)
        row = conn.execute(REFERENCE, {"dataset": study.store.identity, "uid": uid}).fetchone()
    if row is None:
        return None
    geometry = row.pop("geometry")
    return {"study": study.key, "feature": {"id": row["uid"], "type": "Feature", "geometry": geometry,
                                           "properties": row}}

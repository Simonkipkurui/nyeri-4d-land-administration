"""Optional explicit PostGIS import. Dry-run requires no DB driver or connection."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # trusted application only

import argparse
import json
import os

from app.config import Settings
from app.data import DataStore


def main(argv=None):
    parser = argparse.ArgumentParser(description="Import a non-authoritative source snapshot into optional PostGIS")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--dry-run", action="store_true", help="Only validate files and show manifest counts; never connect")
    args = parser.parse_args(argv)
    try:
        store = DataStore(args.data_dir or Settings.from_env().data_dir)
        if args.dry_run:
            print(json.dumps({"mode": "dry_run_no_connection", "dataset_id": store.identity,
                              "case_study": store.manifest["case_study"], "counts": store.manifest["counts"]}, indent=2))
            return 0
        dsn = os.getenv("NYERI_POSTGIS_DSN")
        if not dsn:
            raise ValueError("Set NYERI_POSTGIS_DSN explicitly; there is no default database or password")
        try:
            import psycopg
            from psycopg.types.json import Jsonb
        except ImportError as exc:
            raise ValueError("Optional psycopg driver is not installed; see deployment instructions") from exc
        # One transaction; no schema creation, deletes, overwrite, geometry repair or legal updates.
        with psycopg.connect(dsn) as conn:
            with conn.cursor() as cur:
                cur.execute("INSERT INTO research_data.datasets(dataset_id,case_study,manifest,source_hashes) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                            (store.identity, store.manifest["case_study"], Jsonb(store.manifest), Jsonb(store.hashes)))
                for table, collection in (("parcels", store.parcels), ("observations", store.observations),
                                           ("reference_representations", store.references)):
                    # table is an internal constant, never user input. All source values are bound.
                    sql = (f"INSERT INTO research_data.{table}(dataset_id,uid,properties,geom) "
                           "VALUES (%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326)) ON CONFLICT DO NOTHING")
                    cur.executemany(sql, [(store.identity, f["properties"]["uid"], Jsonb(f["properties"]), json.dumps(f["geometry"]))
                                          for f in collection["features"]])
                cur.executemany("INSERT INTO research_data.gazetteer(dataset_id,entity_id,source_entity) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                                [(store.identity, e["id"], Jsonb(e)) for e in store.gazetteer["entities"]])
                cur.executemany("INSERT INTO research_data.processing_lineage(dataset_id,event_id,uid,source_event) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                                [(store.identity, e["event_id"], e["uid"], Jsonb(e)) for e in store.lineage["events"]])
        print(json.dumps({"imported": True, "dataset_id": store.identity, "case_study": store.manifest["case_study"],
                          "counts": store.manifest["counts"], "note": "Source representations only; local API remains file/SQLite-backed."}, indent=2))
        return 0
    except Exception as exc:
        # Driver errors may include connection secrets. Print only safe own validation errors.
        detail = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        print(f"PostGIS import failed: {detail}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

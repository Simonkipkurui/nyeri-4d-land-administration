"""Read-only source snapshot, literal searches and controlled EO output access."""
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
import re

from shapely.geometry import box, shape
from shapely.strtree import STRtree

CORE_FILES = (
    "manifest.json", "parcels.geojson", "observations.geojson", "references.geojson",
    "gazetteer.json", "lineage.json", "methodology.json",
)
ASSET_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,159}\Z")
ASSET_TYPES = {".png": "image/png", ".tif": "image/tiff", ".tiff": "image/tiff",
               ".json": "application/json", ".csv": "text/csv", ".geojson": "application/geo+json",
               ".xml": "application/xml"}


class DataError(ValueError):
    pass


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise DataError("Duplicate JSON object key")
        result[key] = value
    return result


def decode_json(raw: bytes):
    def reject_constant(value):
        raise DataError("Non-finite JSON number")
    try:
        return json.loads(raw, object_pairs_hook=_pairs, parse_constant=reject_constant)
    except (ValueError, UnicodeError) as exc:
        raise DataError("Invalid JSON data") from exc


def checked_path(root: Path, name: str) -> Path:
    """The caller supplies a fixed core name or a validated single filename."""
    path = root / name
    if path.is_symlink() or path.resolve().parent != root.resolve():
        raise DataError("Symlinks and paths outside the data directory are forbidden")
    return path


def required(obj, keys, label):
    if not isinstance(obj, dict) or not set(keys).issubset(obj):
        raise DataError(f"Missing required {label} fields")


def validate_bbox(values):
    if len(values) != 4 or any(not isinstance(v, (float, int)) or isinstance(v, bool)
                               or not math.isfinite(v) for v in values):
        raise ValueError("bbox must contain four finite numbers")
    x0, y0, x1, y1 = values
    if not (-180 <= x0 < x1 <= 180 and -90 <= y0 < y1 <= 90):
        raise ValueError("bbox must be west,south,east,north in EPSG:4326 with increasing bounds")
    return values


class DataStore:
    def __init__(self, data_dir: Path):
        self.root = data_dir.resolve()
        self.hashes = {}
        documents = {}
        for name in CORE_FILES:
            try:
                raw = checked_path(self.root, name).read_bytes()
            except OSError as exc:
                raise DataError(f"Cannot read required source file: {name}") from exc
            self.hashes[name] = hashlib.sha256(raw).hexdigest()
            documents[name] = decode_json(raw)
        self.manifest = documents["manifest.json"]
        required(self.manifest, ["schema_version", "case_study", "generated_at", "analysis_crs",
                                "map_crs", "bbox_wgs84", "bbox_utm", "counts", "screening",
                                "limitations", "provenance"], "manifest")
        if not isinstance(self.manifest["case_study"], str) or not self.manifest["case_study"].strip():
            raise DataError("case_study must be nonempty text")
        if self.manifest["map_crs"] != "EPSG:4326":
            raise DataError("Map data must declare EPSG:4326")
        validate_bbox(self.manifest["bbox_wgs84"])
        required(self.manifest["screening"], ["n", "within_5m", "within_5_fraction", "median_m",
                                            "mean_m", "p90_m", "p95_m", "max_m"], "screening")
        if not isinstance(self.manifest["limitations"], list) or not isinstance(self.manifest["provenance"], list):
            raise DataError("Manifest limitations/provenance must be arrays")
        for entry in self.manifest["provenance"]:
            required(entry, ["relative_path", "sha256", "purpose"], "provenance")
        self.parcels = documents["parcels.geojson"]
        self.observations = documents["observations.geojson"]
        self.references = documents["references.geojson"]
        self.gazetteer = documents["gazetteer.json"]
        self.lineage = documents["lineage.json"]
        self.methodology = documents["methodology.json"]
        for doc, key in [(self.gazetteer, "entities"), (self.lineage, "events"), (self.methodology, "stages")]:
            required(doc, [key, "notes"], key)
            if not isinstance(doc[key], list) or not isinstance(doc["notes"], list):
                raise DataError(f"{key}/notes must be arrays")
        self.by_uid = {}
        self.geometry = []
        for collection, allowed in [(self.parcels, {"Polygon", "MultiPolygon"}),
                                    (self.observations, {"Point"}),
                                    (self.references, {"Polygon", "MultiPolygon"})]:
            required(collection, ["type", "features"], "FeatureCollection")
            if collection["type"] != "FeatureCollection" or not isinstance(collection["features"], list):
                raise DataError("Invalid FeatureCollection")
            seen = set()
            for feature in collection["features"]:
                required(feature, ["type", "id", "properties", "geometry"], "feature")
                uid = feature["properties"].get("uid")
                if not isinstance(uid, str) or not uid or uid != feature["id"] or uid in seen:
                    raise DataError("Feature UIDs must be unique, nonempty and equal to id")
                seen.add(uid)
                if feature["type"] != "Feature" or feature["geometry"].get("type") not in allowed:
                    raise DataError("Unexpected geometry type")
                try:
                    geom = shape(feature["geometry"])
                    if geom.is_empty or any(not math.isfinite(v) for v in geom.bounds):
                        raise ValueError("Empty/nonfinite geometry")
                    x0, y0, x1, y1 = geom.bounds
                    if not (-180 <= x0 <= x1 <= 180 and -90 <= y0 <= y1 <= 90):
                        raise ValueError("Geometry outside WGS84 bounds")
                except Exception as exc:
                    raise DataError("Unreadable source geometry; no automatic repair") from exc
                if collection is self.parcels:
                    required(feature["properties"], ["parcel_id", "registration_area", "map_sheet", "record_status",
                                                     "boundary_type", "valid_from", "valid_to", "source"], "parcel")
                    if feature["properties"]["record_status"] not in {"PREPARED", "REVIEW"}:
                        raise DataError("Reference/nonactive status in active parcels")
                    self.by_uid[uid] = feature
                    self.geometry.append(geom)
        self.features = self.parcels["features"]
        self.index = STRtree(self.geometry)
        self.search_text = [" ".join(str(f["properties"].get(k) or "") for k in
                                     ("uid", "parcel_id", "registration_area", "map_sheet", "source", "original_name", "parent_id")).casefold()
                            for f in self.features]
        self.obs_by_uid = defaultdict(list)
        for feature in self.observations["features"]:
            self.obs_by_uid[feature["properties"].get("nearest_parcel_uid")].append(feature["properties"])
        self.history_by_uid = defaultdict(list)
        for event in self.lineage["events"]:
            self.history_by_uid[event.get("uid")].append(event)
        statuses = Counter(f["properties"]["record_status"] for f in self.features)
        actual = {"active_parcels": len(self.features), "prepared": statuses["PREPARED"],
                  "review": statuses["REVIEW"], "observations": len(self.observations["features"]),
                  "references": len(self.references["features"]), "gazetteer_entities": len(self.gazetteer["entities"])}
        required(self.manifest["counts"], actual, "counts")
        if any(type(self.manifest["counts"][k]) is not int or self.manifest["counts"][k] != value
               for k, value in actual.items()):
            raise DataError("Manifest counts disagree with the source snapshot")
        identity_data = {"data_directory": str(self.root), "case": self.manifest["case_study"], "hashes": self.hashes}
        self.identity = hashlib.sha256(json.dumps(identity_data, sort_keys=True).encode()).hexdigest()

    def search(self, q, status, sheet, bbox, limit, offset):
        candidates = None
        if bbox is not None:
            candidates = set(int(i) for i in self.index.query(box(*bbox), predicate="intersects"))
        query = q.strip().casefold()
        matches = []
        for index, feature in enumerate(self.features):
            props = feature["properties"]
            if candidates is not None and index not in candidates:
                continue
            if status and props["record_status"] != status:
                continue
            if sheet and props["map_sheet"].casefold() != sheet.strip().casefold():
                continue
            if query and query not in self.search_text[index]:
                continue
            matches.append(props)
        return {"total": len(matches), "items": matches[offset:offset + limit], "limit": limit, "offset": offset}

    def search_gazetteer(self, query):
        query = query.strip().casefold()
        entities = []
        for entity in self.gazetteer["entities"]:
            text = " ".join(str(entity.get(k) or "") for k in ("id", "name", "registration_area", "map_sheet"))
            text += " " + " ".join(entity.get("aliases", []))
            parcel_match = any(query in str(self.by_uid.get(uid, {}).get("properties", {}).get("parcel_id") or "").casefold()
                               for uid in entity.get("parcel_uids", [])) if query else False
            if not query or query in text.casefold() or parcel_match:
                entities.append(entity)
        return {**self.gazetteer, "entities": entities}

    def eo(self):
        root = self.root / "eo"
        if root.is_symlink():
            raise DataError("EO directory must not be a symlink")
        defaults = {
            "status.json": {"state": "not_run", "summary": "EO processing has not been run for this source snapshot.",
                            "epochs": [], "warnings": [], "files": [], "metrics": {}, "retrieved_at": None},
            "layers.json": {"layers": [], "notes": ["No EO layers available."]},
            "parcel_signals.json": {"by_uid": {}, "notes": ["No exploratory parcel signals available."]},
        }
        docs = {}
        for filename, default in defaults.items():
            path = checked_path(root, filename)
            if path.exists():
                try:
                    docs[filename] = decode_json(path.read_bytes())
                except OSError as exc:
                    raise DataError("EO output cannot be read") from exc
            else:
                docs[filename] = default
        status, layers, signals = (docs[k] for k in defaults)
        required(status, ["state", "summary", "epochs", "warnings", "files", "metrics", "retrieved_at"], "EO status")
        required(layers, ["layers", "notes"], "EO layers")
        required(signals, ["by_uid", "notes"], "EO signals")
        if status["state"] not in {"not_run", "completed", "partial", "blocked"}:
            raise DataError("Invalid EO state")
        if not all(isinstance(status[k], list) for k in ("epochs", "warnings", "files")) or not isinstance(status["metrics"], dict):
            raise DataError("Invalid EO status shape")
        if not isinstance(layers["layers"], list) or not isinstance(signals["by_uid"], dict):
            raise DataError("Invalid EO layers/signals shape")
        return {"status": status, "layers": layers, "metrics": status["metrics"], "parcel_signals": signals}

    def eo_asset(self, filename):
        if not ASSET_NAME.fullmatch(filename) or ".." in filename or Path(filename).suffix.lower() not in ASSET_TYPES:
            raise FileNotFoundError("Unknown EO asset")
        output = self.eo()
        whitelist = set()
        for entry in output["status"]["files"]:
            if isinstance(entry, str):
                whitelist.add(entry)
            elif isinstance(entry, dict):
                for key in ("filename", "path", "name"):
                    if isinstance(entry.get(key), str):
                        whitelist.add(entry[key])
        if filename not in whitelist:
            raise FileNotFoundError("Unknown EO asset")
        path = checked_path(self.root / "eo", filename)
        if not path.is_file():
            raise FileNotFoundError("Unknown EO asset")
        return path, ASSET_TYPES[path.suffix.lower()]

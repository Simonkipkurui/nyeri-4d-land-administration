"""Verified independent study databases; canonical access never elevates source actors."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import shutil
import ssl
import tempfile
from urllib.parse import urlsplit

from fastapi import HTTPException
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app.config import ROOT, env_text
from app.data import ASSET_NAME, DataError, DataStore, decode_json
from app.pg_runtime import PgRuntime
from app.pg_store import PgStore, dataset_identity, make_pool

ROLE_ORDER = {"viewer": 0, "reviewer": 1, "admin": 2}
STUDY_PATHS = {"nyeri": ("data", "DATABASE_URL"), "kisii": ("studies/kisii/data", "KISII_DATABASE_URL")}
EVIDENCE_FILES = {"summary.json": "evidence/summary.json", "source_eo_adequacy.csv": "evidence/source_eo_adequacy.csv",
                  "reference_review_template.csv": "reference_validation/reference_review_template.csv",
                  "validation_result.json": "reference_validation/validation_result.json"}


@dataclass(frozen=True)
class PortalSettings:
    public_url: str
    database_urls: dict = field(repr=False)
    root: Path = ROOT
    session_seconds: int = 28800

    @classmethod
    def from_env(cls):
        selector = env_text("PORTAL_CA_BUNDLE", "certifi")
        if selector == "certifi":
            import certifi
            ca = certifi.where()
        elif selector == "system":
            ca = ssl.get_default_verify_paths().cafile
        else:
            raise ValueError("PORTAL_CA_BUNDLE must select certifi or system")
        if not ca or not Path(ca).is_file():
            raise ValueError("Selected TLS trust bundle is unavailable")
        urls = {}
        for _, name in STUDY_PATHS.values():
            uri = env_text(name)
            try:
                params = conninfo_to_dict(uri)
                parsed = urlsplit(uri)
                if not uri.startswith(("postgresql://", "postgres://")) or not parsed.hostname or parsed.fragment:
                    raise ValueError()
                if params.get("sslmode") != "verify-full" or params.get("hostaddr"):
                    raise ValueError()
                # Explicit trusted CA, not libpq's platform-dependent ~/.postgresql fallback.
                urls[name] = make_conninfo(uri, sslrootcert=str(Path(ca).resolve()))
            except Exception:
                raise ValueError(f"{name} requires a complete TLS verify-full PostgreSQL URI; details suppressed") from None
        try:
            seconds = int(env_text("NYERI_SESSION_SECONDS", "28800"))
        except ValueError:
            raise ValueError("Session duration must be an integer; details suppressed") from None
        return cls(env_text("APP_PUBLIC_URL"), urls, session_seconds=seconds).validate()

    def validate(self):
        try:
            p = urlsplit(self.public_url)
            if (p.scheme != "https" or not p.hostname or p.path or p.query or p.fragment or p.username or p.password
                    or "*" in p.netloc or any(c.isspace() for c in self.public_url) or p.port == 0):
                raise ValueError()
            if not 60 <= self.session_seconds <= 86400:
                raise ValueError()
            targets = []
            for _, name in STUDY_PATHS.values():
                params = conninfo_to_dict(self.database_urls[name])
                ca = params.get("sslrootcert")
                if params.get("sslmode") != "verify-full" or not ca or not Path(ca).is_file() or params.get("hostaddr"):
                    raise ValueError()
                targets.append((params.get("host"), params.get("port", "5432"), params.get("dbname")))
            if targets[0] == targets[1]:
                raise ValueError()
        except Exception:
            raise ValueError("Portal requires an exact HTTPS APP_PUBLIC_URL, bounded sessions and two independent verify-full databases with explicit trusted CA; details suppressed") from None
        return self


def safe_file(root, relative):
    root = Path(root).resolve()
    path = root / relative
    if not path.resolve().is_relative_to(root) or not path.is_file():
        raise DataError("Verified file unavailable")
    if any(p.is_symlink() for p in (path, *path.parents) if p == root or p.is_relative_to(root)):
        raise DataError("Symlink assets are forbidden")
    return path


def verified_root(pool, identity, root, temporary):
    """Only restore CSV newline bytes into a private copy if the DB hash proves them."""
    with pool.connection() as conn:
        row = conn.execute("SELECT documents->'artifact_hashes' AS artifact_hashes FROM research_data.datasets WHERE dataset_id=%s", (identity,)).fetchone()
    if not row:
        raise DataError("Required snapshot is not imported")
    repairs = {}
    for name, digest in (row["artifact_hashes"] or {}).items():
        parts = Path(name).parts
        if len(parts) != 2 or parts[0] not in {"eo", "evidence", "reference_validation"} or not ASSET_NAME.fullmatch(parts[1]) or ".." in parts[1]:
            raise DataError("Invalid snapshot artifact path")
        raw = safe_file(root, name).read_bytes()
        if hashlib.sha256(raw).hexdigest() == digest:
            continue
        if Path(name).suffix.lower() != ".csv":
            raise DataError("Snapshot artifact hash mismatch")
        lf = raw.replace(b"\r\n", b"\n")
        candidate = next((b for b in (lf, lf.replace(b"\n", b"\r\n")) if hashlib.sha256(b).hexdigest() == digest), None)
        if candidate is None:
            raise DataError("CSV mismatch is not a verified newline conversion")
        repairs[name] = candidate
    if not repairs:
        return root
    if any(p.is_symlink() for p in root.rglob("*")):
        raise DataError("Source tree contains symlinks")
    temp = tempfile.TemporaryDirectory(prefix="verified-portal-")
    temporary.append(temp)
    copied = Path(temp.name) / "data"
    shutil.copytree(root, copied, copy_function=shutil.copyfile)
    copied.chmod(0o700)
    for directory in copied.rglob('*'):
        if directory.is_dir():directory.chmod(0o700)
    for name, raw in repairs.items():
        (copied / name).write_bytes(raw)
    return copied


@dataclass
class Study:
    key: str
    label: str
    store: PgStore
    runtime: PgRuntime
    search_records: list = field(default_factory=list, repr=False)

    def summary(self):
        m = self.store.manifest
        return {"key": self.key, "label": self.label, "dataset_id": self.store.identity,
                **{k: m[k] for k in ("counts", "analysis_crs", "bbox_wgs84")}}


class PortalRegistry:
    def __init__(self, settings):
        self.settings, self.studies, self.pools, self.temporary = settings, {}, [], []

    @property
    def auth(self):
        return self.studies["nyeri"].runtime

    def initialize(self):
        try:
            config = decode_json(safe_file(self.settings.root, "studies.json").read_bytes())
            if set(config) != set(STUDY_PATHS):
                raise DataError("Exactly Nyeri and Kisii must be configured")
            def initialize_study(entry):
                key, c = entry
                relative, env = STUDY_PATHS[key]
                identity = c["dataset_id"]
                if c["data_dir"] != relative or c["database_env"] != env or len(identity) != 64 or any(x not in "0123456789abcdef" for x in identity):
                    raise DataError("Invalid immutable study configuration")
                root = self.settings.root / relative
                pool = make_pool(self.settings.database_urls[env])
                pool.resize(min_size=0, max_size=2)
                pool.timeout=60  # Allow a bounded serverless cold-start window.
                self.pools.append(pool)
                pool.open()
                root = verified_root(pool, identity, root, self.temporary)
                source = DataStore(root)
                if dataset_identity(source) != identity or source.manifest["case_study"] != c["case_study"]:
                    raise DataError("Packaged source identity differs from configured snapshot")
                store, runtime = PgStore(pool, identity, root, verified_source=source), PgRuntime(pool, identity)
                runtime.initialize()
                return key, Study(key, c["case_study"], store, runtime, [f['properties'] for f in source.features])
            # Independent pools can be verified concurrently. The executor waits for
            # both workers before cleanup on any failure; no half-ready registry leaks.
            with ThreadPoolExecutor(max_workers=2) as executor:
                prepared = dict(executor.map(initialize_study, sorted(config.items())))
            self.studies.update(prepared)
            self.check_portal_schema()
        except BaseException:
            self.close()
            raise

    def close(self):
        for pool in self.pools:
            pool.close()
        for temp in self.temporary:
            temp.cleanup()
        self.pools.clear()
        self.temporary.clear()

    def check_portal_schema(self):
        with self.auth.connection() as conn:
            row = conn.execute("""SELECT has_table_privilege(current_user,'research_auth.portal_access','SELECT') AS access_read,
                has_table_privilege(current_user,'research_auth.portal_access','INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER') AS access_write,
                has_table_privilege(current_user,'research_auth.portal_feedback','SELECT') AS feedback_read,
                has_table_privilege(current_user,'research_auth.portal_feedback','INSERT') AS feedback_insert,
                has_table_privilege(current_user,'research_auth.portal_feedback','UPDATE,DELETE,TRUNCATE,TRIGGER') AS feedback_mutable""").fetchone()
            guards = conn.execute("""SELECT tgname FROM pg_trigger WHERE tgrelid='research_auth.portal_feedback'::regclass
                AND tgenabled IN ('O','A')""").fetchall()
            if not row["access_read"] or row["access_write"] or not row["feedback_read"] or not row["feedback_insert"] or row["feedback_mutable"] or not {"portal_feedback_immutable", "portal_feedback_truncate", "portal_feedback_validate"} <= {r["tgname"] for r in guards}:
                raise DataError("Portal schema guards or least-privilege grants are missing")
            preferences = conn.execute("""SELECT has_table_privilege(current_user,'research_auth.portal_preferences','SELECT') AS read,
                has_table_privilege(current_user,'research_auth.portal_preferences','INSERT') AS insert,
                has_table_privilege(current_user,'research_auth.portal_preferences','UPDATE') AS update,
                has_table_privilege(current_user,'research_auth.portal_preferences','DELETE,TRUNCATE,TRIGGER') AS elevated""").fetchone()
            if not preferences or not all(preferences[k] for k in ('read','insert','update')) or preferences['elevated']:
                raise DataError('Display preferences migration or least-privilege grants are missing')

    def authorize(self, token, key, canonical=None, grant=None):
        if key not in self.studies:
            raise HTTPException(404, "Unknown study")
        canonical = canonical or self.auth.session_user(token)
        if not canonical or canonical["role"] not in ROLE_ORDER:
            raise HTTPException(401, "Sign-in required")
        if grant is None:
            with self.auth.connection() as conn:
                grant = conn.execute("SELECT actor_username,role_limit FROM research_auth.portal_access WHERE username=%s AND study_key=%s",
                                     (canonical["username"], key)).fetchone()
        if not grant or grant["role_limit"] not in ROLE_ORDER:
            raise HTTPException(403, "Study access has not been granted")
        study = self.studies[key]
        with study.runtime.connection() as conn:
            actor = conn.execute("SELECT username,role,enabled FROM research_auth.users WHERE username=%s", (grant["actor_username"],)).fetchone()
        if not actor or not actor["enabled"] or actor["role"] not in ROLE_ORDER:
            raise HTTPException(403, "Mapped source account is unavailable or disabled")
        role = min((canonical["role"], actor["role"], grant["role_limit"]), key=ROLE_ORDER.get)
        return study, {"username": actor["username"], "role": role}

    def accessible(self, token, selection="all", canonical=None):
        canonical=canonical or self.auth.session_user(token)
        if not canonical:raise HTTPException(401,'Sign-in required')
        if selection != "all":
            return [self.authorize(token, selection, canonical)[0]]
        with self.auth.connection() as conn:
            rows=conn.execute('SELECT study_key,actor_username,role_limit FROM research_auth.portal_access WHERE username=%s',(canonical['username'],)).fetchall()
        grants={row['study_key']:row for row in rows}
        items = []
        for key in sorted(self.studies):
            if key not in grants:continue
            try:
                items.append(self.authorize(token, key, canonical, grants[key])[0])
            except HTTPException as exc:
                if exc.status_code != 403:
                    raise
        return items


def gazetteer_tree(study):
    def node(identifier, name, kind, children=(), entity=None):
        entity = entity or {}
        boxes = [c["bbox"] for c in children if c["bbox"]]
        bounds = entity.get("bbox_wgs84") or ([min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)] if boxes else None)
        return {"id": identifier, "name": name, "kind": kind, "study": study.key, "dataset_id": study.store.identity,
                "source_refs": sorted(set(entity.get("source_refs", []) + [r for c in children for r in c["source_refs"]])),
                "bbox": bounds, "bbox_wgs84": bounds, "parcel_uids": sorted(set(entity.get("parcel_uids", []) + [u for c in children for u in c["parcel_uids"]])),
                "source_name":entity.get('name',name),"normalized_name":name.casefold().strip(),"aliases":entity.get('aliases',[]),
                "legal_date_unknown":not(entity.get('valid_from') or entity.get('valid_to')),"valid_from":entity.get('valid_from'),"valid_to":entity.get('valid_to'), "not_official_administrative_hierarchy": True,
                "children": list(children)}
    groups = {}
    for entity in study.store.gazetteer["entities"]:
        context = entity.get("registration_area") or "Unspecified source registration context"
        leaf = node(f"{study.key}:source:{entity['id']}", entity["name"], "source_unit", entity=entity)
        leaf.update(source_id=entity["id"], map_sheet=entity.get("map_sheet"), centroid_wgs84=entity.get("centroid_wgs84"))
        groups.setdefault(context, []).append(leaf)
    contexts = [node(f"{study.key}:registration:{hashlib.sha256(name.encode()).hexdigest()[:16]}", name, "registration_context", sorted(leaves, key=lambda x: x["id"])) for name, leaves in sorted(groups.items())]
    return node(study.key, study.label, "study", contexts)

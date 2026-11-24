"""FastAPI local file-backed API. No registry, payment or external service writes."""
from contextlib import asynccontextmanager
import hmac
import logging
import math
from pathlib import Path
import sqlite3
from typing import Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.config import Settings
from app.data import DataError, DataStore, validate_bbox
from app.runtime import LoginError, RateLimited, RuntimeDB, TransitionError
from app.security import csrf_for

logger = logging.getLogger(__name__)
COOKIE_NAME = "research_session"
MAX_BODY = 32 * 1024


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class LoginBody(StrictModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class ResearchBody(StrictModel):
    @field_validator("*", mode="before")
    @classmethod
    def normalize_text(cls, value):
        if isinstance(value, str):
            if any(ord(c) < 32 and c not in "\n\r\t" for c in value):
                raise ValueError("Control characters are not permitted")
            return value.strip()
        return value


class RequestBody(ResearchBody):
    parcel_uid: str = Field(min_length=1, max_length=200)
    request_type: Literal["boundary_discrepancy", "source_correction", "information_request"]
    summary: str = Field(min_length=1, max_length=2000)
    evidence_ref: str | None = Field(default=None, max_length=1000)


class EventBody(ResearchBody):
    action: Literal["start_review", "request_evidence", "refer_survey", "refer_registrar", "close_review"]
    notes: str = Field(min_length=1, max_length=4000)
    evidence_ref: str | None = Field(default=None, max_length=1000)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = (settings or Settings.from_env()).validate()

    @asynccontextmanager
    async def lifespan(application):
        pool=None
        if settings.backend=='postgis':
            from app.pg_store import PgStore, make_pool, dataset_identity
            from app.pg_runtime import PgRuntime
            # The stable identity excludes filesystem locations; cloud redeploys retain reviews.
            source=DataStore(settings.data_dir)
            identity=dataset_identity(source)
            if settings.dataset_id and settings.dataset_id!=identity: raise DataError('Configured DATASET_ID does not match packaged snapshot')
            pool=make_pool(settings.database_url);pool.open()
            try:
                store=PgStore(pool,identity,settings.data_dir);db=PgRuntime(pool,identity);db.initialize()
            except Exception as exc:
                pool.close()
                logger.error('PostGIS startup verification failed (%s)',type(exc).__name__)
                raise RuntimeError('PostGIS startup verification failed. Check the verified private settings and imported snapshot; credential details are suppressed.') from None
            except BaseException:
                pool.close();raise
        else:
            store = DataStore(settings.data_dir)
            db = RuntimeDB(settings.runtime_for(store.identity), store.identity)
            db.initialize()
        application.state.data = store
        application.state.db = db
        application.state.pool = pool
        try:yield
        finally:
            if pool:pool.close()

    api = FastAPI(title="4D land administration research API", version="2.0.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    api.state.settings = settings

    @api.middleware("http")
    async def local_security(request: Request, call_next):
        public_paths={'/api/health','/api/login','/api/me','/api/logout'}
        if settings.require_login and request.url.path.startswith('/api/') and request.url.path not in public_paths:
            from starlette.concurrency import run_in_threadpool
            try:user=await run_in_threadpool(request.app.state.db.session_user,request.cookies.get(COOKIE_NAME))
            except Exception:
                return JSONResponse({'detail':'Database temporarily unavailable; try again shortly.'},status_code=503,headers={'Cache-Control':'no-store'})
            if not user:return JSONResponse({'detail':'Private research application: sign-in required.'},status_code=401,headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
            request.state.auth_user=user
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            if origin:
                parsed = urlsplit(origin)
                expected = urlsplit(settings.public_url if settings.mode=='hosted' else str(request.url))
                if parsed.scheme not in {"http", "https"} or parsed.netloc != expected.netloc or parsed.scheme != expected.scheme or parsed.path or parsed.query or parsed.fragment:
                    return JSONResponse({"detail": "Cross-origin writes are forbidden"}, status_code=403)
            if request.headers.get("sec-fetch-site") == "cross-site":
                return JSONResponse({"detail": "Cross-site writes are forbidden"}, status_code=403)
            size = 0
            chunks = []
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_BODY:
                    return JSONResponse({"detail": "Request body exceeds 32 KiB"}, status_code=413)
                chunks.append(chunk)
            request._body = b"".join(chunks)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cache-Control"] = "no-store"
        response.headers['X-Robots-Tag']='noindex, nofollow'
        if settings.mode=='hosted':response.headers['Strict-Transport-Security']='max-age=31536000'
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob: https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/; font-src 'self'; connect-src 'self'; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        return response

    hosts=[urlsplit(settings.public_url).hostname] if settings.mode=='hosted' else ['localhost','127.0.0.1','[::1]']
    api.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)
    if settings.backend=='postgis':
        import psycopg
        from psycopg_pool import PoolTimeout
        async def pg_error(request,exc):
            logger.error('PostgreSQL operation failed (%s)',type(exc).__name__)
            return JSONResponse({'detail':'Database temporarily unavailable; retry shortly or contact the application administrator.'},status_code=503)
        api.add_exception_handler(psycopg.Error,pg_error)
        api.add_exception_handler(PoolTimeout,pg_error)

    @api.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # Do not echo rejected passwords, user data or source objects in errors.
        return JSONResponse({"detail": [{"loc": list(item["loc"]), "msg": item["msg"], "type": item["type"]}
                                        for item in exc.errors()]}, status_code=422)

    @api.exception_handler(DataError)
    async def data_error(request, exc):
        logger.warning("Source/EO validation failed: %s", exc)
        return JSONResponse({"detail": "Source or EO output is unavailable or invalid; run the local check command and inspect EO status."}, status_code=503)

    @api.exception_handler(sqlite3.Error)
    async def database_error(request, exc):
        logger.error("Local research runtime error (%s)", type(exc).__name__)
        return JSONResponse({"detail": "Local research runtime is unavailable; run the local check command."}, status_code=503)

    @api.exception_handler(Exception)
    async def unexpected_error(request, exc):
        logger.error("Unhandled local API error (%s)", type(exc).__name__)
        return JSONResponse({"detail": "An internal local API error occurred."}, status_code=500)

    def data(request: Request):
        return request.app.state.data

    def database(request: Request):
        return request.app.state.db

    def current_user(request: Request, db=Depends(database)):
        user = getattr(request.state,'auth_user',None) or db.session_user(request.cookies.get(COOKIE_NAME))
        if not user:
            raise HTTPException(401, "Login required")
        return user

    def csrf_user(request: Request, user=Depends(current_user)):
        actual = request.headers.get("X-CSRF-Token", "")
        expected = csrf_for(request.cookies[COOKIE_NAME])
        if not hmac.compare_digest(actual.encode(), expected.encode()):
            raise HTTPException(403, "Missing or invalid CSRF token")
        return user

    def reviewer(user=Depends(csrf_user)):
        if user["role"] not in {"reviewer", "admin"}:
            raise HTTPException(403, "Reviewer or admin role required")
        return user

    def frontend(name, media_type="text/html"):
        path = settings.web_dir / name
        if not path.is_file() or path.is_symlink():
            raise HTTPException(503, "Research frontend asset is unavailable")
        return FileResponse(path, media_type=media_type)

    @api.get("/", include_in_schema=False)
    @api.get("/home", include_in_schema=False)
    def index():
        return frontend("home.html")

    @api.get("/workspace", include_in_schema=False)
    def workspace():
        return frontend("index.html")

    @api.get("/signin", include_in_schema=False)
    def sign_in_page():
        return frontend("signin.html")

    @api.get("/register", include_in_schema=False)
    def registration_page():
        return frontend("register.html")

    PUBLIC_ASSETS = {
        "public.css": "text/css", "workspace.css": "text/css",
        "public.js": "text/javascript", "satellite.js": "text/javascript",
        "nyeri-mark.svg": "image/svg+xml", "landscape.jpg": "image/jpeg",
        "roboto-400.woff2": "font/woff2", "roboto-500.woff2": "font/woff2",
        "roboto-700.woff2": "font/woff2", "ROBOTO_LICENSE.txt": "text/plain",
    }

    @api.get("/static/{name}", include_in_schema=False)
    def static_asset(name: str):
        if name not in PUBLIC_ASSETS:
            raise HTTPException(404, "Unknown public frontend asset")
        return frontend(name, PUBLIC_ASSETS[name])

    @api.get("/api/health")
    def health(store=Depends(data)):
        if settings.backend=='postgis':
            with store.pool.connection() as conn:conn.execute('SELECT 1')
        if settings.require_login:return {'status':'ok','mode':settings.mode,'authentication_required':True,'storage':settings.backend}
        return {"status": "ok", "mode": "local", "case_study": store.manifest["case_study"]}

    @api.get("/api/manifest")
    def manifest(store=Depends(data)):
        return store.manifest

    @api.get("/api/map")
    def map_data(store=Depends(data)):
        return store.map_data() if settings.backend=='postgis' else {"parcels": store.parcels, "observations": store.observations}

    @api.get("/api/parcels")
    def parcels(q: str = Query("", max_length=200),
                status: Literal["PREPARED", "REVIEW"] | None = None,
                sheet: str | None = Query(None, max_length=200),
                limit: int = Query(100, ge=1, le=1000),
                offset: int = Query(0, ge=0, le=1_000_000),
                bbox: str | None = Query(None, max_length=200), store=Depends(data)):
        bounds = None
        if bbox is not None:
            try:
                bounds = validate_bbox([float(part) for part in bbox.split(",")])
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        return store.search(q, status, sheet, bounds, limit, offset)

    @api.get("/api/parcels/{uid}")
    def parcel(uid: str, store=Depends(data)):
        if settings.backend=='postgis':
            result=store.detail(uid)
            if result is None:raise HTTPException(404,'Unknown active parcel UID')
            return result
        feature = store.by_uid.get(uid)
        if feature is None:
            raise HTTPException(404, "Unknown active parcel UID")
        eo = store.eo()
        return {"feature": feature, "observations": store.obs_by_uid.get(uid, []),
                "eo_signal": eo["parcel_signals"]["by_uid"].get(uid), "history": store.history_by_uid.get(uid, [])}

    @api.get("/api/gazetteer")
    def gazetteer(q: str = Query("", max_length=200), store=Depends(data)):
        return store.search_gazetteer(q)

    @api.get("/api/methodology")
    def methodology(store=Depends(data)):
        return store.methodology

    EVIDENCE_FILES = {
        "summary.json": "evidence/summary.json",
        "source_eo_adequacy.csv": "evidence/source_eo_adequacy.csv",
        "reference_review_template.csv": "reference_validation/reference_review_template.csv",
        "validation_result.json": "reference_validation/validation_result.json",
    }

    def evidence_path(name):
        if name not in EVIDENCE_FILES:
            raise HTTPException(404, "Unknown evidence output")
        base = settings.data_dir.resolve()
        candidate = base / EVIDENCE_FILES[name]
        if any(p.is_symlink() for p in (candidate, candidate.parent)) or not candidate.is_file() or not candidate.resolve().is_relative_to(base):
            raise HTTPException(404, "Evidence output unavailable; run the evidence preparation scripts")
        return candidate

    @api.get("/api/evidence")
    def evidence(request: Request):
        if settings.backend=='postgis':return request.app.state.data.evidence
        import json
        import hashlib
        try:
            summary = json.loads(evidence_path("summary.json").read_text(encoding="utf-8"))
            validation = json.loads(evidence_path("validation_result.json").read_text(encoding="utf-8"))
            # Never label a report current merely because it exists on disk.
            stale = []
            expected_sources = {"manifest.json", "parcels.geojson", "observations.geojson", "lineage.json", "eo/parcel_signals.json", "eo/status.json"}
            if set(summary.get("source_hashes", {})) != expected_sources:
                raise ValueError("Evidence provenance is incomplete")
            for name, expected in summary["source_hashes"].items():
                if name not in expected_sources:
                    raise ValueError("Unexpected source hash key")
                if hashlib.sha256((settings.data_dir / name).read_bytes()).hexdigest() != expected:
                    stale.append(name)
            if validation.get("input_observations_sha256") != hashlib.sha256((settings.data_dir / "observations.geojson").read_bytes()).hexdigest():
                stale.append("validation observations")
            return {"summary": summary, "validation": validation, "stale_inputs": stale,
                    "files": list(EVIDENCE_FILES)}
        except (ValueError, OSError, KeyError):
            raise HTTPException(503, "Evidence report is invalid; regenerate it from the active snapshot")

    @api.get("/api/evidence/files/{filename}")
    def evidence_file(filename: str):
        path = evidence_path(filename)
        return FileResponse(path, filename=filename, media_type="text/csv" if path.suffix == ".csv" else "application/json",
                            content_disposition_type="attachment")

    @api.get("/api/eo")
    def eo(store=Depends(data)):
        return store.eo()

    @api.get("/api/eo/assets/{filename}")
    def eo_asset(filename: str, store=Depends(data)):
        try:
            path, media_type = store.eo_asset(filename)
        except (FileNotFoundError, DataError):
            raise HTTPException(404, "Unknown EO asset")
        # Only PNGs display inline. Tables/rasters are explicitly download-only.
        return FileResponse(path, media_type=media_type, filename=filename,
                            content_disposition_type="inline" if path.suffix.lower() == ".png" else "attachment")

    @api.get("/api/integrations")
    def integrations():
        postgis={'id':'postgis','name':'PostGIS','state':'connected','detail':'Spatial queries and persistent accounts/review history use the configured PostgreSQL/PostGIS database.'} if settings.backend=='postgis' else {"id": "postgis", "name": "PostGIS", "state": "optional_deployment_supplied", "detail": "File/SQLite mode is selected; no live PostGIS connection."}
        return {"items": [
            {"id": "ecitizen", "name": "eCitizen", "state": "disabled", "detail": "No government, registry or payment actions are implemented."},
            {"id": "geonames", "name": "GeoNames", "state": "not_configured", "detail": "Only the source-derived local seed gazetteer is used."},
            {"id": "geoserver", "name": "GeoServer", "state": "optional_deployment_supplied", "detail": "Optional local Docker settings are supplied, not connected or integration-tested. This API makes no OGC compliance claim."},
            postgis,
        ]}

    @api.post("/api/login")
    def login(body: LoginBody, request: Request, response: Response, db=Depends(database)):
        try:
            token, user = db.login(body.username, body.password, settings.session_seconds, request.cookies.get(COOKIE_NAME))
        except RateLimited as exc:
            raise HTTPException(429, str(exc), headers={"Retry-After": "600"}) from exc
        except LoginError as exc:
            raise HTTPException(401, str(exc)) from exc
        response.set_cookie(COOKIE_NAME, token, max_age=settings.session_seconds, httponly=True,
                            samesite="strict", secure=settings.secure_cookie, path="/")
        return {"user": user, "csrf_token": csrf_for(token)}

    @api.get("/api/me")
    def me(request: Request, db=Depends(database)):
        token = request.cookies.get(COOKIE_NAME)
        user = db.session_user(token)
        return {"user": user, "csrf_token": csrf_for(token) if user else None}

    @api.post("/api/logout")
    def logout(request: Request, response: Response, user=Depends(csrf_user), db=Depends(database)):
        db.logout(request.cookies[COOKIE_NAME], user)
        response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="strict", secure=settings.secure_cookie)
        return {"ok": True}

    @api.get("/api/requests")
    def requests(user=Depends(current_user), db=Depends(database)):
        return {"items": db.requests()}

    @api.post("/api/requests", status_code=201)
    def create_request(body: RequestBody, user=Depends(reviewer), db=Depends(database), store=Depends(data)):
        exists=store.has_uid(body.parcel_uid) if settings.backend=='postgis' else body.parcel_uid in store.by_uid
        if not exists:
            raise HTTPException(404, "Unknown active parcel UID")
        return db.create_request(user, body.parcel_uid, body.request_type, body.summary, body.evidence_ref)

    @api.get("/api/requests/{request_id}")
    def request_detail(request_id: str, user=Depends(current_user), db=Depends(database)):
        try:
            return db.request_detail(request_id)
        except KeyError:
            raise HTTPException(404, "Unknown research request")

    @api.post("/api/requests/{request_id}/events")
    def append_event(request_id: str, body: EventBody, user=Depends(reviewer), db=Depends(database)):
        try:
            return db.append_event(user, request_id, body.action, body.notes, body.evidence_ref)
        except KeyError:
            raise HTTPException(404, "Unknown research request")
        except TransitionError as exc:
            raise HTTPException(409, str(exc)) from exc

    return api


app = create_app()

"""One private research API; parcel identities, reviews and evidence remain study-scoped."""
from contextlib import asynccontextmanager
from datetime import date
import hmac
import logging
from typing import Literal
import uuid
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
import psycopg
from psycopg_pool import PoolTimeout
from starlette.concurrency import run_in_threadpool
from starlette.middleware.gzip import GZipMiddleware

from app import reference_candidates
from app.data import DataError, validate_bbox
from app.parcel_comparison import compare_representations
from app.portal_registry import EVIDENCE_FILES, PortalRegistry, PortalSettings, gazetteer_tree, safe_file
from app.runtime import LoginError, RateLimited, RuntimeMismatch, TransitionError, utcnow
from app.security import csrf_for

COOKIE_NAME = "research_session"
MAX_BODY = 32 * 1024
logger = logging.getLogger(__name__)
Selection = Literal["all", "nyeri", "kisii"]
SECURITY_HEADERS = {
    "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY", "X-Robots-Tag": "noindex, nofollow", "Strict-Transport-Security": "max-age=31536000",
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
}


class LoginBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class PreferencesBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    theme: Literal["system", "light", "dark", "contrast"]
    map_palette: Literal["standard", "colour_safe", "monochrome"]


class ResearchBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    @field_validator("*", mode="before")
    @classmethod
    def normalize_text(cls, value):
        if isinstance(value, str):
            if any(ord(c) < 32 and c not in "\n\r\t" for c in value):
                raise ValueError("Control characters are forbidden")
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


class FeedbackBody(ResearchBody):
    study: Literal["nyeri", "kisii"]
    parcel_uid: str | None = Field(default=None, min_length=1, max_length=200)
    topic: str = Field(min_length=1, max_length=100)
    text: str = Field(min_length=1, max_length=4000)
    evidence_ref: str | None = Field(default=None, max_length=1000)


PARCEL_SUMMARY_SQL = "jsonb_build_object('uid',uid,'parcel_id',properties->'parcel_id','registration_area',properties->'registration_area','map_sheet',properties->'map_sheet','record_status',properties->'record_status','id_status',properties->'id_status','boundary_type',properties->'boundary_type','source',properties->'source')"


def search_study(study, q, status, sheet, count):
    where, params = ["dataset_id=%s"], [study.store.identity]
    if q:
        where.append("strpos(search_text,lower(%s))>0")
        params.append(q)
    if status:
        where.append("properties->>'record_status'=%s")
        params.append(status)
    if sheet:
        where.append("lower(properties->>'map_sheet')=lower(%s)")
        params.append(sheet.strip())
    where = " AND ".join(where)
    rank = """CASE WHEN lower(uid)=lower(%s) OR lower(properties->>'parcel_id')=lower(%s) THEN 0
        WHEN strpos(lower(uid),lower(%s))=1 OR strpos(lower(properties->>'parcel_id'),lower(%s))=1 THEN 1 ELSE 2 END""" if q else "2"
    with study.runtime.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        total = conn.execute("SELECT count(*) AS n FROM research_data.parcels WHERE " + where, params).fetchone()["n"]
        rows = conn.execute("SELECT uid," + PARCEL_SUMMARY_SQL + " AS properties," + rank + " AS rank FROM research_data.parcels WHERE " + where + ' ORDER BY rank,uid COLLATE "C" LIMIT %s',
                            ([q] * 4 if q else []) + params + [count]).fetchall()
    return total, [(r["rank"], study.key, r["uid"], {**r["properties"], "study": study.key, "label": study.label, "dataset_id": study.store.identity}) for r in rows]


def history_study(study, q, start, end, count):
    where, params = ["l.dataset_id=%s"], [study.store.identity]
    if q:
        where.append("(strpos(lower(l.source_event::text),lower(%s))>0 OR strpos(p.search_text,lower(%s))>0)")
        params.extend([q, q])
    for value, operator in ((start, ">="), (end, "<=")):
        if value:
            where.append("substring(l.source_event->>'recorded_at',1,10)" + operator + "%s")
            params.append(value.isoformat())
    base = " FROM research_data.processing_lineage l LEFT JOIN research_data.parcels p ON p.dataset_id=l.dataset_id AND p.uid=l.uid WHERE " + " AND ".join(where)
    with study.runtime.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        total = conn.execute("SELECT count(*) AS n" + base, params).fetchone()["n"]
        rows = conn.execute("SELECT l.event_id,l.source_event" + base + ' ORDER BY l.source_event->>\'recorded_at\' DESC NULLS LAST,l.event_id COLLATE "C" LIMIT %s', [*params, count]).fetchall()
    return total, [{**r["source_event"], "event_id": r["event_id"], "study": study.key, "label": study.label,
                    "dataset_id": study.store.identity, "date_kind": "recorded", "not_legal_event": True} for r in rows]


def methodology_items():
    values = [
        ("spatial_search", "Parcel spatial search", "implemented", "Study-scoped PostGIS search and WGS84 map bounds; repeated parcel numbers remain distinct."),
        ("structured_gazetteer", "Structured source gazetteer", "partial", "Study / source registration context / source unit tree, not an official administrative hierarchy."),
        ("entity_name_processing", "Entity and name processing", "partial", "Literal source identifiers, case-insensitive matching and source-unit grouping only; no authoritative aliases or named-entity model."),
        ("geocoding_linking", "Geographic linking", "partial", "Existing source units link to parcel UIDs and source-derived bounds; no address geocoding service."),
        ("temporal_history", "Temporal history", "partial", "Recorded processing/source events only; legal dates remain unknown."),
        ("access_control", "Access control", "implemented", "Canonical enabled sessions, explicit study grants and enabled mapped source actors; least of the three roles."),
        ("tracking", "Research review tracking", "implemented", "Original study ledgers, strict append-only transitions and existing actor/audit provenance; not legal approvals."),
        ("feedback", "Research feedback", "implemented", "Authenticated append-only submissions, study-scoped and author-visible; no source edits."),
        ("openlayers", "OpenLayers mapping", "implemented", "Self-hosted map renderer with separate source identities, case-study selection and EO overlays; validation is recorded separately."),
        ("external_geoserver", "External GeoServer", "pending", "No external GeoServer service is connected or integration-tested."),
        ("geonames", "GeoNames", "pending", "No external place-name lookup; local source-derived entries only."),
        ("ogc", "OGC services", "pending", "GeoJSON research endpoints do not claim WMS/WFS compliance."),
        ("ecitizen", "eCitizen", "pending", "No authorised government or registry connection."),
        ("payment", "Payments", "disabled", "No real or simulated payment or government transaction actions."),
    ]
    return [{"component": c, "label": label, "state": state, "detail": detail, "source_slide": 13, "objective":3} for c, label, state, detail in values]


def create_app(settings: PortalSettings | None = None) -> FastAPI:
    settings = (settings or PortalSettings.from_env()).validate()
    from app.auth0_config import Auth0Config, IdentityDenied
    auth0_config = Auth0Config.from_env()

    @asynccontextmanager
    async def lifespan(api):
        registry = PortalRegistry(settings)
        try:
            await run_in_threadpool(registry.initialize)
            api.state.managed_auth = None
            if auth0_config.enabled:
                from app.auth0_manager import Auth0Manager
                manager = Auth0Manager(registry, auth0_config, settings.public_url, settings.session_seconds)
                await manager.initialize()
                api.state.managed_auth = manager
        except Exception as exc:
            await run_in_threadpool(registry.close)
            logger.error("Portal startup verification failed (%s)", type(exc).__name__)
            raise RuntimeError("Portal startup failed; verify both imported snapshots, runtime migrations, portal grants, Auth0 configuration and trusted TLS settings. Details suppressed.") from None
        api.state.registry = registry
        try:
            yield
        finally:
            await run_in_threadpool(registry.close)

    api = FastAPI(title="4D Land Administration API", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    api.state.settings = settings
    api.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)

    @api.middleware("http")
    async def security(request, call_next):
        def denied(status, detail):
            return JSONResponse({"detail": detail}, status_code=status, headers=SECURITY_HEADERS)
        if request.headers.get("host", "").lower() != urlsplit(settings.public_url).netloc.lower():
            return denied(400, "Canonical host required")
        # Render terminates TLS at its managed proxy. Trust the configured host/origin,
        # not caller-supplied forwarding headers or the internal HTTP hop.
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            # Login bootstraps CSRF, but is still restricted to the exact HTTPS origin.
            if request.headers.get("origin") != settings.public_url or request.headers.get("sec-fetch-site") == "cross-site":
                return denied(403, "Exact same-origin writes required")
            chunks, size = [], 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_BODY:
                    return denied(413, "Request body exceeds 32 KiB")
                chunks.append(chunk)
            request._body = b"".join(chunks)
        if request.url.path.startswith("/api/") and request.url.path not in {"/api/health", "/api/login", "/api/me", "/api/auth/options"}:
            try:
                user = await run_in_threadpool(request.app.state.registry.auth.session_user, request.cookies.get(COOKIE_NAME))
            except Exception as exc:
                logger.error("Session lookup failed (%s)", type(exc).__name__)
                return denied(503, "Authentication service temporarily unavailable")
            if not user:
                return denied(401, "Sign-in required")
            request.state.portal_user=user
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    async def unavailable(request, exc):
        logger.error("Portal operation failed (%s)", type(exc).__name__)
        return JSONResponse({"detail": "Research service temporarily unavailable; contact the administrator."}, status_code=503, headers=SECURITY_HEADERS)
    for error in (psycopg.Error, PoolTimeout, DataError, RuntimeMismatch):
        api.add_exception_handler(error, unavailable)

    @api.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse({"detail": "Invalid request fields or query parameters", "fields": [list(e["loc"]) for e in exc.errors()]}, status_code=422, headers=SECURITY_HEADERS)

    @api.exception_handler(Exception)
    async def unexpected(request, exc):
        logger.error("Portal unexpected error (%s)", type(exc).__name__)
        return JSONResponse({"detail": "Internal research API error"}, status_code=500, headers=SECURITY_HEADERS)

    def registry(request: Request):
        return request.app.state.registry

    def current_user(request: Request, reg=Depends(registry)):
        user = getattr(request.state,'portal_user',None) or reg.auth.session_user(request.cookies.get(COOKIE_NAME))
        if not user:
            raise HTTPException(401, "Sign-in required")
        return user

    def csrf_user(request: Request, user=Depends(current_user)):
        if not hmac.compare_digest(request.headers.get("X-CSRF-Token", "").encode(), csrf_for(request.cookies[COOKIE_NAME]).encode()):
            raise HTTPException(403, "Missing or invalid CSRF token")
        return user

    def scope(key: str, request: Request, reg=Depends(registry), user=Depends(current_user)):
        return reg.authorize(request.cookies.get(COOKIE_NAME), key, user)

    def reviewer(access=Depends(scope), user=Depends(csrf_user)):
        if access[1]["role"] not in {"reviewer", "admin"}:
            raise HTTPException(403, "Effective study reviewer role required")
        return access

    def frontend(name, media="text/html"):
        return FileResponse(safe_file(settings.root / "web", name), media_type=media)

    @api.get("/")
    @api.get("/home")
    def index():
        return frontend("home.html")

    @api.get("/workspace")
    def workspace():
        return frontend("index.html")

    @api.get("/signin")
    def signin():
        return frontend("signin.html")

    @api.get("/register")
    def registration():
        return frontend("register.html")

    PUBLIC_ASSETS={"portal.js":"text/javascript","portal.css":"text/css","public.js":"text/javascript","public.css":"text/css","general.css":"text/css","platform-mark.svg":"image/svg+xml","landscape.jpg":"image/jpeg","roboto-400.woff2":"font/woff2","roboto-500.woff2":"font/woff2","roboto-700.woff2":"font/woff2","ROBOTO_LICENSE.txt":"text/plain"}

    @api.get("/static/{name}")
    def static(name: str):
        if name not in PUBLIC_ASSETS:
            raise HTTPException(404,"Unknown public asset")
        return frontend(name,PUBLIC_ASSETS[name])

    @api.get('/auth/login')
    @api.get('/auth/signup')
    async def managed_start(request: Request):
        manager=getattr(request.app.state,'managed_auth',None)
        if manager is None:raise HTTPException(503,'Managed authentication requires private Auth0 configuration')
        try:return await manager.begin(request,signup=request.url.path=='/auth/signup')
        except RateLimited:raise HTTPException(429,'Managed login limit reached; retry later',headers={'Retry-After':'60'}) from None
        except Exception as exc:
            logger.warning('Managed login start failed (%s)',type(exc).__name__)
            return manager.failed()

    @api.get('/auth/callback')
    async def managed_callback(request: Request):
        manager=getattr(request.app.state,'managed_auth',None)
        if manager is None:raise HTTPException(503,'Managed authentication is not configured')
        return await manager.callback(request)

    @api.get('/auth/logged-out')
    async def managed_logged_out(request: Request):
        manager=getattr(request.app.state,'managed_auth',None)
        if manager is None:raise HTTPException(503,'Managed authentication is not configured')
        return await manager.finish_logout(request)

    @api.get('/api/auth/options')
    def auth_options(request: Request):
        ready=bool(getattr(request.app.state,'managed_auth',None))
        return {'local_login':True,'provider':'auth0','managed_login':ready,
                'signup':ready,'registration_status':'verified_viewer_registration' if ready else 'configuration_required'}

    @api.get("/api/preferences")
    def preferences(user=Depends(current_user), reg=Depends(registry)):
        with reg.auth.connection() as conn:
            row = conn.execute("SELECT theme,map_palette FROM research_auth.portal_preferences WHERE username=%s", (user["username"],)).fetchone()
        return row or {"theme": "system", "map_palette": "standard"}

    @api.put("/api/preferences")
    def save_preferences(body: PreferencesBody, user=Depends(csrf_user), reg=Depends(registry)):
        with reg.auth.connection(write=True) as conn:
            row = conn.execute("""INSERT INTO research_auth.portal_preferences(username,theme,map_palette)
                VALUES (%s,%s,%s) ON CONFLICT(username) DO UPDATE
                SET theme=EXCLUDED.theme,map_palette=EXCLUDED.map_palette,updated_at=now()
                RETURNING theme,map_palette""", (user["username"], body.theme, body.map_palette)).fetchone()
        return row

    @api.get("/api/health")
    def health(reg=Depends(registry)):
        for study in reg.studies.values():
            with study.runtime.connection() as conn:conn.execute('SELECT 1')
        return {"status": "ok", "mode":"hosted", "storage":"postgis", "authentication_required": True}

    @api.post("/api/login")
    def login(body: LoginBody, request: Request, response: Response, reg=Depends(registry)):
        try:
            token, user = reg.auth.login(body.username, body.password, settings.session_seconds, request.cookies.get(COOKIE_NAME))
        except RateLimited:
            raise HTTPException(429, "Login attempt limit reached; retry later", headers={"Retry-After": "600"}) from None
        except LoginError:
            raise HTTPException(401, "Invalid username or password") from None
        response.set_cookie(COOKIE_NAME, token, max_age=settings.session_seconds, httponly=True, secure=True, samesite="strict", path="/")
        return {"user": user, "csrf_token": csrf_for(token)}

    @api.get("/api/me")
    def me(request: Request, reg=Depends(registry)):
        token = request.cookies.get(COOKIE_NAME)
        user = reg.auth.session_user(token)
        manager=getattr(request.app.state,'managed_auth',None)
        if user and manager:
            profile=manager.store.profile(token)
            if profile:user={**user,**profile}
        return {"user": user, "csrf_token": csrf_for(token) if user else None}

    @api.post('/api/logout')
    async def logout(request: Request,response: Response,user=Depends(csrf_user),reg=Depends(registry)):
        token=request.cookies[COOKIE_NAME];manager=getattr(request.app.state,'managed_auth',None);profile=None
        if manager:
            try:profile=await run_in_threadpool(manager.store.profile,token)
            except Exception as exc:logger.warning('Logout provider lookup failed (%s)',type(exc).__name__)
        # Revoke the application session before any provider network operation.
        await run_in_threadpool(reg.auth.logout,token,user)
        response.delete_cookie(COOKIE_NAME,path='/',httponly=True,secure=True,samesite='strict')
        result={'ok':True}
        if manager:
            try:
                if profile:result['logout_url']=await manager.prepare_logout(request,response)
                else:await manager.clear_browser_flows(request,response)
            except Exception as exc:
                logger.warning('Remote logout preparation failed (%s)',type(exc).__name__)
                result['managed_logout_unconfirmed']=bool(profile)
        return result

    @api.get("/api/studies")
    def studies(request: Request, user=Depends(current_user), reg=Depends(registry)):
        items = [{**s.summary(), "effective_role":reg.authorize(request.cookies.get(COOKIE_NAME),s.key,user)[1]["role"]} for s in reg.accessible(request.cookies.get(COOKIE_NAME), canonical=user)]
        keys = [x["key"] for x in items]
        return {"items": items, "default_study": "nyeri" if "nyeri" in keys else next(iter(keys), None)}

    @api.get("/api/search")
    def search(request: Request, q: str = Query("", max_length=200), study: Selection = "all",
               sheet: str | None = Query(None, max_length=200), status: Literal["PREPARED", "REVIEW"] | None = None,
               limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0, le=10000), user=Depends(current_user), reg=Depends(registry)):
        total, rows = 0, []
        for s in reg.accessible(request.cookies.get(COOKIE_NAME), study, user):
            n, found = search_study(s, q.strip(), status, sheet, offset + limit)
            total += n
            rows.extend(found)
        rows.sort(key=lambda r: r[:3])
        return {"items": [r[3] for r in rows[offset:offset + limit]], "total": total, "limit": limit, "offset": offset}

    @api.get("/api/studies/{key}/manifest")
    def manifest(access=Depends(scope)):
        return access[0].store.manifest

    @api.get("/api/studies/{key}/map")
    def map_data(bbox: str | None = Query(None, max_length=200), access=Depends(scope)):
        s = access[0]
        if bbox is None:
            bounds = None
        else:
            try:
                bounds = validate_bbox([float(p) for p in bbox.split(",")])
            except ValueError:
                raise HTTPException(422, "bbox requires increasing west,south,east,north WGS84 bounds") from None
        result = {}
        with s.runtime.connection() as conn:
            for table in ("parcels", "observations"):
                properties = PARCEL_SUMMARY_SQL if table == 'parcels' else 'properties'
                spatial = ' AND ST_Intersects(geom,ST_MakeEnvelope(%s,%s,%s,%s,4326))' if bounds is not None else ''
                params = [s.store.identity, *bounds] if bounds is not None else [s.store.identity]
                rows = conn.execute(f"SELECT uid,{properties} AS properties,ST_AsGeoJSON(geom,15)::jsonb AS geometry FROM research_data.{table} WHERE dataset_id=%s" + spatial + ' ORDER BY source_order', params).fetchall()
                result[table] = {"type": "FeatureCollection", "features": [{"type": "Feature", "id": r["uid"], "properties": r["properties"], "geometry": r["geometry"]} for r in rows]}
        return result

    @api.get("/api/studies/{key}/compare")
    def compare(request: Request, first: str = Query(..., min_length=1, max_length=200),
                second: str = Query(..., min_length=1, max_length=200), access=Depends(scope)):
        if (first == second or any(len(request.query_params.getlist(k)) != 1 for k in ("first", "second"))
                or any(not u.strip() or not u.isprintable() for u in (first, second))):
            raise HTTPException(422, "Select two distinct, nonblank representation UIDs")
        result = compare_representations(access[0], first, second)
        if result is None:
            raise HTTPException(404, "Selection does not identify two unique representations in this study")
        return result

    @api.get("/api/studies/{key}/reference-options")
    def reference_options(request: Request, response: Response, active: str = Query(..., min_length=1, max_length=200),
                          access=Depends(scope)):
        if len(request.query_params.getlist("active")) != 1 or "\x00" in active:
            raise HTTPException(422, "Select one active representation UID")
        result = reference_candidates.reference_options(access[0], active)
        if result is None:
            raise HTTPException(404, "Unknown active parcel UID in this study")
        response.headers["X-Candidate-Criterion"] = reference_candidates.CANDIDATE_CRITERION
        return result

    @api.get("/api/studies/{key}/references/{uid}")
    def archived_reference(uid: str, access=Depends(scope)):
        if len(uid) > 200 or "\x00" in uid:
            raise HTTPException(422, "Invalid archived representation UID")
        result = reference_candidates.reference_feature(access[0], uid)
        if result is None:
            raise HTTPException(404, "Unknown archived representation UID in this study")
        return result

    @api.get("/api/studies/{key}/parcels/{uid}")
    def parcel(uid: str, access=Depends(scope)):
        result = access[0].store.detail(uid)
        if result is None:
            raise HTTPException(404, "Unknown active parcel UID in this study")
        return result

    @api.get("/api/studies/{key}/gazetteer")
    def gazetteer(q: str = Query("", max_length=200), access=Depends(scope)):
        return access[0].store.search_gazetteer(q)

    @api.get("/api/gazetteer/tree")
    def tree(request: Request, study: Selection = "all", user=Depends(current_user), reg=Depends(registry)):
        return {"items": [gazetteer_tree(s) for s in reg.accessible(request.cookies.get(COOKIE_NAME), study, user)], "not_official_administrative_hierarchy": True,
                "notes": ["Hierarchy is derived from source registration contexts and sheets/insets, not official administrative or legal chronology."]}

    @api.get("/api/history")
    def history(request: Request, study: Selection = "all", q: str = Query("", max_length=200), date_from: date | None = None, date_to: date | None = None,
                limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0, le=10000), user=Depends(current_user), reg=Depends(registry)):
        if date_from and date_to and date_from > date_to:
            raise HTTPException(422, "date_from must not be after date_to")
        total, items = 0, []
        for s in reg.accessible(request.cookies.get(COOKIE_NAME), study, user):
            n, rows = history_study(s, q.strip(), date_from, date_to, offset + limit)
            total += n
            items.extend(rows)
        items.sort(key=lambda r: (r["study"], r["event_id"]))
        items.sort(key=lambda r: r.get("recorded_at") or "", reverse=True)
        return {"items": items[offset:offset + limit], "total": total, "limit": limit, "offset": offset, "date_kind": "recorded", "not_legal_history": True}

    @api.get("/api/studies/{key}/eo")
    def eo(access=Depends(scope)):
        return access[0].store.eo()

    @api.get("/api/studies/{key}/eo/assets/{name}")
    def eo_asset(name: str, access=Depends(scope)):
        s = access[0]
        try:
            path, media = s.store.eo_asset(name)
            safe_file(s.store.root, "eo/" + name)
        except (FileNotFoundError, DataError):
            raise HTTPException(404, "Unknown EO asset") from None
        return FileResponse(path, media_type=media, filename=name, content_disposition_type="inline" if path.suffix.lower() == ".png" else "attachment")

    @api.get("/api/studies/{key}/evidence")
    def evidence(access=Depends(scope)):
        return access[0].store.evidence

    @api.get("/api/studies/{key}/evidence/files/{name}")
    def evidence_file(name: str, access=Depends(scope)):
        if name not in EVIDENCE_FILES:
            raise HTTPException(404, "Unknown evidence output")
        path = safe_file(access[0].store.root, EVIDENCE_FILES[name])
        return FileResponse(path, filename=name, media_type="text/csv" if path.suffix == ".csv" else "application/json", content_disposition_type="attachment")

    @api.get("/api/studies/{key}/requests")
    def requests(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0, le=10000), access=Depends(scope)):
        return {"items": access[0].runtime.requests(limit, offset), "limit": limit, "offset": offset}

    @api.post("/api/studies/{key}/requests", status_code=201)
    def create_request(body: RequestBody, access=Depends(reviewer)):
        s, actor = access
        if not s.store.has_uid(body.parcel_uid):
            raise HTTPException(404, "Unknown active parcel UID in this study")
        try:
            return s.runtime.create_request(actor, body.parcel_uid, body.request_type, body.summary, body.evidence_ref)
        except TransitionError as exc:
            raise HTTPException(409, str(exc)) from None
        except ValueError:
            raise HTTPException(422, "Unknown source parcel or mapped actor") from None

    @api.get("/api/studies/{key}/requests/{request_id}")
    def request_detail(request_id: str, access=Depends(scope)):
        try:
            return access[0].runtime.request_detail(request_id)
        except KeyError:
            raise HTTPException(404, "Unknown research request in this study") from None

    @api.post("/api/studies/{key}/requests/{request_id}/events")
    def append_event(request_id: str, body: EventBody, access=Depends(reviewer)):
        try:
            return access[0].runtime.append_event(access[1], request_id, body.action, body.notes, body.evidence_ref)
        except KeyError:
            raise HTTPException(404, "Unknown research request in this study") from None
        except TransitionError as exc:
            raise HTTPException(409, str(exc)) from None

    @api.post("/api/feedback", status_code=201)
    def feedback(body: FeedbackBody, request: Request, user=Depends(csrf_user), reg=Depends(registry)):
        s, _ = reg.authorize(request.cookies.get(COOKIE_NAME), body.study, user)
        if body.parcel_uid and not s.store.has_uid(body.parcel_uid):
            raise HTTPException(404, "Unknown active parcel UID in this study")
        with reg.auth.connection(write=True) as conn:
            row = conn.execute("""INSERT INTO research_auth.portal_feedback
                (id,study_key,dataset_id,username,parcel_uid,topic,text,evidence_ref,created_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                (uuid.uuid4().hex, s.key, s.store.identity, user["username"], body.parcel_uid, body.topic, body.text, body.evidence_ref, utcnow())).fetchone()
            reg.auth._audit(conn, user["username"], "portal_feedback_submitted", row["id"], {"study": s.key, "dataset_id": s.store.identity, "parcel_uid": body.parcel_uid})
        return {**row, "study": row["study_key"], "not_source_edit": True}

    @api.get("/api/feedback")
    def feedback_list(request: Request, study: Selection = "all", limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0, le=10000), user=Depends(current_user), reg=Depends(registry)):
        keys = [s.key for s in reg.accessible(request.cookies.get(COOKIE_NAME), study, user)]
        with reg.auth.connection() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            params = (user["username"], keys)
            total = conn.execute("SELECT count(*) AS n FROM research_auth.portal_feedback WHERE username=%s AND study_key=ANY(%s)", params).fetchone()["n"]
            rows = conn.execute("SELECT * FROM research_auth.portal_feedback WHERE username=%s AND study_key=ANY(%s) ORDER BY created_at DESC,id LIMIT %s OFFSET %s", (*params, limit, offset)).fetchall()
        return {"items": [{**r, "study": r["study_key"], "not_source_edit": True} for r in rows], "total": total, "limit": limit, "offset": offset, "visibility": "own_submissions"}

    @api.get("/api/methodology")
    def methodology(user=Depends(current_user)):
        return {"items": methodology_items(), "notes": ["Mapped to the supplied PowerPoint flowchart (slide13) and Objective3 statement/methodology (slides7 and15). Software implementation does not imply formal scientific/legal validation or an authorised external service connection."]}

    @api.get("/api/integrations")
    def integrations(user=Depends(current_user)):
        return {"items": [{"id": "postgis", "name": "PostGIS", "state": "connected", "detail": "Two independently verified databases; study reviews remain in their original database."},
                          *[{"id": i["component"], "name": i["label"], "state": i["state"], "detail": i["detail"]} for i in methodology_items() if i["component"] in {"external_geoserver", "geonames", "ogc", "ecitizen", "payment", "openlayers"}]]}

    return api

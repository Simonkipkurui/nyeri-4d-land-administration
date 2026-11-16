# Local API, authentication and research review implementation

## Working mode and scope

`app/main.py` implements every endpoint in `CONTRACT.md` using FastAPI. Spatial/attribute reads use an in-memory, read-only snapshot of the prepared GeoJSON/JSON files plus Shapely's STRtree. Authentication and research reviews use **separate SQLite runtime files**, not the source dataset. No original GIS file is opened for writing. No endpoint changes geometry, RTK roles, source attributes, legal validity dates, titles or authoritative records.

Case title, CRS, AOI, screening statistics and displayed data counts come from `manifest.json`. Required files/manifest fields, UID uniqueness, allowed geometry types, WGS84 bounds and actual-versus-manifest counts are checked at startup. Missing/invalid sources fail startup rather than inventing defaults. No references are appended to active parcels. `/api/methodology` returns the supplied baseline unchanged; it is not a claim that all runtime or EO stages are complete.

## Start locally

Use Python 3.10+ with `requirements-api.txt` installed. EO dependencies, Docker and PostgreSQL are not required for the working API.

From the project directory, on Windows:

```powershell
# Optional explicit locations; each case must have its own runtime.
$env:NYERI_DATA_DIR = (Resolve-Path .\data).Path
$env:NYERI_RUNTIME_DIR = Join-Path (Get-Location) 'runtime\local-research'
python -I .\app\manage.py init-db
python -I .\app\manage.py create-user researcher --role reviewer
python -I .\app\manage.py check
python -I .\app\manage.py serve --port 8000
```

The `researcher` name above is an operator-created example, **not a shipped account**. `create-user` requires `--role viewer|reviewer|admin`, prompts twice using `getpass`, and refuses an echoing password fallback. There is no password argument, account bootstrap password, registration endpoint or distributed runtime. Passwords must be 12–256 characters. Choose a strong, unique passphrase.

Linux equivalent (absolute project/environment paths may differ):

```bash
python -I /absolute/project/app/manage.py init-db
python -I /absolute/project/app/manage.py create-user researcher --role reviewer
python -I /absolute/project/app/manage.py check
python -I /absolute/project/app/manage.py serve --port 8000
```

Open **http://127.0.0.1:8000/**. `serve` binds **127.0.0.1 only**, disables proxy-header trust, and has no `--host` override. An alternative trusted-code start from the project directory is `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers`. The UI is served only as the explicit `web/index.html` file; no project/data directory is exposed as a static mount.

Settings:

- `NYERI_DATA_DIR`: prepared data directory; defaults to project `data/`.
- `NYERI_RUNTIME_DIR`: explicit isolated runtime directory. By default the API uses `runtime/<snapshot-fingerprint>/`.
- `NYERI_SESSION_SECONDS`: 60–86,400; default 28,800 (8 hours).
- `NYERI_SECURE_COOKIE`: `true`/`false` or `1`/`0`; default false for loopback HTTP. Set true only with correctly configured HTTPS. Remote/proxied deployment requires a separate security review; it is not supplied here.

The fingerprint includes the resolved data-directory path, manifest case and hashes of the seven required source files. Reusing a runtime for a different case, directory or changed snapshot is rejected. For Kisii, point the same code at a separately prepared data directory and a different runtime. Do not change SQLite metadata to defeat this protection. EO outputs are intentionally excluded from the fingerprint and read afresh so EO processing does not invalidate reviews. Switching two cases on the same browser hostname can replace the shared session cookie; each runtime nevertheless rejects the other's session. Use separate browser profiles for concurrent sessions if necessary.

`init-db`/startup create an ignored runtime leaf (`.gitignore` contains `*`) and private POSIX directory/database permissions where supported. Windows operators must also restrict the runtime folder with OS ACLs. **Packaging must exclude all runtime directories, SQLite/WAL/SHM files, caches, secrets and Docker volumes**, even when creating a ZIP rather than using Git. No runtime exists in the supplied application from these tests; all test runtimes are disposable temporary directories. Preserve the complete private runtime, not just selected rows, when backing it up; stop the server or use SQLite's backup mechanism.

## HTTP contract and frontend details

No frontend endpoint/response renaming is required. All data reads can be public on localhost; `/api/requests` and request detail require authentication. An authenticated viewer can read all research requests but cannot mutate them. Reviewer/admin can append reviews. Admin has no API bypass for transitions, history edits or legal approval.

- `GET /api/health`: `{status,mode,case_study}`, with the active manifest case.
- `GET /api/manifest`, `/api/map`, `/api/gazetteer?q=...`, `/api/methodology`: supplied contract shapes.
- `GET /api/parcels`: `q` is literal, case-insensitive substring matching across UID/parcel ID/source/sheet/registration-area/name/parent context; `sheet` is case-insensitive exact matching; `status` is `PREPARED` or `REVIEW`. Filters combine with AND. Default `limit=100`, range 1–1000; `offset=0`, range 0–1,000,000. An offset beyond the result count returns empty items. `bbox=west,south,east,north` must contain four finite, increasing EPSG:4326 bounds; wrapping the antimeridian is not supported. Geometry intersection, not just envelope containment, determines matches. Results are in stable source order.
- `GET /api/parcels/{uid}`: `{feature,observations,eo_signal,history}`. `observations` are the **observation property dictionaries** whose nearest candidate is this UID, not confirmed associations. `history` is source/processing lineage. Unknown and archived-only UIDs return 404.
- `GET /api/eo`: `{status,layers,metrics,parcel_signals}`; `layers` is the object `{layers:[],notes:[]}`, and `parcel_signals` is `{by_uid:{},notes:[]}`. Metrics come from `status.metrics`. Absent files produce explicit `not_run`/empty evidence, never a fabricated image or score. Invalid output produces 503.
- `GET /api/eo/assets/{filename}`: filename must be explicitly listed in the actual EO `status.files`. Strings or records with `filename`, `path` or `name` are accepted; **only a single safe basename** is served. Allowed extensions are PNG, TIF/TIFF, JSON, GeoJSON, CSV and XML. Only PNG is inline; others are download attachments with `nosniff`. Symlinks, traversal, executable/HTML/model files, missing files and unlisted assets are rejected. XML is served as an inert download, never parsed. No upload/model-deserialization endpoint exists.
- `POST /api/login`: `{username,password}` → `{user:{username,role},csrf_token}` and an HttpOnly, SameSite=Strict cookie. `GET /api/me` returns the same authenticated shape or both fields null. Send the returned token as `X-CSRF-Token` on **every subsequent POST**, including logout. `POST /api/logout` invalidates the session and returns `{ok:true}`; it requires a live session and CSRF token (401/403 otherwise).
- `POST /api/requests`: 201 with the request object, initially `status:"submitted"`; input keys and types match the contract. Returned request fields additionally include `created_by`, `created_at`, `updated_at`, and `not_legal_approval:true`.
- `GET /api/requests/{id}`: `{request,events}`. Events include `id,request_id,action,notes,evidence_ref,from_status,to_status,actor,created_at,not_legal_event:true`. Creation itself is recorded as the first `create` event.
- `POST /api/requests/{id}/events`: **`{request,event}`**, where `event` is the single newly appended event. Fetch request detail for the complete history.

All request/event bodies forbid unknown fields and coercion. Text is trimmed; non-text payloads and prohibited control characters are rejected. Summary length is 1–2000, notes 1–4000, evidence at most 1000, UID at most 200 characters. Evidence is inert plain text: the server never fetches it. Writes are limited to 32 KiB. Errors use JSON `detail`: 401 unauthenticated/invalid login, 403 CSRF/role/origin, 404 missing resource, 409 illegal transition/missing closure evidence, 413 excessive body, 422 validation, 429 repeated login failures, 503 invalid EO/runtime failures. Rejected passwords/input bodies and private exception details are not echoed. There is no CORS wildcard, and non-loopback Host names/cross-origin writes are rejected.

## Strict research state machine

| Current state | Permitted action | Next state |
|---|---|---|
| submitted | start_review | in_review |
| in_review | request_evidence | awaiting_evidence |
| in_review | refer_survey | referred_survey |
| in_review | refer_registrar | referred_registrar |
| awaiting_evidence / referred_survey / referred_registrar | start_review | in_review |
| in_review | close_review | closed |
| closed | none | terminal |

Every action requires notes. Closure additionally requires a nonblank evidence reference and reason. Referral is **only an internal research status**; no authority is contacted. Closure is not legal approval and does not mutate any source or legal field.

## Authentication and audit controls

Passwords use PBKDF2-HMAC-SHA256, 600,000 iterations and a fresh 24-byte salt. Session tokens have 256 bits of randomness, are SHA256-hashed at rest and expire. CSRF tokens are separately derived from the secret session token and not persisted. Login rotates/invalidate the previous session presented by that browser; logout removes it. User disablement is checked on every authenticated request. Repeated failed logins receive a ten-minute per-username throttle after eight failures; this is a local abuse guard, not a production distributed rate limiter.

Research requests and events are append-only tables with SQLite update/delete rejection triggers. Transitions and reviewer role are independently checked by the database trigger; `BEGIN IMMEDIATE` makes the state check/event/audit append atomic against concurrent writers. Authentication, account creation and review mutations append a hash-linked audit log. `check` verifies identity, SQLite integrity/foreign keys and the audit chain. This detects ordinary accidental/offline audit alteration; **it is not cryptographic proof against an administrator controlling the entire disk/code/database**. No endpoint edits/deletes history or approves land rights. Account provisioning is deliberately local CLI only.

## Optional PostGIS and GeoServer — supplied, not connected

Files: `deploy/postgis_schema.sql`, `deploy/import_postgis.py`, `deploy/compose.yml`.

The PostGIS schema is a separate **spatial read replica**, preserving full source properties, manifest/provenance and processing events, with active parcels and archived references in separate tables. Geometry remains EPSG:4326; the manifest retains the analysis CRS. Imports never repair geometry, merge candidates, overwrite records or create legal events. Composite keys include the dataset fingerprint so separate cases/snapshots cannot collide by UID. The API does not silently switch away from its tested files/SQLite mode.

1. Inspect/select supported, security-reviewed images and pin explicit tags or digests. Set required `POSTGIS_IMAGE`, `GEOSERVER_IMAGE`, `POSTGIS_ADMIN_USER`, `POSTGIS_ADMIN_PASSWORD`, `GEOSERVER_ADMIN_USER`, and `GEOSERVER_ADMIN_PASSWORD` in your local process environment. Compose rejects absent values. Example image tags in the file are illustrative, **not a current security endorsement**. Do not commit environment files or distribute secrets; Docker environment inspection can reveal them, so this configuration is for isolated local evaluation only.
2. Explicitly run `docker compose -f deploy/compose.yml config` and then `docker compose -f deploy/compose.yml up -d`. Host ports bind only `127.0.0.1:5433` and `127.0.0.1:8080`. The trusted schema is initialized only for a new PostGIS volume. For an existing dedicated DB, the operator applies the SQL with `psql` separately. Named volumes are runtime state and must not be packaged.
3. First validate without connecting: `python -I deploy/import_postgis.py --data-dir /absolute/prepared/data --dry-run`.
4. A real import additionally needs the optional `psycopg[binary]>=3.1,<4` driver and explicitly configured `NYERI_POSTGIS_DSN` pointing to this dedicated database. Keep connection secrets out of command-line arguments. Run the same importer **without** `--dry-run`. One transaction inserts bound source values; repeated imports of the same fingerprint use `ON CONFLICT DO NOTHING`. No source file is written.
5. Configure GeoServer manually at `http://127.0.0.1:8080/geoserver`. Verify your chosen image actually applies the required administrator credentials before use. Create a **separate read-only database LOGIN role** with only database CONNECT, schema USAGE and table SELECT; do not reuse the importing administrator. Configure the datastore host `postgis`, port `5432`, database `research_spatial`, schema `research_data`. Limit publication to the intended dataset, keep references explicitly separate, and disable transactional WFS (basic/read-only only). Do not enable remote WPS execution. Verify actual capabilities/permissions manually before claiming any service works.

Docker/psql were unavailable here. Image pull/startup, Compose runtime validation, PostgreSQL schema execution/import, GeoServer credential application/datastore/publication, and OGC capabilities are **not tested**. Only importer **dry-run file validation** was executed. `/api/integrations` therefore reports GeoServer/PostGIS as `optional_deployment_supplied`, GeoNames as `not_configured`, eCitizen as `disabled`; none is falsely shown connected. Local FastAPI is not a WMS/WFS/WCS/WPS compliance claim.

## Tests executed

Exact final integration command from the project root:

```bash
python -I -m pytest tests/test_api.py -q
```

**48 passed**. Coverage includes real-data contract/count checks, attributes/spatial searches, pagination/nonfinite bbox errors, unknown/reference UIDs, login/logout, PBKDF2 salts, hashed sessions, expiration/rotation/disablement, CSRF/origin/Host gates, viewer restrictions, admin/reviewer history, every state transition, missing evidence, append-only SQL/tamper protection, audit-chain detection, concurrent event serialization, safe EO paths/downloads/failure handling, password error redaction, payload limits, portable case/runtime isolation, CLI hidden-prompt provisioning, and unchanged source-file SHA256s. A temporary real Uvicorn process was started on loopback, `/api/health` and installed `/` were read, then the process was terminated within the same test run. CLI init/check and PostGIS dry-run subprocesses use `python -I`.

One environment warning remains: the supplied newer Starlette warns that its httpx TestClient adapter is deprecated in favor of httpx2. All tests pass using the supplied dependencies; no EO or extra dependencies were installed. Browser/visual frontend testing and live infrastructure validation remain outside this API test suite.

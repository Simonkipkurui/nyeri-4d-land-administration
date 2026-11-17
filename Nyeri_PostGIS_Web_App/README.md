# Nyeri PostgreSQL/PostGIS web application

This is a dynamic application, not a static HTML delivery. FastAPI serves the browser interface and authenticated HTTP endpoints. PostgreSQL/PostGIS stores parcel geometries, observations, source units, processing lineage, accounts, sessions and research review history. The application does not expose the database connection string to the browser. The hosted configuration requires sign-in for every project-data endpoint, including maps, RTK observations, EO images and evidence downloads.

The supplied Nyeri snapshot contains 3,088 active representations, 598 observations and 891 separate archived/reference representations. Actual Sentinel composites and a proxy-supervised Random Forest are retained. Source representations are not certified unique legal parcels. Software implementation does not resolve absent survey correspondence, datum evidence, legal validity dates, vertical reference or independent model validation.

## Open the actual application

Use `docs/HOSTING.md` for Neon plus Render deployment, or `docs/LOCAL_POSTGIS.md` for a real local PostGIS installation. Do not deploy this project as a Static Site, and do not open `web/index.html` directly. That file is the browser client of the running application; it cannot replace its API and database.

The main server entry point is `python -I scripts/serve_postgis.py`. The trusted database operator entry point is `python -I scripts/postgres_admin.py`. Install `requirements-hosted.txt` with Python 3.10–3.12 before running these commands. Keep passwords in your terminal environment or hosting secret settings, never in source code, chat, a public repository or command arguments. No account or default password is shipped.

## Objectives 2 and 3

Objective 2 includes preserved cadastral source/version provenance, general/fixed boundary evidence status, RTK observation registration, dated EO preprocessing and exploratory change candidates, land-cover RF proxy assessment, evidence-gated horizontal reference validation and a database representation that separates recording time from unsupported legal validity. The Time & validation workspace shows legal-date and height-reference gaps, acquisition windows and source-stratified EO adequacy. `pipeline/validate_references.py` produces residuals only after supported correspondence, independent reference, datum, quality, role and dated-review gates are supplied. It never converts nearest-boundary proximity into RMSE.

Objective 3 includes a private map workspace, parcel/observation search, geographic EO overlays, a source-derived gazetteer, viewer/reviewer/admin application roles, CSRF-protected requests, append-only evidence history and authenticated downloads. Spatial reads use PostGIS, and session/review persistence uses PostgreSQL rather than an ephemeral web-host disk. Research referral statuses do not contact an authority; closure is not cadastral or legal approval. GeoNames, eCitizen and GeoServer are not represented as connected services.

The validated implementation is Nyeri. Kisii and Kitale remain separate study areas and must have their own validated source imports and projected analysis workflows. No results or sources for those areas are fabricated here.

## Verification and limits

`docs/fullstack_tests` records tests executed against a real local PostgreSQL/PostGIS server, including source import, private API protection, spatial queries, persistent reviews, role restrictions and database ledger guards. The source files were checked for immutability. Historical tests/docs retained from the prior file/SQLite package describe that earlier mode, not a cloud deployment. `RELEASE_VERIFICATION.json` is the current release summary.

The Neon database is now configured and verified over certificate-verified TLS, including source counts, restricted permissions and private API sign-in/data access. See `NEON_SETUP_STATUS.json` for the executed hosted-database checks. Startup now batches privilege checks and allows a 120-second idle transaction window for cloud metadata loading; query and lock timeouts remain bounded. The private Render application is now live at https://nyeri-4d-land-administration.onrender.com. See `docs/LIVE_DEPLOYMENT.md` and `LIVE_APP_VERIFICATION.json` for the executed HTTPS/browser checks and the persistent Render startup guard. Free hosting is suitable for a limited research pilot, not an always-on production guarantee. Verify provider quotas, data-location requirements and institutional permission before uploading cadastral/field data. Review the deployment's security and backups before widening access.

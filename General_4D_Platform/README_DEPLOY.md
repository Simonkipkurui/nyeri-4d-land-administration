# 4D Land Administration platform: hosted deployment

This folder is a complete container build of the platform: the national gazetteer, the bitemporal (4D) cadastre for Nyeri, Kisii and Kitale, MapServer WMS/WFS/OGC API, PyWPS processes, vector tiles, the light (script-free) pages, the USSD/SMS channels, the KE-UPI parcel identifier and the DPA 2019 privacy functions.

## How it starts

`deploy/start.sh` runs on every start:

1. `deploy/bootstrap.py` connects with `O3_DATABASE_URL` or, if that is not set, with `DATABASE_URL` and creates a separate database (`O3_DATABASE`, default `fourd_o3`) beside the existing one. Nothing in the existing database is read or changed.
2. On the first start it enables PostGIS and the other extensions, restores `db/o3_release.dump` (about 50 MB once loaded), creates the restricted application role `o3_web_app` and applies `db/grants.sql`. Later starts skip the restore.
3. If no administrator exists it creates one: user `O3_ADMIN_USER` (default `admin`) with `O3_ADMIN_PASSWORD`. When no password is set, a temporary one is written once to the service log.
4. MapServer and PyWPS are pointed at the database and at the public address (`RENDER_EXTERNAL_URL`), the database owner settings are removed from the environment, and uvicorn starts on `$PORT`.

## Settings

| Variable | Needed | Purpose |
|---|---|---|
| `DATABASE_URL` or `O3_DATABASE_URL` | yes | PostgreSQL 14+ owner connection (Neon works). With `O3_DATABASE_URL` the platform uses that database as is. |
| `O3_OWNER_DATABASE_URL` | if `DATABASE_URL` is a restricted login | Owner login (Neon: `neondb_owner`) used only to create and load the separate `fourd_o3` database. |
| `O3_ADMIN_PASSWORD` | recommended | First administrator password (12+ characters, letters and digits). |
| `O3_ADMIN_USER` | no | First administrator user name (default `admin`). |
| `O3_GATEWAY_KEY` | for USSD/SMS | Shared key the SMS/USSD gateway sends in the `X-Gateway-Key` header. Without it `/ussd` and `/sms/inbound` stay closed. |
| `O3_REQUIRE_LOGIN` | no | `1` (default): every page and service needs sign-in. `0`: public read access. |
| `O3_OPEN_SIGNUP` | no | `1` lets people register themselves (with the privacy consent). Default `0`: the administrator creates accounts. |
| `JWT_SECRET` | no | Session signing key. If unset it is derived from the database secret, so sessions survive restarts. |
| `WEB_CONCURRENCY` | no | Worker processes (default 2; use 1 on a 512 MB instance if memory is tight). |

Health check path: `/api/health` (open, no sign-in).

## Accounts

Sign in at `/signin` with the administrator account, open **Admin → Accounts**, create accounts (citizen, surveyor, registrar, planner, admin) and give each person their temporary password. Users change it under **Requests → My account**. Disabled accounts cannot sign in; the administrator cannot disable or demote their own account.

## Checks

`tests/test_hosted.py` (49 checks: sign-in gate, cookies, security headers, account administration, gateway key, WMS/WFS/OGC API/WPS/tiles, request cycle, row-level security, audit chain) and `tests/ui_hosted.py` (browser sign-in, map, accounts, sign-out) run against a started service:

    O3_TEST_URL=https://<service address> O3_TEST_ADMIN_PW=<password> O3_TEST_GATEWAY_KEY=<key> python3 tests/test_hosted.py

## Web client

`web/dist` is the built client that the service serves. After changing `web/src`, rebuild it:

    cd web && npm ci && npx esbuild src/main.js --bundle --minify --outfile=dist/main.js && cp src/*.html src/*.css src/sw.js src/manifest.webmanifest src/*.png dist/

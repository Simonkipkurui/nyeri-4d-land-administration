# Free hosted research deployment: Render + Neon

The proposed configuration is one private Docker web service on Render, connected server-side to a Neon PostgreSQL database with PostGIS. The browser and API share the same HTTPS origin. Accounts, sessions, spatial records and reviews persist in Neon. The application's fixed analytical assets are included in the private deployment image and are available only after sign-in. Do not use a public GitHub repository or deploy an offline snapshot.

## Free-tier constraints checked on 16 November 2026

[Render's official free-service documentation](https://render.com/docs/free) states that free web services sleep after 15 minutes without inbound traffic and may take about one minute to restart. There are 750 free service hours per workspace per month, bandwidth/build quotas, ephemeral local files and no persistent disk, shell access or one-off jobs. Render explicitly advises against using free instances for production. High service-initiated traffic, including access to an external database, may trigger suspension. Render's own free database expires after 30 days, which is why it is not selected for the ongoing research database.

[Neon's current pricing](https://neon.com/pricing), last updated 4 November 2026, lists a permanent free plan without a credit card, 1 GB PostgreSQL storage and 100 CU-hours per project, 5 GB monthly public transfer, automatic compute suspension after five idle minutes, and a six-hour history window subject to a 1 GB limit. [Neon's PostGIS documentation](https://neon.com/docs/extensions/postgis) confirms the extension can be enabled. The tested Nyeri database was about 31 MB before future review growth. This leaves storage headroom, not a promise that all traffic or future study-area data will remain free. Monitor the dashboards, remain on Free and do not enable paid extras unintentionally. These plans have no production uptime SLA.

## Create the private database

Create a Neon Free project in a region suitable for your institutional/data-location requirements. Keep the owner connection URI private. On your computer, extract the application into a normal folder and install Python 3.12. Open PowerShell in that folder and create an isolated environment:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-hosted.txt
$privateUri = Read-Host 'Neon OWNER connection URI (hidden)' -AsSecureString
$env:DATABASE_ADMIN_URL = [System.Net.NetworkCredential]::new('', $privateUri).Password
.\.venv\Scripts\python.exe -I scripts\postgres_admin.py migrate
.\.venv\Scripts\python.exe -I scripts\postgres_admin.py create-app-role
.\.venv\Scripts\python.exe -I scripts\postgres_admin.py import
.\.venv\Scripts\python.exe -I scripts\postgres_admin.py create-user --username researcher --role reviewer
.\.venv\Scripts\python.exe -I scripts\postgres_admin.py check
Remove-Item Env:DATABASE_ADMIN_URL
Remove-Variable privateUri
```

The migrations enable PostGIS, create the spatial and review schemas, and do not create application accounts. `create-app-role` prompts for a strong DATABASE password for a separate `research_app` login; it cannot be the web application user's password. The import prints a content-based dataset ID. Record that nonsecret ID for Render. Account creation separately prompts for the application passphrase; use unique credentials. Repeat `create-user` with `--role viewer` for people who should inspect but not write research reviews. All accounts can view the current study dataset; this version does not provide per-parcel/per-user ownership permissions or public self-registration.

Run the operator commands against a dedicated Neon database. If the `research_app` database role already exists, the CLI refuses to replace it silently. Use your database's administrative password-rotation tools instead. The deployed app has no role-provisioning or migration endpoint. The owner URI must not be added to Render.

## Deploy the web application

Create a PRIVATE GitHub repository containing this extracted application. Connect that repository to a Render **Web Service** using the Docker runtime and Free plan. Use the supplied root `Dockerfile`; `render.yaml` is also provided as a Blueprint configuration. This is not Render's Static Site product. The service serves the interface, API and controlled assets from one application.

Set `APP_MODE=hosted`, `DATA_BACKEND=postgis`, `REQUIRE_LOGIN=true`, and `NYERI_SECURE_COOKIE=true`. Set `APP_PUBLIC_URL` to the exact HTTPS origin assigned by Render, such as `https://your-assigned-service.onrender.com`, without a path. Set `DATASET_ID` to the hash printed by the import. In Render's secret environment settings, set `DATABASE_URL` to the Neon connection URI for the least-privilege **research_app** role, not the owner. Prefer Neon's pooled endpoint. Require `sslmode=verify-full&sslrootcert=system` to verify TLS and the hostname; retain any additional provider-required connection parameters. URL-encode special characters in passwords using the provider connection panel rather than concatenating an unescaped URI manually.

Do not set `DATABASE_ADMIN_URL` on Render. Render provides `PORT`; the server listens on that port. `/api/health` reports readiness without releasing the case name, coordinates or record counts. The app validates the configured origin, private-mode settings, imported dataset and database ledger guards at startup. It fails closed if the database is absent, stale or improperly configured. It does not rebuild or migrate a database during a web deployment.

After deployment, open the assigned HTTPS URL, wait for a possible free-service wake-up, and sign in with the application account provisioned locally. Check the Map, Earth observation, Time & validation, Gazetteer, Review and Methodology workspaces. Create a research request, sign out, and confirm the map API no longer returns data. Restart/redeploy the web service and verify your review still exists in PostgreSQL. These cloud checks require your accounts and are not yet recorded as completed here.

## Operations and privacy

The supplied web role has spatial SELECT permissions and only the authentication/review permissions it needs. It cannot update source geometries, provision users, delete reviews or alter tables. Database-owner access can defeat these safeguards; protect it separately. The app has hashed password storage, expiring hashed sessions, Secure/HttpOnly/SameSite cookies, origin/CSRF checks and persistent account-based login throttling. A shared PostgreSQL login budget also limits all attempted usernames to 20 attempts per minute and 120 per hour before password hashing; this protects a small research service from rotating-name attacks, but an attacker can still cause legitimate users to wait. The budget is not a WAF or a guarantee against denial of service. It does not implement MFA, email-based password reset, file upload, cross-organisation tenancy or a government integration. Account recovery/disablement is an administrator task; use authorised database administration and retain an audit of that intervention.

Back up the database with an owner-authorised PostgreSQL backup mechanism or Neon snapshot facilities, and keep an encrypted copy of the source package independently. Test restoration into a separate database before relying on it. Free-tier history is not a complete backup strategy. Reviews belong to a specific content-based dataset; changing source, EO metadata or evidence outputs creates a new identity and requires a new explicit import. Existing reviews remain with the prior snapshot and must not be reassigned by editing database keys.

Large rasters are not stored as PostGIS raster data; they remain immutable analytical assets in the deployment image. New EO processing is an offline research task, not an unbounded job on the free web service. Uploading institutional cadastral/RTK data to foreign cloud regions may require approval; private login alone does not settle that governance question. This package is deployment-ready configuration, not a claim of a live cloud service or completed production security assessment.

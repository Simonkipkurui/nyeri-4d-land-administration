# Start here: real PostGIS web application

Read `README.md` for the application scope. For a free private deployment, use `docs/HOSTING.md`: Neon PostGIS stores the data and reviews, while Render hosts the dynamic Docker web service. For local database-backed use, follow `docs/LOCAL_POSTGIS.md` and start `scripts/serve_postgis.py` or `Start PostGIS app.cmd` after provisioning.

Do not deploy a Static Site or open the browser client HTML directly. This package's primary deliverable is the running API/database application. The old file/SQLite launchers and their historical test reports are retained only as legacy provenance and are not the hosted application.

Your Neon database has now been configured and verified; see `NEON_SETUP_STATUS.json`. Private database deployment settings are in `.env.render`, and your unique application sign-in is in `.env.research-account`. Open those files locally only; do not upload or share them. The Render web service and its public HTTPS URL are still pending. No default password is supplied. Read `RELEASE_VERIFICATION.json` for historical local tests and `NEON_SETUP_STATUS.json` for the newer hosted-database verification.

# Live Nyeri research application

The private application is live at https://nyeri-4d-land-administration.onrender.com. The existing Render service remains on its Free plan and uses the verified Neon PostgreSQL/PostGIS database. No new paid service or plan was created during repair.

Sign in as `researcher`. The unique application password is stored locally in `.env.research-account`; it is not the database password and is not included in distributable archives. `Open live Nyeri app.cmd` opens the site and copies that password privately for you to paste into the sign-in dialog. Its Windows convenience wrapper has not been executed in this Linux verification environment; the website itself was tested directly.

## Verified operation

The real HTTPS service was checked for private login, Secure/HttpOnly cookies, 3,088 active parcel representations, 598 observations, the 16-entry source gazetteer, protected EO assets, validation caveats and logout revocation. Ten native-browser workflow checks passed, including actual map rendering, parcel selection, EO overlays, the evidence workspace, gazetteer, review workspace and mobile layout. Verification created no fabricated review requests or legal change events. Details are in `LIVE_APP_VERIFICATION.json` and `docs/live_site/verification.json`.

## Deployment repairs and provenance

The malformed Render database value was replaced directly with a complete, verified restricted-role URI. The database password exposed in the earlier trace was rotated; the application sign-in password and source data were not changed. All seven application environment settings were checked through the Render API, and the correct HTTPS origin was obtained from the service rather than guessed.

The Dockerfile now starts the tracked `scripts/render_startup_guard.py` directly. The Render Docker Command can use that same file rather than an embedded workaround. The guard chooses an explicit trusted certificate bundle and retains `sslmode=verify-full`. It verifies source and analytical-file digests against the immutable Neon snapshot. The two CSV files have been restored to their registered byte format and `.gitattributes` prevents Git from normalizing them. For compatibility with existing clones, the guard may restore line endings into a temporary directory only if the restored SHA256 matches exactly. It does not relax integrity checking or change parcel geometry/attributes. The server is bound to the verified directory and canonical snapshot identity. Rejected credential values and exception chains are suppressed.

The corrected source is saved in this local application folder and prepared for an atomic commit to the existing private GitHub repository. `SOURCE_SYNC_STATUS.json` records the actual publication outcome and commit, while `RENDER_DEPLOYMENT_STATUS.json` records the service's deployed state. Earlier release/test reports remain historical; do not mistake their old `neon_account_provisioned:false` or `frontend_deployed:false` values for a current outage.

## Operations

Free Render instances may sleep after inactivity and take about a minute to restart. Free service quotas and Neon compute/transfer limits remain relevant; this is a research deployment, not an uptime SLA or production security certification. Keep your database backups and original source package independently, and test restoration. No government, payment, GeoNames or GeoServer integration is claimed.

All `.env*` files remain private and Git-ignored. Do not upload them. The Render API key can be revoked in your account settings when you no longer want this assistant to have deployment access; revoking it does not stop the running application. Preserve the application's restricted database role and keep owner credentials out of Render.

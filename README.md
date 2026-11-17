# Shared Nyeri–Kisii land-administration research portal

This is one private, parcel-search-first application over two independently verified PostGIS datasets. It is not an iframe wrapper and is not an authoritative registry. The original Nyeri and Kisii applications, source snapshots and review ledgers remain separate.

The existing `researcher` account is explicitly granted both studies. Study-restricted accounts keep their restricted access. Passwords and database URLs are provisioned privately and are not included in the source repository or release archive. There is no public registration or password shown in this document.

Every search result carries study, dataset identity, source registration context, source sheet and representation UID, so repeated parcel numbers are not silently merged. The map uses a self-hosted OpenLayers bundle. Nyeri analysis retains EPSG:32737 and Kisii retains EPSG:32736; the browser's geographic display is not a survey measurement. Compact map/search responses omit bulky source attributes only in those summaries; parcel detail retains the original attributes and provenance.

Startup verifies both imported snapshot identities, source hashes, the exact analytical artifact inventory, database counts, web-role permissions, original audit chains and portal schema guards. Large lineage and EO JSON are read from the private packaged copies only after their hashes match the immutable database snapshot. Parcel geometry, spatial/search queries, source events, authentication and review operations remain PostGIS-backed. Both independent pools are verified concurrently and an incomplete registry is never served.

The source gazetteer provides study, source registration context and source-unit linking for all 24 source units. It does not invent an official administrative hierarchy, legal dates or authoritative aliases. Temporal retrieval is recorded source-processing history, not legal parcel chronology. Reviews append to the original study ledgers; feedback is authenticated, append-only and author-visible. Neither can edit source geometry or grant land rights.

GeoServer, GeoNames, OGC WMS/WFS, eCitizen and payments are not connected. Their states remain explicit. No payment or government transaction action is simulated. Software readiness does not establish independent cadastral accuracy, a continuous parcel fabric, qualified height evidence or a validated legal 4D model.

Verification includes six checkpointed real-database API phases, eight no-network regression tests with 27 role-combination subtests, and desktop/mobile browser integration against immutable source fixtures. Hosted verification is recorded separately after actual deployment. Test review or feedback submissions were not persisted in the live databases.

Deployment uses a separate Free Render service and a dedicated source branch in the existing private repository, not the original applications' `main` branch. The Docker image contains no environment files or administrator credentials and runs as a non-root user. It requires `APP_PUBLIC_URL`, `DATABASE_URL`, `KISII_DATABASE_URL` and a trusted TLS CA selector. Both PostgreSQL URIs must use `sslmode=verify-full`; the application supplies an explicit trusted certificate bundle. Use `python -I scripts/serve_portal.py` behind the exact configured HTTPS origin.

Free service sleep, cold-start delays and shared workspace usage limits still apply. See the final deployment and hosted-verification reports for the actual URL and checked state rather than inferring live status from this source document.

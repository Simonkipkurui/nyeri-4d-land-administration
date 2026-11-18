# ArdhiLens website release

The public homepage takes inspiration from the user-provided Ardhisasa screenshots' landscape/navigation/service-shortcut pattern. ArdhiLens has its own name, parcel-eye mark, palette and original SVG highlands illustration. The artwork and folio diagram are conceptual illustrations, not imagery or parcel geometry from the private study datasets.

Public routes are `/` and `/home`. Account entry and private workspace routes are `/signin`, `/register` and `/workspace`. Service links select a supported workspace view after authentication. Homepage scripts request only the public authentication-options endpoint; they do not request parcel data, evidence or account profiles. Static assets are restricted by a fixed allowlist. Search indexing remains disabled for workspace, account and API routes.

Existing accounts and per-account appearance preferences remain in place. Registration remains awaiting Auth0 setup; that work was paused at the user's request. The new public design neither activates registration nor simulates government identity verification, company registration, official title orders, payments or land transfers.

Local verification includes routing/private-API tests, maintained authentication regressions, six WCAG-tagged automated browser audits across homepage themes/mobile/account views, a real PostGIS account/search/preference check with original preferences restored, and an independent read-only public-route/UI review. Automated audits are not full accessibility certification. Hosted deployment and checks are recorded separately in the live verification report.

Publish only the dedicated private repository branch and shared Render service. Preserve every source-study and original-app blob. Exact credential values and environment files must be excluded from publication and release archives. Free hosting remains a prototype capacity constraint.

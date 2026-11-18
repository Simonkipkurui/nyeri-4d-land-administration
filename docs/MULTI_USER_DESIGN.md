# Multi-user portal design and authentication direction

The primary audience is a wider group of cadastral-research users, not only the provisioned research account. The user chose verified open registration with Auth0, private portal data before authentication, and selectable page and map colours. New registrations receive viewer access only; review authority remains explicitly assigned.

The design keeps the survey-workspace identity rather than adding a marketing dashboard. The memorable feature is a calm account-access panel paired with a small shared-boundary symbol; no real parcel geometry, source counts or evidence is shown before sign-in. The authenticated desk remains search, map and source folio, with clearer progress and selection states.

The light palette uses Survey ink `#163040`, Paper `#F1F5F8`, Surface `#FFFFFF`, Selection blue `#135AA4`, Boundary green `#14634D` and Muted ink `#506575`. Supporting borders and warning/error states must meet measured contrast requirements. Dark and high-contrast variants use the same semantic roles, not a separate decorative brand. Status meaning also uses line patterns, labels and shape, never colour alone.

Bahnschrift remains the display family, with Segoe UI for controls and reading. Text is left aligned, ordinary body copy has comfortable line height, controls have at least 44px targets and focus uses a two-colour indicator. The appearance controls are available before sign-in but preferences are only persisted to the authenticated account; anonymous choices remain in memory.

```
[Shared land research                          Appearance | Account]
[Sign in | Sign up]
[Private-access explanation] [Managed sign-in / signup action]
                            [Existing account fallback]

[Search and study/source filters]
[Workspaces: Parcels | Gazetteer | History | EO | Reviews | Feedback]
[Results + progress] [Map + patterned legend] [Selected source folio]
```

Review against the brief removed decorative KPI cards, gradient fills and a map preview from the signed-out page. The privacy requirement rules out showing actual source geometry there. Theme choice belongs in a compact accessible settings disclosure, not a row of colourful promotional cards. Map palettes include standard, colour-vision-aware and monochrome modes, and selected parcels receive an outline distinct from QA status.

Auth0 Universal Login will own new-account passwords, verified email, password recovery and configurable attack protection. It must not be described as active before a tenant, Regular Web Application and live callback are configured. Existing local research accounts remain usable during migration. External identities must be keyed by verified issuer and subject, not automatically linked to existing privileged accounts by email.

The Auth0 activation needs private tenant domain, application client ID and client secret. The callback and logout URLs must exactly match the shared portal. New principal provisioning must be narrowly limited to viewer roles, preserve original audit/source records and fail closed for unverified email or missing configuration. A working Free research deployment does not by itself establish capacity for large production traffic; concurrency, quotas and operational monitoring need separate assessment.

Sources: [Auth0 FastAPI guidance](https://auth0.com/docs/quickstart/webapp/fastapi), [Universal Login themes](https://auth0.com/docs/customize/login-pages/universal-login/customize-themes), [verified email usage](https://auth0.com/docs/manage-users/user-accounts/user-profiles/verified-email-usage), [attack protection](https://auth0.com/docs/secure/attack-protection), [WCAG contrast](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html), and [accessible OpenLayers map](https://openlayers.org/en/latest/examples/accessible.html).

# Frontend implementation

## Design plan (before implementation)

A local cadastral evidence desk: the actual parcel fabric is the focal element, with source-search at its left and an evidence folio at its right. The interface must make research uncertainty as legible as geometry.

- Palette: paper `#F6F9FC`, survey ink `#102E42`, selection blue `#1765AC`, review ochre `#B07D1C`, prepared green `#16705B`, caution rose `#A94E5B`. White controls sit against a pale-blue coordinate canvas.
- Typography: Bahnschrift for case title and workspace headings; Segoe UI and system sans-serif for controls and evidence. Tabular numerals, sentence-case labels, left-aligned reading columns.
- Layout: one persistent map, not duplicate maps per workspace; compact source list and a scrollable evidence panel. Review is an append-only ledger; methodology is a readiness register rather than scorecards.

```
[case from manifest                         connection / sign in]
[Map | Earth observation | Gazetteer | Review | Methodology     ]
[manifest counts / explicit research limitation                 ]
[source filters] [real parcel canvas + survey controls] [evidence]
[bounded list  ] [scale / coordinates / layer legend   ] [lineage ]
```

On narrow screens the controls, map and evidence become a vertical reading sequence. Map interaction also has keyboard controls and a paginated selectable list. No internet basemap, invented timeline, default credentials, or browser storage.

Review against brief: a generic dashboard would lead with KPI cards and imagery. This design instead spends visual emphasis on the source-sheet fabric and persistent uncertainty strip. Counts are contextual metadata, not performance claims. Grid/scale markings communicate geographic position and approximate display scale; they are not measurement tools. The separate review ledger makes it clear that recording a research decision does not edit or legally approve a parcel.

## Implemented

- `web/index.html` is a single inline CSS/JS page with no library, font, tile or network dependency outside the same-origin local API. Case title, declared counts, extent, CRS, validation limitations and provenance come from the manifest; no Nyeri/Kisii name or fixed record count is embedded in the page.
- One persistent Canvas renders the actual Polygon/MultiPolygon fabric (including holes) and RTK points. Drag, wheel, pinch, keyboard pan/zoom, case/result/selection fit, point selection and repeated-click overlap cycling are implemented. Display projection is local equirectangular, north-up; the scale is explicitly approximate, never a survey measurement.
- Search uses the already-loaded map properties, avoiding a duplicate collection from `/api/parcels`. UID, parcel ID, registration area, source sheet, source path and status can be searched; status, sheet and unresolved-ID filters are provided. RTK mode searches UID, point ID, code and source file. Filtered layer scope is stated above the map. Lists contain at most 35 feature buttons per page.
- The evidence folio shows original source attributes, sheet/inset/version context, unresolved IDs with stable UID, source QC versus null legal dates, flags, associated observations, EO signal and per-feature processing lineage. RTK meanings, matches and quality remain unconfirmed. No mutation changes geometry or classifies an observation.
- EO reads `/api/eo`, renders its real state/epochs/metrics/notes, and offers real listed PNG overlays with geographic bounds, opacity and legends. Assets and downloads use safe same-origin filenames only. Missing or blocked imagery has an explicit pending/failure state. Model-score caveats distinguish WorldCover proxy agreement from independent accuracy and temporal validation.
- Gazetteer API search returns source-derived entities. Locating an entity fits its supplied bounds, filters its linked representations, and shows name/status/source/legal-time caveats.
- Review supports local cookie login, `/api/me`, logout, authenticated request lists/details, request creation and append-only events. Writes send `X-CSRF-Token`; reviewer/admin UI controls are enforced in addition to the backend. Credentials are cleared before login fetch and after dialog dismissal; no credential or token is saved to browser storage. Known runtime statuses disable invalid action choices; the backend remains the transition authority. Closure requires reason and evidence and is explicitly non-legal.
- Methodology reads source stages and actual integration status, alongside separate observed local runtime state, proximity-screening limitations and source integrity hashes.

## Critique and refinements

The geometry, not summary cards, remains the page's visual anchor. Search, source folio and ledger serve distinct jobs. The design was reviewed against the contract and refined to clarify independent parcel/RTK filtering, increase coordinate-label contrast, avoid duplicate EO metric rendering, qualify RF scores immediately beside the metric view, disable known invalid review transitions, and cap recursively rendered metadata with a shared 240-entry budget. The active map holds only one GeoJSON collection per layer, UID references and bounding boxes; no thousands-of-paths SVG tree is generated.

Accessibility includes visible focus, a skip link, labelled inputs, keyboard-operable workspace tabs, a complete selectable-list alternative to map picking, keyboard map controls, responsive stacked layouts, status messages, and reduced-motion handling. Status is communicated in text as well as color; unresolved map boundaries also use dashes.

No browser screenshot or live API test was performed in this frontend subtask. The isolated DOM harness cannot validate actual pixel layout, native focus/dialog behavior, touch gestures, font rendering or canvas raster output. Final browser/live-API checks remain with the parent integration task.

## Tests actually run

- Node 22 inline-JavaScript syntax check: passed.
- `node tests/frontend_smoke.js`: **84 assertions passed**, using the actual supplied manifest, 3,088 parcel representations, 598 observations, source gazetteer and lineage. The harness runs the production inline script in a minimal fake DOM/Canvas and **mocked in-memory API endpoints**; it does not contact a server or create runtime users/requests.
- Smoke checks cover real collection loading, bounded DOM, geometry drawing calls, coordinate round trips, anchored zoom, hole/MultiPolygon hit-testing, UID/source/sheet/unresolved filters, source/RTK caveats, gazetteer-linked filtering, actual EO status/pending behavior, safe asset names, literal untrusted text, metadata limits, dynamic case title, methodology, viewer-disabled controls, login clearing, mutation CSRF headers, request/event/closure flow, logout and explicit map-API failure/retry.
- Harness JavaScript syntax check: passed.
- Static HTML parser checks for unique IDs and resolved explicit form labels: passed.

Synthetic geometry, credentials and review events exist only inside the clearly labelled isolated test harness; production has no fallback/mock data. Test counts above describe the Nyeri fixture at execution time, not constants used by the UI. Browser cookie policy, backend authorization and CSRF enforcement are not proven by these frontend mock tests.

## API assumptions and intentional limits

The implementation consumes the contract's `/api/health`, `/api/manifest`, `/api/map`, parcel detail, gazetteer, EO/assets, methodology, integrations, login/me/logout and review request/event endpoints. It does not need a new endpoint. EO `layers` accepts the contracted `{layers, notes}` object (also tolerates an array); metrics are rendered without assuming invented names or scores. Detailed record/event fields not specified by the contract show “Not recorded” rather than fabricated values.

No archived-reference geometry endpoint exists in the contract, so reference counts/provenance are visible but archived geometries are not appended to the active map. This interface does not display the undated local TIFF, perform geometry editing, measure survey distances, certify accuracy, upload arbitrary files, train a model, call external gazetteer/registry services, or infer legal validity. PNG overlay pixels still require final live-asset/browser verification. All state is in memory except the backend-managed HttpOnly session cookie.

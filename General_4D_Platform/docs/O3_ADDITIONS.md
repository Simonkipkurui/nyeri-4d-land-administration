# Objective 3 additions drawn from comparable platforms (December 2026)

Thirteen additions taken from projects and standards that the Objective 3 report had not yet used. Each one is placed on the approved methodology flowchart and has an acceptance test fixed before testing (`tests/test_intl.py`, `tests/reconcile_eval.py`).

| # | Addition | Flowchart box it serves | Learned from | Acceptance result (local run, 4 Dec 2026) |
|---|---|---|---|---|
| 1 | EO discrepancy flags from Objective 2, routed for review | Objective 2 → *Change/discrepancy flag* → *Registrar review* (general) / *Professional survey verification* (fixed); diamond *Boundary type/change assessment*; Objective 3 *Feedback and updates* | its4land (automated delineation reviewed by people) | 398 of 400 Objective 2 change candidates matched to a parcel (368 overlap > 50 % both ways). Reviews change no legal version; every decision is in the audit chain |
| 2 | RIM sheet scans: IIIF Image API 3.0, manifest, Georeference Annotation, warped overlay | Objective 3 *Data sources: historical records*; Objective 2 *Data preprocessing: georeferencing* | IIIF Georeference Extension, Allmaps | Real scan (Block 12 Sheet 1, 9,933 × 14,043 px, EPSG:21037 world file) covers 100 % of its gazetteer sheet; synthetic marker placed within 0.04 m (pixel 0.38 m); reprojection fit 0.001–0.009 m |
| 3 | STAC catalogue of the dated Sentinel-2 products | Objective 2 *Earth observation / Satellite imagery*; *Validation data* | STAC (OGC Community Standard 1.1), Copernicus Data Space | 12 items (Nyeri and Kisii; RGB, NDVI, land cover; 2020 and 2025), each linked to its 3 source scenes on Planetary Computer. The undated Kitale orthophoto is left out because a STAC item needs an acquisition time |
| 4 | OGC API – Processes, Features Part 3 (CQL2) and Records | Objective 3 *WMS, WFS, WCS, WPS*; *GeoServer REST API* | OGC API family | 5 WPS processes offered through OGC API – Processes with the same results (149 = 149); CQL2 filter counts equal plain queries (1,323 = 1,323); filters cannot reach anything outside the queryables |
| 5 | Reconciliation Service API (W3C CG v0.2) | Objective 3 *Data processing: name disambiguation; geocoding and linking* | OpenRefine / W3C Entity Reconciliation | All 630 RQ 3.3 parcel queries: identical rankings to the platform search (top-1 0.935, MRR 0.966 both); 492 automatic matches, 2 false |
| 6 | Verifiable research extracts (W3C VC 2.0, eddsa-jcs-2022) checked by web, USSD option 6 and SMS | Objective 3 *Tracking and validation*; *Tracking model (request reporting)* | Rwanda e-Title and *651# | Signature, audit-chain anchor and "unchanged since issue" checked; a tampered or revoked extract fails |
| 7 | LandVoc / AGROVOC mapping of the interface land terms | Objective 1 *Interoperability framework*; national-readiness requirement 3 (Kiswahili) | LandVoc (Land Portal, in AGROVOC) | 32 of 37 terms (86.5 %) have a LandVoc concept; 5 Kenyan registry terms have none; Kiswahili labels listed for translator review |
| 8 | Spatial plan information (ISO 19152-5:2025) and dated parcel restrictions | Objective 1 *Policy gaps, overlaps, inconsistencies*; Objective 3 *Gazetteer integration (temporal and spatial attributes)* | ISO 19152-5, Swiss PLR-cadastre | Plans, plan blocks and plan units recorded; restrictions shown for the date asked; no real plan has been loaded, and the parcel says so |
| 9 | Social tenure relationships for non-formal claims (STDM) | Objective 1 *LAS challenges*; Objective 3 *Feedback and updates* | STDM (UN-Habitat/GLTN), continuum of land rights | Pseudonymous parties only; evidence levels claimed → witnessed → documented → verified; registered parcels never changed |
| 10 | Sketch maps fitted to the map | Objective 3 *Feedback and updates*; *Applications: GIS and mapping* | its4land SmartSkeMa | A distorted 4-corner sketch matched at 3 corners finds the right parcel (overlap 0.74; next 0.03), residual 2.4 m |
| 11 | National addresses (National Addressing System) | Objective 3 *Gazetteer integration* | National Addressing System Bill, 2025 | Schema, import and search ready; none loaded because the Bill is still before Parliament |
| 12 | Survey plan lodgement with automatic checks (GeoJSON or LandXML 1.2) | Objective 2 *Professional survey verification*; Objective 3 *Tracking and validation*, *Feedback and updates* | Victoria ePlan / SPEAR (LandXML lodgement), Singapore SG LandXML pre-validation | A real Nyeri parcel (P-NY-II-183, 1,298.8 m²) split in two passes the coverage check exactly; a plan shrunk by 20 % fails coverage; a new grant over it fails the overlap check; a LandXML resurvey with a 0.4 m misclosure fails closure; failed plans cannot be lodged; approval re-runs the checks on the current cadastre. 34 API checks (`tests/test_lodgement_value.py`) and 10 browser checks pass (local, 6 Dec 2026) |
| 13 | Land value records (ISO 19152-4:2025): values, transaction prices, sales statistics | Objective 1 *LAS challenges* (valuation, rating); Objective 3 *Gazetteer integration (temporal attributes)* | ISO 19152-4 (LADM Part 4), Kenya National Land Value Index, National Rating Act 2024 | Values are bitemporal: the value in force on a date and the values known on a recording date are both returned; withdrawn values keep their history; prices are shown only to registrars; the platform never estimates a value, and none has been entered from a real valuation roll |

Full results: `tests/results_intl.json` (90 checks) and `tests/results_reconcile.json`. The earlier hosted suite (`tests/test_hosted.py`, 64 checks) still passes.

## What is not claimed

- A flag is an exploratory image screen (10 m pixels), not a legal boundary change, a measure of cadastral accuracy or independent validation.
- A research extract is not an official search, a title or evidence of ownership; its design says so, and it never uses Ardhisasa or Ministry branding.
- The LandVoc mapping is a machine lookup (AGROVOC REST service, 4 December 2026), not a professional translation.
- Conformance classes are listed only for what is implemented: CQL2 basic, advanced comparison, basic spatial functions (plus); temporal functions are supported for `T_INTERSECTS`, `T_DURING`, `T_BEFORE` and `T_AFTER` only, so the temporal-functions class is not claimed. No OGC certification test has been run on the hosted service.
- Tenure claims record what people say about land with the evidence they give. They are not rights, and parties are pseudonymous.

## FELA self-assessment (UN-GGIM Framework for Effective Land Administration, 2020)

| Pathway | What the platform contributes | What stays with government |
|---|---|---|
| Governance, institutions and accountability | Every decision (flags, claims, plans, extracts) has a named role, a reason and a tamper-evident audit entry | Who is mandated to decide; Ministry, NLC and county roles |
| Legal and policy | Separates research evidence from legal effect throughout | Electronic registration regulations; addressing law |
| Finance | Fees and payments only in a sandbox | Fee policy, eCitizen merchant account |
| Data | Bitemporal parcels, gazetteer, flags, STAC, RIM scans, plans | Authoritative register data and plans |
| Innovation | EO screening routed to people; sketch maps; verifiable extracts | Adoption in Ardhisasa |
| Standards | LADM (incl. Part 5), INSPIRE, OGC APIs, STAC, IIIF, W3C VC and Reconciliation, SKOS/LandVoc | The Kenyan LADM profile; national data standards |
| Partnerships | Links out to Copernicus/Planetary Computer, GeoNames, Wikidata, World Historical Gazetteer | Agreements with Survey of Kenya, counties, communities |
| Capacity and education | Review queues that show the evidence and the rule | Training registrars, surveyors and community mappers |
| Communication and engagement | Web, light pages, USSD and SMS in English and Kiswahili; claims and sketches from citizens | Public awareness and complaint handling |

## Operating notes

- **RIM scans.** Review → *Upload a RIM sheet scan*: the scan, its world file (`.jgw`, `.jgwx`, `.tfw`; pixel-centre convention) and the EPSG code (21037 for Arc 1960 / UTM 37S). Or control points `[[col, row, x, y], ...]`, which report residuals and an RMS. Images are stored at most 6,000 px on the long side. The IIIF manifest and Georeference Annotation open in IIIF viewers and in Allmaps when the service is reachable without sign-in.
- **OpenRefine.** My account → *Create a key*, then add the service URL `https://<host>/reconcile?key=...` in OpenRefine (Reconcile → Add standard service).
- **Extracts.** Parcel → *Issue a research extract*. Anyone can check the code at `/verify/<code>`, by USSD (main menu option 6) or by SMS `VERIFY <code>` / `THIBITISHA <code>`.
- **Plans.** Review → *Load a spatial plan* (JSON with plan details and a GeoJSON FeatureCollection of plan units). Approved plans are superseded, never deleted.
- **Addresses.** `POST /api/addresses/import` (administrator) with a GeoJSON FeatureCollection of points, once the National Addressing System releases data.
- **Web client.** The Docker build now compiles `web/src` into `web/dist`, so the image always serves the client that matches the source.
- **Survey plans.** Review → *Check or lodge a survey plan* (surveyors), or Parcel → *Check or lodge a plan for this parcel*. Upload GeoJSON (any EPSG named in `crs`, otherwise WGS 84 or the EPSG code given) or LandXML 1.2 (`CgPoints` and `Parcel/CoordGeom` lines and curves; `CoordinateSystem@epsgCode`, otherwise the EPSG code given; Arc 1960 / UTM is 21037 for Nyeri, 21036 for Kisii and 21096 for Kitale). *Check only* runs the checks without storing anything; *Lodge* stores the plan only if no check fails. Registrars examine, approve or return plans in the Review tab; approval re-runs the spatial checks on the cadastre of the day. The tolerances (`api/lodgement.py`, `TOL`) are screening defaults, not the Survey Regulations, and no decision changes a registered parcel.
- **Land values.** Registrars record values (market, rating, compensation, land value index) and transaction prices on the parcel panel, each with its date, method and source document. Citizens see the values and the value in force on the map date; transaction prices only as a count. `GET /api/values/statistics?town=` gives recorded sales per registration block with the median price per m².
- **Migration.** `db/migrations/004_lodgement_and_value.sql` is applied by `deploy/bootstrap.py` at start-up like the earlier migrations; it is idempotent.

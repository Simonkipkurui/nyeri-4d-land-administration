# Kisii 4D land-administration research application

This is the second independent study-area implementation. It uses the tested private PostGIS application core, with Kisii's own dataset, analysis CRS, EO outputs, source gazetteer and review evidence. It is not a static HTML substitute or an authoritative land registry.

## Sources and preparation

Eight original Arc1960/UTM36S (EPSG:21036) sheets contain 1,460 individually valid PolygonZ source representations. The original geometries, attributes and sidecars are preserved byte-for-byte in `gis/source_copies`. Every source Z value is zero and is not a qualified parcel elevation. The consolidated analysis shapefile and `gis/Kisii_Research.gpkg` retain source/row provenance and the union of source attributes. Stored analysis geometry uses WGS84/UTM36S (EPSG:32736), with the selected EPSG:1284 datum operation recorded separately; its 6 m catalogue accuracy is not a measured survey error or discrepancy tolerance.

The raw 333-row RTK copy is preserved. Northing, easting, original height and `cn` code values are unchanged. WGS84/UTM36S, field roles, observation dates, survey quality, vertical datum and independent correspondences remain unconfirmed. Candidate Parcel_ID values are retained, but authoritative legal IDs remain unresolved. All-general boundary classification comes from explicit user confirmation, not independent registry determination. No cadastral discrepancy tolerance was supplied or invented.

The native-CRS topology audit finds 158 overlap pairs, 80 across sheets, 29 enclosed-void candidates and no exact cross-sheet shared-boundary contacts. Void candidates can represent legitimate roads/open areas. The source fabric is therefore not certified continuous or gap-free. No arbitrary snapping, clipping, filling or parcel merger was performed. The 622 prepared/838 review statuses describe processing QA, not legal validation.

## Objective 2 execution

Six genuine Sentinel-2 L2A acquisitions support 2020 and 2025 composites on a common 10 m grid. Product metadata verifies processing baselines and additive offsets; cloud masks and minimum clear-observation counts are retained. Joint usable coverage is 98.9087%. Screening yields 80 exploratory NDVI candidates, 267 representations without threshold exceedance and 1,113 with insufficient parcel-scale support. Insufficiency is largely the small-pixel-support problem, not simply cloud cover, and must not be called no change. EO parameters are exploratory algorithm settings, not cadastral tolerances.

The Random Forest was fitted with 9,000 training samples and 3,000 spatial holdout samples against WorldCover 2020 proxy labels. Overall agreement is 91.03%, kappa 0.690 and macro-F1 0.390. Tree cover dominates holdout labels; cropland and bare-class recall are zero. There is no independent cadastral ground truth or validated 2025 temporal generalisation. NDVI exceedances and probability-screened RF class differences use different pixel populations and are not verified land-use conversions or boundary changes. WorldView/high-resolution boundary evidence is not supplied.

The reference-review template remains evidence-gated: all 333 current observations are ineligible for positional residuals/RMSE. Legal validity dates and qualified vertical evidence are absent, so a working spatiotemporal application is not a validated 4D legal cadastral model.

## Objective 3 platform and hosting

The private interface provides the map, parcel/RTK search, eleven EO overlays, source-derived gazetteer, temporal/reference-evidence workspace and authenticated research review ledger. Source geometry cannot be edited through the API. Registrar/survey referral statuses are internal research events, not actual authority contacts or legal decisions. No eCitizen, GeoNames, GeoServer or payment connection is claimed.

Hosting is prepared separately from Nyeri, using a dedicated Kisii database and restricted login in the existing Neon project and a separate Render Free service. Project/workspace compute, storage and free-hour quotas still apply. Current deployment state must be read from the verification report rather than inferred from this preparation document. Original sources and the live Nyeri dataset/application are not overwritten.

## Reproduction and verification

`pipeline/prepare_kisii.py` reproduces source preparation into a new application workspace. `pipeline/eo_pipeline.py` performs checkpointed acquisition/composites/signals/overlays/model execution. `pipeline/record_provenance.py` records actual saved outputs and hashes. `pipeline/validate_references.py` handles only independently evidenced EPSG:32736 correspondences. Run all input-reading scripts with `python -I` and use a separate new output directory.

Eleven Kisii source/data/EO/API tests and thirteen secret-safe configuration regressions passed. GDAL independently opened every produced GeoPackage layer. An independent scientific review identified area-CRS labelling and topology-CRS provenance ambiguities; both were corrected. Hosted PostGIS/browser verification is recorded separately when actually performed. All `.env*` files are private, ignored by Git and excluded from deliverable archives.

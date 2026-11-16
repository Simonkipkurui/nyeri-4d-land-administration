# Earth observation and proxy RF — executed methods

## Scope and status

This module was implemented and **actually run for the parent-selected Nyeri inputs on 15 November 2026**. Microsoft Planetary Computer supplied all dated EO imagery and proxy labels. It did not read RTK observations, infer survey-code roles, use the undated local RGB raster as truth, change parcel geometries, or assign legal validity dates. No Kisii data were processed.

The case name, AOI and projected CRS are read from `data/manifest.json` and `data/analysis_aoi.geojson`; `data/parcels.geojson` is read only for per-representation screening. Input SHA-256 hashes are recorded in `data/eo/grid.json`. The code is case-agnostic. Changing those inputs deliberately invalidates existing checkpoints rather than silently reusing a different case.

**Completed:** six bounded Sentinel scenes, metadata-verified radiometric harmonization, two clear-observation composites, coverage and NDVI rasters, geographic PNG overlays, all 3,088 parcel-representation signals, WorldCover proxy acquisition, a genuinely fitted Random Forest, spatial-holdout evaluation and two-epoch candidate class differences. This is a research demonstration, not a validated cadastral boundary system.

## Fixed AOI and grid

- Exact supplied WGS84 AOI, not an independently chosen boundary or administrative extent.
- Manifest analysis CRS: **EPSG:32737**, 10 m pixels.
- Outward-snapped raster envelope: **[269390, 9951810, 278260, 9956210]** metres.
- Shape: **887 columns × 440 rows**; **388,068 pixel centres** fall in the AOI, representing 38.8068 km² on this grid.
- Pixel-centre AOI masking excludes the snapped margin. All analytical GeoTIFFs share the identical transform, dimensions and CRS.
- Each COG access reads only the transformed AOI window with three source-pixel padding; no full Sentinel or WorldCover tile is downloaded. Limits reject AOI grids above 2 million pixels and source windows above 3 million pixels; larger future cases must be explicitly tiled.
- All display PNGs are actually reprojected to an EPSG:4326 grid. `layers.json` bounds are geographic pixel-edge bounds matching those PNGs, not projected-image bounds simply relabelled as geographic. Invalid pixels have alpha zero. Nearest-neighbour RGBA reprojection avoids blending transparent borders into valid colour.

## Scene discovery, dates and coverage

Requested windows were **1 January–31 March 2020** and **1 January–31 March 2025**. These are exploratory matched seasonal windows, **not dates of legal change**. The catalogue returned 18 and 20 intersecting items respectively. The three lowest tile-cloud-cover unique acquisitions from a consistent radiometric encoding family were used per epoch. No expansion was needed because local two-observation coverage exceeded 99%.

| Epoch | Actual acquisition (UTC date) | Tile cloud % | Local accepted clear % | Processing baseline |
|---|---|---:|---:|---|
| 2020 | 2020-02-03 | 7.137826 | 98.5719 | 02.12 |
| 2020 | 2020-02-08 | 3.463711 | 99.4184 | 02.12 |
| 2020 | 2020-02-28 | 7.609395 | 99.3720 | 02.12 |
| 2025 | 2025-01-07 | 0.554836 | 99.7673 | 05.11 |
| 2025 | 2025-02-21 | 0.732848 | 99.8188 | 05.11 |
| 2025 | 2025-03-03 | 0.048444 | 99.8155 | 05.11 |

Exact timestamps, item IDs, product names, unsigned source URLs, source windows, original dimensions, CRS, resolution, nodata, baseline and product XML hashes are saved in `scene_*_item.json` and `scene_*_quality.json`. Full fetched SAFE product metadata XML is retained for each scene.

**Important seasonal limitation:** actual 2020 dates all fall in February; the 2025 median uses January, February and March. Matched requested windows are not matched phenology. The lower 2025 NDVI must not be interpreted automatically as enduring degradation, construction, land-use conversion or legal boundary movement.

## Radiometry, masking and composites

Only **B02, B03, B04, B08** (10 m spectral data) and **SCL** (20 m source classification) were read. Spectral warping uses bilinear interpolation; categorical SCL and WorldCover use nearest neighbour.

For **each item**, the STAC `s2:processing_baseline` was checked against `PROCESSING_BASELINE` in its SAFE product XML. `BOA_QUANTIFICATION_VALUE` and per-band `BOA_ADD_OFFSET` were obtained from the product, not guessed from acquisition dates. The actual products had quantification 10,000. Baseline 02.12 had no additive offsets; baseline 05.11 specified −1,000 DN for all four selected bands. DN nodata is masked before computing:

`reflectance = max(DN + product_offset, 0) / product_quantification`

Clipping negative physical reflectance to zero follows the legacy-compatible approach illustrated by Microsoft's official baseline notebook. Unlike that notebook's date-only example, this implementation requires matching item/product metadata, so reprocessed old acquisitions are not blindly treated as legacy. A modern baseline without per-band offsets or conflicting baseline metadata fails closed. Original and shifted encodings are not mixed without normalization. The programme selects one encoding family within each epoch.

SCL **4 vegetation, 5 non-vegetated, 6 water** are accepted. SCL 0, 1, 2, 3, 7, 8, 9, 10 and 11 are excluded, including unclassified/low-probability cloud. A two-iteration cross-connected dilation on the 10 m grid adds an approximately 20 m cardinal-direction exclusion buffer. This is conservative screening, not perfect cloud detection. All four spectral bands must have valid data together. No scene gets credit merely because its tile cloud percentage is low.

Composites are per-band medians over common valid observations, with **at least two clear dates required per pixel**. NDVI is calculated from the median red and NIR reflectance; zero/invalid denominators produce nodata. Therefore a median spectral vector may not correspond to one real acquisition. Clear-count rasters retain zero as a meaningful count; outside-AOI coverage nodata is 255. Other categorical nodata is documented in each raster; float nodata is −9999.

| Quantity | Actual result |
|---|---:|
| 2020 pixels with ≥2 clear observations | 385,956 / 388,068 (**99.4558%**) |
| 2025 pixels with ≥2 clear observations | 387,401 / 388,068 (**99.8281%**) |
| Joint usable NDVI pixels | 385,830 / 388,068 (**99.4233%**) |
| Mean NDVI(2025) − NDVI(2020), jointly valid AOI | **−0.1415155** |
| Joint pixels with absolute NDVI difference ≥0.20 | **31.3156%** |

RGB display stretch is fixed and comparable between epochs: reflectance 0–0.30, clipped, then gamma 2.2. NDVI display colours span 0–1; valid negative NDVI uses the low-end colour. The analytical rasters preserve the actual float values rather than display-stretched data.

## Parcel signals and safeguards

Each active representation is processed separately using its exact parent-selected geometry and stable UID. Overlap or alternative source representations are **not merged** and pixel counts across parcels must not be interpreted as disjoint land area. Invalid geometry is not silently repaired; it receives insufficient data.

Analytic screening defaults, **not legal standards or survey tolerances**:

1. A parcel needs at least **9 jointly valid 10 m pixel centres**, **900 m² projected geometry area** and **70% joint pixel-centre coverage**.
2. Other parcels receive `insufficient_data`, with **null** change fraction and mean NDVI change. Zero is not substituted for missing evidence.
3. A pixel is an NDVI candidate when `abs(NDVI2025 − NDVI2020) >= 0.20`.
4. A sufficiently covered parcel is `eo_change_candidate` if at least **25%** of its valid centres meet that pixel threshold; otherwise `no_threshold_exceedance`. The latter is not proof of no change.
5. Mixed pixels, spatial correlation and registration uncertainty remain even when the screening minimum is passed. These thresholds do not make Sentinel pixels suitable for legal boundary derivation.

Actual counts: **320 candidate representations; 841 without threshold exceedance; 1,927 insufficient-data representations**. These sum to the parent-selected **3,088**, not a certified unique-parcel total. `parcel_signals.json` contains exactly the contract's `by_uid` objects and notes.

## Real proxy-supervised Random Forest

**Label source:** ESA WorldCover **2020 v100 / product version 1.0.0**, Planetary Computer collection `esa-worldcover`, item `ESA_WorldCover_10m_2020_v100_S03E036`. Its temporal support is the full year 2020, not an exact Sentinel image date. The label raster was fetched through a bounded COG window and nearest-neighbour reprojected to the same 10 m grid. Product/year/class mapping, unsigned URL, window, licence and attribution are preserved in `worldcover_source.json` and the source item JSON.

WorldCover itself uses Sentinel-1 and Sentinel-2 and contains classification errors. **Every reported metric is agreement with WorldCover proxy labels, NOT independent GNSS/cadastral accuracy, an RMSE, or 2025 ground truth.** There were no authoritative field labels available in this task.

- Inputs: four reflectance bands, NDVI, GNDVI and mean visible reflectance; seven features total. No parcel IDs or RTK observations/codes are predictors or labels.
- **Spatial split established before label sampling or fitting:** 500 m blocks on the fixed grid; 25% of blocks assigned to holdout using seed 42; 50 m margins excluded inside each block edge. `rf_spatial_split.tif` and `rf_split.json` were saved before fitting. Training and holdout block ID sets do not intersect.
- Actual nearest distance between any selected training and holdout pixel centres: **110 m**. This reduces adjacent-pixel leakage but does not eliminate broader landscape autocorrelation.
- Proxy eligibility also requires a homogeneous 3×3 class neighbourhood, valid features and clear composite support. This intentionally avoids mixed class edges and makes evaluation different/easier than arbitrary full-scene ground validation.
- Uniform bounded random selection within eligible split interiors: **9,000 training**, **3,000 holdout**, 12,000 total; no holdout class balancing or tuning. Exact selected flat indices and proxy labels are retained in `rf_samples.npz` with a hash in metrics.
- RF: **100 trees, n_jobs=1, random_state=42, max_depth=18, min_samples_leaf=3, max_features=sqrt, class_weight=balanced_subsample**. No hyperparameter search or holdout-driven threshold selection.
- Saved local trusted model: `rf_worldcover_proxy.joblib`. It must not be replaced by or loaded from arbitrary uploaded pickle/joblib files. The API is not a model-upload service.

### Actual held-out agreement with WorldCover 2020 proxy

Overall agreement **0.721000**, Cohen's kappa **0.5321276**, macro F1 over supported classes **0.5228693**. The confusion matrix in `model_metrics.json` is computed from actual held-out predictions; rows are proxy labels and columns RF predictions.

| Proxy class | Holdout n | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| Tree cover (10) | 1,775 | 0.8424 | 0.8344 | 0.8384 |
| Shrubland (20) | 668 | 0.6330 | 0.5629 | 0.5959 |
| Grassland (30) | 214 | 0.5146 | 0.4953 | 0.5048 |
| Cropland (40) | 189 | 0.3086 | 0.4180 | 0.3551 |
| Built-up (50) | 137 | 0.7101 | 0.8759 | 0.7843 |
| Bare / sparse vegetation (60) | 17 | 0.0588 | 0.0588 | 0.0588 |

The tiny bare-class support and poor cropland/bare agreement are material limitations, not evidence of a robust six-class cadastral change detector. Other WorldCover classes had no sampled training evidence and cannot be predicted by this fitted local model. Source metadata still preserves all eleven official class definitions.

The same fitted model predicts both epochs in chunks of 20,000 valid pixels. **No claim of temporal generalization is made.** Candidate class-difference screening requires both maximum RF class probabilities ≥0.60 (uncalibrated scores, not confidence intervals). This retains **132,169 pixels, 34.0582% of the AOI**; **21.4453%** of those retained pixels have different predicted classes. Remaining pixels are insufficient confidence/data for this candidate layer. These are differences between proxy-model outputs, not verified real-world conversions.

## Files and interface

`data/eo/status.json` reports actual completion, epoch dates, metrics, limitations and an explicit asset whitelist. `layers.json` provides **11 real PNG layers**: RGB, NDVI and coverage for both epochs; NDVI-change candidates; WorldCover labels; RF classes for both epochs; RF class-difference candidates. `parcel_signals.json` follows the shared schema. GeoTIFFs, metrics, unsigned STAC items and product XML are listed for controlled downloads. Internal `.npz` checkpoints/samples are packaged as audit/restart data, not exposed as map images; do not discard them if resumable offline recomputation is required.

The original run used about **51.3 MB** of EO outputs before small methods/test/provenance additions. No full tiles or unnecessary spectral bands were downloaded. Inputs and original datasets remain unchanged.

## Reproduction and failure handling

Install the bounded versions in `requirements-eo.txt` into an isolated Python environment. A standard installation should resolve transitive dependencies. In the available execution environment, sequential `pip --break-system-packages --target <isolated-environment-site-packages>` batches installed rasterio/numpy, PC/STAC packages, then scipy/scikit-learn/joblib/threadpoolctl. An initial RF import failed because the deliberately `--no-deps` joblib batch lacked `cloudpickle`; installing it resolved the issue. The exact error is retained in status execution history; **the subsequent fitted model and metrics are genuine**.

Commands (from the application root; use absolute paths where your shell resets directories):

```text
python -I pipeline/eo_pipeline.py --data-dir /absolute/case/data --stage catalogue
python -I pipeline/eo_pipeline.py --data-dir /absolute/case/data --stage acquire --epoch 2020 --scene-index 0
# Repeat selected indices 1,2 and epoch 2025; or omit --scene-index for a whole epoch.
python -I pipeline/eo_pipeline.py --data-dir /absolute/case/data --stage composite
python -I pipeline/eo_pipeline.py --data-dir /absolute/case/data --stage signals
python -I pipeline/eo_pipeline.py --data-dir /absolute/case/data --stage overlays
python -I pipeline/eo_pipeline.py --data-dir /absolute/case/data --stage model
python -I -m pytest /absolute/app/tests/test_eo_pipeline.py -q
```

`--stage all` was also **executed successfully after the staged acquisition**, reusing all six scene checkpoints, recomputing both composites/signals/layers and refitting/evaluating the RF with identical reported metrics. Initial network acquisition ran in bounded stages to respect foreground shell timeout caps. Re-running acquisition reuses completed matching per-scene checkpoints; composite and model stages can run offline once required input windows exist. `--scenes` defaults to 3 and is capped at 6; selecting more than 3 requires `--expansion-reason` documenting actual coverage need. Do not expand merely to chase a better metric. Changing a catalogue selection requires reacquisition/recompositing, not reusing incompatible scene identities.

STAC requests have a 35 s timeout and one retry. Raster GDAL calls have a 15 s connect/35 s request timeout and one retry. SAFE metadata uses 15/35 s connect/read limits. The final signer uses the **official PC SAS endpoint and SDK SASToken**, with the same finite request limits and one retry: SDK 1.0's stock signer did not itself specify a request timeout. Tokens are held **only in memory**; signed asset URLs are never written to distributable metadata/logs, and exception URL queries are redacted. Final signing was live-smoke-tested separately. No web restriction was bypassed.

Errors produce `partial` or `blocked` status and exact sanitized messages, not invented observations. Unsuitable/unavailable legitimate proxy labels leave fitted-model metrics pending. Larger cases fail with an explicit tiling requirement rather than attempting global/full-scene arrays. Current limitations are scientific rather than an unresolved network/data blocker.

## Tests and inspection

The final EO test module contains **32 passing offline tests**, covering item/product radiometric consistency; modern/legacy harmonization equivalence; missing/mismatching offsets; nodata and clear-count handling; SCL exclusions/buffering; feature ratios; insufficient parcel safeguards; predetermined block separation and sample caps; real confusion/kappa arithmetic; chunked prediction equivalence; token redaction and finite signing timeouts; geographic RGBA bounds/alpha; actual output grid consistency, coverage numbers, UID coverage, whitelisted images and proxy-metric totals. Package deprecation warnings are recorded but do not fail tests.

Actual RGB-2020, RGB-2025 and NDVI-change PNGs were opened and inspected; geographic reprojection and alpha were also tested numerically. Final UI/API integration and cadastral overlay rendering are the parent's responsibility. This module did not claim a browser/UI test.

## Official sources consulted

- [Planetary Computer Sentinel-2 L2A collection](https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-2-l2a)
- [Microsoft Sentinel-2 baseline harmonization notebook](https://github.com/microsoft/PlanetaryComputerExamples/blob/main/datasets/sentinel-2-l2a/baseline-change.ipynb) — reviewed the notebook's **source cells** from its official raw representation; embedded output/image payloads were not reviewed. The method here improves on the notebook's acquisition-date-only example by checking per-product metadata.
- [Planetary Computer ESA WorldCover collection and classes](https://planetarycomputer.microsoft.com/api/stac/v1/collections/esa-worldcover)
- [ESA WorldCover](https://esa-worldcover.org/en) — producer attribution; the actual source/version/class evidence for this run is the fetched PC collection/item metadata.

No authoritative land registry, GNSS validation service, payment platform or legal approval integration was invoked.

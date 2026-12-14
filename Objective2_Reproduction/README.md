# Objective Two — reproduction notebooks

These five notebooks rebuild the results of the final Objective Two report (**O2v13**) from the project data, section by section. Every notebook prints its numbers next to the number in the report, with a check mark:

| Mark | Meaning |
|---|---|
| ✓ same | reproduces the report value (within rounding, ≤ 1.1 %) |
| ≈ close | within 10 % — a rounding, sampling or tie-breaking difference, explained in the notebook |
| ✗ differs | does not reproduce from the data in this package; the notebook says why |

## How to run

**Google Colab (recommended):** click a badge, then *Runtime → Run all*. The first cell installs what it needs and downloads `o2lib.py` and the data (about 16 MB) from this repository. Nothing has to be uploaded.

| Notebook | Report sections | Colab | Time |
|---|---|---|---|
| 01 Records and preprocessing | 4.2–4.3, Kitale fabric | [![Open](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Simonkipkurui/nyeri-4d-land-administration/blob/o2-workbench-20261207/Objective2_Reproduction/01_Records_and_Preprocessing.ipynb) | 1 min |
| 02 GNSS validation | 4.8, 4.9.2, GNSS parts of 4.14–4.15 | [![Open](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Simonkipkurui/nyeri-4d-land-administration/blob/o2-workbench-20261207/Objective2_Reproduction/02_GNSS_Validation.ipynb) | 3 min |
| 03 EO, machine learning and change | 4.4–4.7, 4.9a, RQ 2.3, EO parts of 4.14 | [![Open](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Simonkipkurui/nyeri-4d-land-administration/blob/o2-workbench-20261207/Objective2_Reproduction/03_EO_ML_Change.ipynb) | 15–25 min |
| 04 4D cadastral model | 4.10–4.12, 4D parts of 4.14–4.15 | [![Open](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Simonkipkurui/nyeri-4d-land-administration/blob/o2-workbench-20261207/Objective2_Reproduction/04_4D_Model.ipynb) | 3 min |
| 05 Kitale orthophoto, land cover, routes | 4.15 (rest), 4.15.1 | [![Open](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Simonkipkurui/nyeri-4d-land-administration/blob/o2-workbench-20261207/Objective2_Reproduction/05_Kitale.ipynb) | 1 min |

Notebook 03 downloads Sentinel-2 L2A scenes and ESA WorldCover from Microsoft Planetary Computer (free, no account). Notebook 04 installs PostgreSQL + PostGIS inside the Colab machine and builds the bitemporal database there.

**Locally:** Python 3.10+, `pip install geopandas rasterio scikit-learn scipy statsmodels pystac-client planetary-computer odc-stac psycopg2-binary matplotlib`, and for 04 a PostgreSQL 14+ server with PostGIS and btree_gist.

The `*_executed.ipynb` / `html/` copies show a complete run with all outputs, so the results can be read without running anything.

## What each notebook reproduces

**Live** = recomputed from the data in this package when you run it. **Stored** = read from a per-parcel attribute that was computed earlier from inputs too large or licensed to ship (the attribute is in the package and its derivation is described). **Not re-run** = needs inputs not in the package.

### 01 · Records and preprocessing
| Report item | Status |
|---|---|
| Table 4.1a record evidence by sheet group | Live ✓ |
| Table 4.2b sheet frames from the printed grid corners | Live: parcels inside frame ✓; protrusion and neatline offsets ≈ (0.1–0.6 m, frame drawn from the printed corner values, not the scan) |
| Table 4.1b parcel-number sources, blocks, duplicates; Figure 4.0b | Live ✓ |
| Table 4.1c registers linked to parcels | Live: Old Nyeri ≈; Kitale ≈; Kisii ✗ — the package holds the register pages read for Revision 9, not all pages counted in the report |
| Table 4.2a GCP RMS and leave-one-out error | Live ✓ (from the scan `.aux.xml` control points) |
| Kisii datum sensitivity (EPSG 1284 vs 1122) | Live ✓ |
| Topology audit | Live: Nyeri ✓; Kisii within-sheet ✓, across-sheet ✗ (tolerance applied to the reprojected sheets differs) |
| Kitale fabric statistics | Live ✓ |
| Figures 4.0, 4.15b–c, Table 4.14f (reading numbers from scans) | Not re-run — full-resolution scans (several GB); their readings are the attribute tables used |

### 02 · GNSS validation
| Report item | Status |
|---|---|
| Table 4.12 tiers B and C, Figure 4.8 | Live ✓ (Tier B line n differs by a few points) |
| Outlier screen, Table 4.13 search-radius sensitivity | Live ✓ |
| Figures 4.9–4.10 vectors | Live ✓ |
| Table 4.14 assumption checks and tests | Live ✓ (one Kisii axis selects Wilcoxon where the report used paired t; both are shown) |
| Table 4.15 agreement, Table 4.15a audit | Live ✓ |
| Tables 4.15b, 4.14a comparison domain | Live ✓ |
| Table 4.15c, Figure 4.11a boundary regimes | Live ✓ |
| Kisii sheet medians, RTK points inside parcels | Live ✓ |
| Kitale RTK (Table 4.15b) | Live from stored linework distances ✓ |
| Figure 4.15d and KML rows of Table 4.15b | Stored (`kml_face_iou`) — the delivered KML is not in the package |

### 03 · EO, machine learning and change
Last run: no errors, about 3 minutes on GitHub Actions. Random samples are re-drawn (the report's own draws are not recoverable), so most numbers are ≈ rather than ✓.

| Report item | Status |
|---|---|
| Table 4.2 Sentinel-2 composites | Live (Planetary Computer, exact scene dates) ≈ valid-cell counts within 1–2 % |
| Tables 4.3, 4.4, 4.3a accuracy, tuning | Live ≈ (OA and κ within 1–4 points; quantity disagreement ✗ 12.5 vs 9.7 Nyeri, 10.8 vs 6.3 Kisii) |
| Tables 4.6–4.8, Figures 4.2–4.4 archived change | Live ≈ (Nyeri changed 61.3 % vs 58.3 %; Kisii ✗ 44.0 % vs 38.3 %) |
| Figure 4.1a NDVI by class, IR-MAD | Live: same NDVI drop in every class 2020 → 2025; IR-MAD again fails to converge in 50 iterations with 0.23 % invariant pixels, so it is rejected as in the report (band gains differ) |
| Table 4.4a corrected classifiers | Live ≈ (filter + p ≥ 0.6 OA 76.7 % vs 79.1 %) |
| Tables 4.9a, 4.14b, Figures 4.6a–b corrected change | Live: levels are higher than the report (Nyeri label migration 51.6 % vs 45.5 %), but every corrected variant stays inside its error-only envelope in both towns — the RQ 2.2 conclusion reproduces |
| Table 4.9 corridor screen, Tables 4.11a, 4.14e threshold sensitivity | Live ✗ counts (depend on which cells pass p ≥ 0.6 in both epochs); the conclusion reproduces — candidates do not exceed the error-only expectation and none stays significant at FDR 10 % with autocorrelation |
| RQ 2.3, Figure 4.11 | Live: no significant association between EO change and GNSS discrepancy in any case (Spearman and Mann–Whitney p > 0.15) — same conclusion |
| Table 4.5 Sentinel-2 edge test | Live: Kisii mapped boundaries sit on more edges than all 48 shifted copies (+3.3 pp at 10 m vs report +4.5 pp; edge shares lower because of the Canny threshold); the Nyeri 1 m RGB row is not re-run |
| Tables 4.5a, 4.9b, 4.14c–d, Figures 4.1b, 4.6c | Not re-run — WorldView 2020 mosaics (licensed, several GB) and labels drawn on them |

### 04 · 4D cadastral model
| Report item | Status |
|---|---|
| Figure 4.12 schema (bitemporal, GiST exclusion, CHECK) | Live |
| Table 4.17 synthetic split–merge–transfer | Live ✓ all tests pass |
| Tables 4.17a–b ten real events | Live ✓ |
| Table 4.13a Old Nyeri load: 354 events, 2,221 versions, temporal rule 22 rejected, recorded-time 300/300 | Live ✓ |
| Reconstructed parents | Live ≈ (71 / 142 vs 70 / 139) |
| Valid-time test | Live ✓ — one event's reconstructed parent starts on the event date itself and is reported separately |
| Child overlap test | Live — 4 real digitising overlaps flagged (report: 2 on its 100-event subset) |
| Figure 4.13a timeline, lag median / P90, query timings | Live |
| Kisii and Kitale histories | Live (Kisii loads Revision 9: 153 events) |

### 05 · Kitale
| Report item | Status |
|---|---|
| Orthophoto edge-support test | Live ≈ (1.2 m working grid: 40.7 % vs 43.0 % on the 0.62 m tiles; excess +2.3 pp, z 4.1 vs +2.2 pp, z 3.7) |
| Table 4.15c, Figure 4.15f land-cover areas | Live ✓ |
| Per-parcel land cover and dominant class | Live ✓ |
| Section 4.15.1, Figure 4.15g verification routes A/B/C | Live ✓ (639 / 457 / 214 parcels, identical to the published route of every parcel) |
| Area-weighted accuracy of the land-cover map | Not re-run — 300 photo-interpreted reference points kept with the candidate's data |

## Files

```
o2lib.py                shared loader and statistics (block bootstrap, Moran's I, test loop, compare)
data/o2.gpkg            parcels (Nyeri, Kisii, Kitale) with Appendix A–C attributes; parcel versions; RTK points
data/*.csv, grids.json  lineage events, administrative sources, registers, EO grids and scene dates
data/gcp/               scan control points (.aux.xml, world files)
data/raster/            Kitale 1.2 m orthophoto and land-cover map; archived Nyeri 2020 composite and maps
src/*.py                notebook sources (percent format); tools/py2nb.py rebuilds the .ipynb files
```

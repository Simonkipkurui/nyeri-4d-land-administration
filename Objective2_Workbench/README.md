# Objective Two — live workbench

Re-runs the core Objective Two analyses live, from the research data, in Google Colab. No installation on your computer.

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Simonkipkurui/nyeri-4d-land-administration/blob/o2-workbench-20261207/Objective2_Workbench/Objective2_Live.ipynb)

## Run it (3 steps)

1. Click **Open in Colab** above (sign in with any Google account).
2. **Runtime → Run all.** If Colab warns that the notebook is not from Google, choose *Run anyway*.
3. Wait about 10–15 minutes. Results appear under each cell.

A copy that has already been run, with every table and chart, is `Objective2_Live_executed.ipynb` in this folder: open it on GitHub to show results instantly, without running anything.

## What runs

| Part | Research question | Live computation | Time |
|---|---|---|---|
| 1 | — | Load and count the parcels, versions, register events and RTK points (Table 3.1) | seconds |
| 2 | RQ 2.1 | Distance from 1,365 RTK points to the nearest RIM boundary; median, NMAD, 68.3 % and 95 % quantiles, RMSE; easting/northing bias tests; fixed vs general boundary sheets; distance curves and error-vector map | seconds |
| 3 | RQ 2.4 | Installs PostgreSQL + PostGIS in the session, builds the bitemporal model (5,428 versions, 636 events), and tests it: no overlapping versions, overlaps refused, date rule, traceability, as-of counts against an independent count, query speed; the Old Nyeri timeline in both times | ~2 min |
| 4 | RQ 2.2 | Downloads Sentinel-2 L2A for Jan–Mar 2020 and 2025 from Microsoft Planetary Computer, trains a Random Forest on ESA WorldCover with 5-fold spatial-block cross-validation, maps land cover, and compares observed change with the change classification error alone would produce | 3–6 min |
| 5 | RQ 2.3 | Changed share of each parcel's 10 m boundary corridor against its median RTK error (Spearman) | seconds |

Set `TOWN_EO = 'Kisii'` at the top of Part 4 to run the second town.

## What to expect

Parts 2 and 3 reproduce the report exactly (Nyeri median 3.42 m, RMSE 5.51 m; Kisii 2.39 m, 4.30 m; fixed sheets 2.31 m against general 3.67 m, p = 4.5 × 10⁻⁵; all 4D tests pass). In Kitale the report measured to the original CAD linework while the database keeps closed parcels only, so the notebook shows both. Parts 4 and 5 download imagery afresh, so their numbers vary slightly with the scenes available and random sampling; the conclusions (change not distinguishable from error; no link between EO change and map error) are what to look at.

## Files

- `Objective2_Live.ipynb` — the notebook
- `data/objective2_data.gpkg` — parcels (5,858), parcel versions in valid and recorded time (5,428), RTK GNSS observations (1,365); WGS 84
- `data/lineage_events.csv`, `data/admin_sources.csv` — the 636 dated register events and their sources (sheet, entry, file reference, dates)
- `data/*_lulc_*.tif` — the land-cover maps from the report (Nyeri, Kisii; 2020, 2025), for reference

No personal data are included. Parcel numbers, register transcriptions and reference labels were partly machine-read and are to be verified against the scans and the registry before they are cited as records (O2v13, Part D, Limitations).

## Other places it runs

- **Kaggle Notebooks** (free, also a browser): *New Notebook → File → Import notebook*, paste the GitHub link of `Objective2_Live.ipynb`, switch *Internet* on, then *Run all*.
- **Your own computer**: Python 3.11+, `pip install jupyter`, then `jupyter lab Objective2_Live.ipynb`. Part 3 needs PostgreSQL with PostGIS installed (on Windows use the EnterpriseDB installer with the PostGIS add-on, or run Parts 1, 2, 4 and 5 only).

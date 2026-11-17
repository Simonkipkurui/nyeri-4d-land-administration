# Unified portal design and Objective 3 alignment

The portal's primary job is locating a parcel representation across Nyeri and Kisii without confusing repeated parcel numbers. It opens with one search field and an authorised-study selector, not a list of separate websites. Results always carry study, registration context, sheet and UID. Map selection stays within the selected study; measurement metadata keeps its original analysis CRS.

The visual identity retains survey ink `#102E42`, paper `#F6F9FC`, selection blue `#1765AC`, prepared green `#16705B`, review rose `#A94E5B` and muted blue-grey `#526C7D`. Bahnschrift headings and Segoe UI controls follow the existing cadastral desk. The memorable element is the search-to-map interaction; no decorative KPI cards or invented imagery are used.

```
[4D Land Administration                         signed-in identity]
[Search parcel number / UID] [All authorised studies] [Search]
[Search | Gazetteer | Source history | EO | Reviews | Feedback | Methodology]
[bounded results / hierarchy] [OpenLayers map / selected study] [source folio]
```

The layout is left-aligned, with a persistent map and explicit source/evidence panel. On mobile the search results, map and folio form a vertical sequence. This is a study-aware cadastral search desk, not a generic dashboard or iframe wrapper around the two apps. Review against the brief favours parcel retrieval over a marketing hero and retains the supplied flowchart's supporting modules.

The PowerPoint's Objective3 statement (slides7/15) specifies a web-based cadastral platform with geographic land gazetteer integration for spatial referencing, visualisation and stakeholder accessibility. Its flowchart (slide13 and supplied image) additionally maps source/entity/name processing, hierarchical spatial/temporal linking, access control, tracking and feedback. The application implements those functions against actual source data, with historical/legal dates, official aliases and external providers explicitly unavailable where evidence/access is absent.

OpenLayers is the actual mapping client. PostGIS is the actual spatial store. GeoServer REST and OGC capabilities, GeoNames, eCitizen and payments are not silently substituted with look-alike interfaces or marked connected. Source processing history, EO observation epochs and legal validity remain distinct. Review closure or feedback does not alter titles or source geometry.

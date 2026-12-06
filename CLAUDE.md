# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

geoextent is a Python library for extracting geospatial extent (bounding boxes and temporal extents) from files and directories containing geospatial data. It supports multiple formats including GeoJSON, CSV, Shapefile, and GeoTIFF files.

**Repository:** The main development repository is [nuest/geoextent](https://github.com/nuest/geoextent) (`origin` remote). The [o2r-project/geoextent](https://github.com/o2r-project/geoextent) fork is the deprecated project repository. Current issues are tracked at `nuest/geoextent`, undless specific issued are referenced from the earlier version.

## API Stability

This project is currently in version 0.x, which means:

- **Breaking changes are allowed** between minor versions
- **API is under active development** and improvement
- **Semantic versioning** will be followed starting from version 1.0

### Current API Functions

1. **from_file()** - Extract extent from individual files
2. **from_directory()** - Extract extent from directories (supports `workers` parameter for parallel extraction)
3. **from_remote()** - Extract extent from remote sources (repositories, journals, preprint servers; supports `workers` parameter)
4. **from_text()** - Extract extent from a free-text string via NER + a gazetteer (issue #112; requires `[nlp]` extra)

### Function Naming Convention

All functions use **snake_case** per PEP 8:
- `from_file`, `from_directory`, `from_remote`, `from_text` (public API)
- `handle_csv`, `handle_raster`, `handle_vector`, `handle_pointcloud`, `handle_text` (handler modules)
- `check_file_supported`, `get_bounding_box`, `get_temporal_extent`, `get_convex_hull` (handler functions; all accept `**kwargs` so handler-specific config like `text_method`/NER kwargs can flow through dispatch without each handler having to declare them)

### Recent Breaking Changes

- **v0.8.0**: Removed deprecated `from_repository()` function
- **v0.8.0**: Renamed parameter `repository_identifier` to `remote_identifier`
- **v0.8.0**: Changed format metadata from `"repository"` to `"remote"`
- **v0.8.0**: Standardized internal data structures to use GeoJSON format

### Standoff Annotation Contract (text/NER)

Every place / date / period mention emitted by ``handle_text`` carries
``char_start`` and ``char_end`` indices into the NFC-normalised source
string. The pipeline echoes that source back as ``source_text`` (suppress
with ``--no-source-text`` / ``include_source_text=False``) plus two
contract fields:

- ``source_offset_unit`` — always ``"python_codepoint"``. Indices count
  Unicode code points (Python ``len(str)`` semantics). UTF-16 (JS/Java)
  and byte-counting (Rust/Go) consumers must re-encode.
- ``source_normalisation`` — always ``"nfc"``. Inputs are NFC-normalised
  before tokenising; offsets index into the normalised form, not the
  caller's original. A leading BOM is stripped.

The renderer (``geoextent/lib/annotate.py``) reads these fields and
produces human-readable output via the ``--annotate {auto,ansi,brackets,off}``
CLI flag. Overlapping spans resolve greedy-longest-wins, matching the
rule already enforced by ``text_extraction.periods.extract_periods``.

When adding new mention kinds, populate ``char_start``/``char_end``
explicitly (do not let them default to ``None``); the annotator skips
records that lack offsets, and the offset round-trip test in
``tests/test_api_text_offsets.py`` will catch regressions.

### Temporal Output Format

Most temporal extents are emitted as ``%Y-%m-%d`` strings (or whatever the user
selected via ``--time-format`` / ``time_format=``). For inputs that contain
**pre-CE / deep-time** mentions — including geological periods resolved from
the text/NER source (issue #112) — geoextent uses **signed ISO 8601 extended
year** strings:

- Holocene: ``["-9750-01-01", "1950-01-01"]``
- Mesozoic Era: ``["-251900050-01-01", "-65998050-01-01"]``
- CE-only inputs (any other handler, or text without geological mentions):
  format unchanged.

Lexicographic compare is NOT correct on signed-year strings (because ``"-2"``
< ``"-9"`` lexicographically but -2 > -9 numerically); the helpers
``signed_iso_format``, ``parse_signed_iso``, ``signed_iso_min``,
``signed_iso_max`` in ``helpfunctions.py`` provide numeric ordering. Any new
temporal aggregator that needs to handle deep-time output must use those
helpers rather than ``min(...)``/``max(...)`` on the strings directly.
``tbox_merge`` does this transparently.

### Coordinate Format Standards

geoextent uses two coordinate order modes:

1. **Default (Native EPSG:4326)**: Coordinates follow EPSG:4326 native axis order: **(latitude, longitude)**
   - Bounding Box: `[minlat, minlon, maxlat, maxlon]`
   - Coordinate pairs: `[lat, lon]`
   - GeoJSON geometries: `{"type": "Point", "coordinates": [lat, lon]}`
   - WKT/WKB: Coordinates encoded in `[lat, lon]` order

2. **Legacy Mode** (`--legacy` CLI flag or `legacy=True` API parameter): Traditional GIS order **(longitude, latitude)**
   - Bounding Box: `[minlon, minlat, maxlon, maxlat]`
   - Coordinate pairs: `[lon, lat]`
   - Matches the old geoextent behavior and GeoJSON standard `[lon, lat]` order

3. **CRS**: Default to WGS84 (EPSG:4326) unless otherwise specified

4. **WKB output**: Uses **little-endian** (NDR, byte-order flag `01`) via `ogr.wkbNDR`, matching GDAL/PostGIS/Shapely defaults

### Internal vs Output Coordinate Order

- **Internally**, all processing uses traditional GIS order `[longitude, latitude]` (i.e. `[x, y]`)
- The coordinate swap to native EPSG:4326 `[latitude, longitude]` happens **only at the output boundary** of public API functions (`from_file`, `from_directory`, `from_remote`)
- OGR's `GetExtent()` returns `(minX, maxX, minY, maxY)` in traditional order; do **not** swap axes internally
- The `_swap_coordinate_order()` function in `extent.py` handles the output swap
- Internal calls between functions use `_internal=True` to prevent double-swapping

### Internal Function Contracts

- `bbox_merge()` and `convex_hull_merge()`: return canonical `GeospatialExtent` (see below). Accept legacy or canonical entries on input.
- All coordinate transformations use `[longitude, latitude]` order internally
- Handler modules historically return `{bbox: [minlon, minlat, maxlon, maxlat], crs}`; migrated handlers (currently `handle_csv`) build canonical `GeospatialExtent` internally and convert to the legacy handler shape at their public boundary via `to_legacy_handler`.
- `bbox_to_wkb()` / `convex_hull_coords_to_wkb()`: Always use `ogr.wkbNDR` (little-endian)

### Canonical GeospatialExtent (in progress)

Migration target: replace the four ad-hoc bbox shapes (4-tuple list, list-of-pairs ring, GeoJSON Polygon dict, 4-tuple + parallel `convex_hull_coords`) **and** the previously-detached `tbox` field with a single `GeospatialExtent` TypedDict defined in `geoextent/lib/geospatial_extent.py`. The type carries both the spatial and the temporal extent; all fields are optional so spatial-only, temporal-only, and combined extracts are all valid:

```python
class GeospatialExtent(TypedDict, total=False):
    envelope: list[float]   # [minx, miny, maxx, maxy] in EPSG:4326 lon/lat
    geometry: dict          # GeoJSON Polygon (rectangle when convex_hull=False)
    convex_hull: bool       # True iff geometry came from a computed hull, not the envelope
    tbox: list[str]         # [start, end] ISO date / signed-year strings (same format as tbox_merge)
    crs: str                # internal-only — handler→compute_bbox_wgs84 boundary; stripped after transform
    crs_wkt: str            # internal-only — same lifecycle as crs
```

**CRS in output**: the public output never contains a `crs` field. geoextent transforms every input to EPSG:4326 internally, which RFC 7946 already mandates for GeoJSON output.

**Conversion helpers** (in `geoextent.lib.geospatial_extent`):

- `to_canonical(legacy_dict)` — normalises any of the four legacy bbox shapes into `GeospatialExtent`. Preserves `crs`/`crs_wkt` for the handler boundary.
- `to_legacy(extent)` — emits the *merge shape* (`bbox` is the GeoJSON Polygon dict when `convex_hull=True`).
- `to_legacy_handler(extent)` — emits the *handler shape* (4-tuple `bbox` envelope + separate `convex_hull_coords` ring).

The two legacy shapes (handler vs merge) are a historical quirk that the canonical removes; both `to_legacy*` helpers exist to keep the pipeline working during the incremental migration.

**Pilot status (this session)**: the type exists, both merge functions produce canonical and are wrapped with `to_legacy(...)` at all call sites. `handle_csv` produces canonical internally and converts to the legacy handler shape at its public boundary. Other handlers and providers, the `from_*` public output, and the rest of the test suite still use the legacy shape. Public-API flip and remaining handler/provider migrations are scheduled as follow-up sessions.

**Next-step contract: rip out the legacy shapes.** The pilot's compatibility shims (`to_legacy`, `to_legacy_handler`, `_adapt_entry_for_merge`, and the four-shape branch in `to_canonical`) exist only to keep the test suite green during the staged migration. The follow-up session that flips the public API MUST also:

- delete `to_legacy` and `to_legacy_handler` and unwrap every callsite that wraps a merge result;
- delete `_adapt_entry_for_merge` and have merges read canonical entries directly;
- simplify `to_canonical` to a single canonical-passthrough (the legacy-shape detection branches go away because no caller produces legacy anymore);
- migrate every remaining handler and provider to produce `GeospatialExtent` directly — no handler-internal "build canonical then convert to legacy" pattern survives;
- update every test that reads `result["bbox"]` / `result["crs"]` to read `result["envelope"]` / `result["geometry"]`.

Internal breaking changes are explicitly permitted; the goal is a single shape with no shims.

## Development Commands

**IMPORTANT: Always use the project's `.venv` virtual environment.** The system Python may have mismatched GDAL bindings. The `.venv` has GDAL Python bindings that match the system GDAL library (both 3.11.4), which is critical for correct behavior. Run all commands via `.venv/bin/python` or activate the venv first:

```bash
# Activate the virtual environment (do this first!)
source .venv/bin/activate

# Or prefix commands explicitly
.venv/bin/python -m pytest ...
```

### Installation and Setup

```bash
# Install in development mode (inside .venv)
pip install -e .
```

### Testing

```bash
# Run fast tests only (default — excludes slow network tests and large downloads)
pytest

# Run provider smoke tests (one real-network test per provider, ~11 tests)
pytest -m provider_sample

# Run all tests except large downloads
pytest -m "not large_download"

# Run only slow network tests
pytest -m slow

# Run large download tests explicitly
pytest -m large_download

# Run ALL tests including large downloads
pytest -m ""

# Run tests with explicit parallelism control
pytest -n auto          # Auto-detect number of CPUs (default)
pytest -n 4             # Use 4 workers
pytest -n 1             # Disable parallelism

# Run specific test files (parallel execution still applies)
pytest tests/test_api.py
pytest tests/test_cli.py

# Run specific test with parallelism disabled (useful for debugging)
pytest -n 0 tests/test_api.py::test_specific_function
```

**Note:** Parallel test execution is enabled by default using `pytest-xdist` with automatic CPU detection. This significantly speeds up the test suite.

**Test markers:**
- **`slow`** — Network-dependent provider tests (auto-applied via `conftest.py`). Excluded by default.
- **`provider_sample`** — One representative real-network test per provider (~11 tests). A subset of `slow`.
- **`large_download`** — Tests that download >100MB of data. Excluded by default.

### Local Demo Servers (Journals)

When working on the ``journals/`` content providers (OJS / Janeway), use the
local dev servers:

- **OJS demo** (`gmdj` journal, ojsGeo plugin enabled):
  `http://localhost:8330/index.php/gmdj/`. Article view path:
  `/article/view/{N}` (e.g. `http://localhost:8330/index.php/gmdj/article/view/44`).
- **Janeway demo** (`dqj` journal, janeway_geometadata plugin enabled):
  `http://localhost:8000/dqj/`. Article view path: `/article/id/{N}/`
  (e.g. `http://localhost:8000/dqj/article/id/251/`). Article IDs drift as
  the dev DB is reset — list current ones via `curl /dqj/articles/`.
- Public OJS demo: `https://service.tib.eu/komet/ojs330/index.php/gmdj/` was shut down
  (2026); tests and docs use Wayback Machine snapshots instead, e.g.
  `https://web.archive.org/web/20261030104647id_/https://service.tib.eu/komet/ojs330/index.php/gmdj/article/view/39`
  (the `id_` suffix serves the original HTML without the Wayback toolbar).

The `WebFetch` tool auto-upgrades HTTP → HTTPS and will fail on localhost;
use `curl` via Bash for the demo servers.

### Code Formatting

```bash
# Format code with black
black geoextent/ tests/

# Check formatting without making changes
black --check geoextent/ tests/

# Set up pre-commit hooks (run once)
pre-commit install

# Run pre-commit hooks manually
pre-commit run --all-files
```

### Running the CLI

```bash
# Run as module
python -m geoextent --help

# Check version
python -m geoextent --version
```

### Local GitHub Actions Testing with act

The project includes configuration for testing GitHub Actions workflows locally using [act](https://github.com/nektos/act).

#### Installation

Install act on your system:

```bash
# macOS
brew install act

# Linux
curl https://raw.githubusercontent.com/nektos/act/master/install.sh | sudo bash

# Windows
choco install act-cli
```

#### Configuration Files

- `.actrc` - act configuration with Ubuntu 24.04 image and verbose logging

#### Running Tests Locally

Use the provided script for easy local testing:

```bash
# Run main Python package tests (default)
./scripts/test-local-ci.sh

# Run with specific Python version
./scripts/test-local-ci.sh --python-version 3.11

# List all available jobs
./scripts/test-local-ci.sh --list-jobs

# Show what would be executed (dry run)
./scripts/test-local-ci.sh --dry-run

# Run all workflows
./scripts/test-local-ci.sh --workflow all
```

#### Available Workflows

1. **pythonpackage** - Main test suite: fast tests, provider samples, and test collection verification
2. **documentation** - Documentation build and deployment
3. **codeql** - Security analysis

#### Direct act Commands

```bash
# Run main test workflow
act -W .github/workflows/pythonpackage.yml

# Run with specific Python version
act -W .github/workflows/pythonpackage.yml --matrix python-version:3.11

# List all jobs in a workflow
act -W .github/workflows/pythonpackage.yml --list
```

## Architecture Overview

The project follows a modular handler-based architecture:

### Core Components

1. **Main Entry Points**:
   - `geoextent/__main__.py` - CLI entry point
   - `geoextent/lib/extent.py` - Core extraction functions (`from_file`, `from_directory`, `from_remote`)

2. **Format Handlers** (in `geoextent/lib/`):
   - `handle_csv.py` - CSV file processing with coordinate detection
   - `handle_raster.py` - Raster data (GeoTIFF, Zarr, world files) processing using GDAL. Zarr stores (V2 and V3) are directory-based datasets handled like `.gdb` — routed to `from_file()` instead of being recursed into. Temporal extraction supports: NetCDF CF time dimensions, ACDD `time_coverage_start/end`, GeoTIFF `TIFFTAG_DATETIME`, and band-level `ACQUISITIONDATETIME` (IMAGERY domain)
   - `handle_vector.py` - Vector data (Shapefile, GeoJSON) processing using OGR
   - `handle_pointcloud.py` - Point cloud data (LAS/LAZ) processing using laspy. Header-only bounding box extraction (no point loading). Temporal extent from LAS header creation date. CRS via GeoTIFF VLR keys (`parse_crs()`).
   - `handle_text.py` - Plain-text inputs via spaCy NER (issue #112). Detects `LOC`/`GPE` place mentions, `DATE`/`TIME` calendar mentions, and named time-period mentions (via spaCy `PhraseMatcher` over the bundled ICS GTS2020 chart). Forward-geocodes places via `gazetteer.forward_geocode_names` (default backend: **Nominatim**, no API key needed) and resolves periods via `period_gazetteer.forward_geocode_periods`. Returns an envelope of resolved points + `place_names` provenance plus a `tbox` envelope + per-mention `date_entities` provenance (each tagged `kind: "date"` or `"period"`). On-by-default: `--text-method` defaults to `"ner"`, so plain-text inputs are processed automatically. Disable with `--text-method none`. A `_spacy_available()` guard in `check_file_supported` makes the handler silently decline when the optional `[nlp]` extra is not installed, so pre-existing workflows that happen to include `README.md` keep working. Backed by `geoextent.lib.text_extraction` (with `dates.py` for range/decade/century parsing and `periods.py` for the matcher), `geoextent.lib.period_gazetteer` (bundled ICS, ~178 geological units), and the `[nlp]` extra (`pip install geoextent[nlp]`).
   - `helpfunctions.py` - Utility functions for CRS transformations and validation

3. **Content Providers** (in `geoextent/lib/content_providers/`):
   - Support for extracting data from repositories (Zenodo, InvenioRDM instances, Figshare, 4TU.ResearchData (uses Djehuty platform with Figshare-compatible API, not Figshare itself), Dryad, PANGAEA, OSF, Dataverse, GFZ, ``journals/`` umbrella package (OJS, Janeway, Pensoft — shared meta-tag + JSON-LD parsing for journal article landing pages with the ``ojsGeo`` / ``janeway_geometadata`` plugins; richer-geometry-first priority that prefers JSON-LD ``spatialCoverage`` over bbox-only encodings; lifts the article DOI from the head for ``--external-metadata`` enrichment when the user passed a URL), Opara, Senckenberg, BGR, BAW, MDI-DE, Mendeley Data, Wikidata, RADAR, Arctic Data Center, DEIMS-SDR (follows external DOIs/URLs to supported providers by default; disable with ``--no-follow``), HALO DB (DLR, metadata-only, flight track geometry from GeoJSON search API), GBIF (metadata-only by default from Registry API; optional DwC-A data download from IPT endpoints), SEANOE (Ifremer/SISMER marine science, REST API metadata extraction and open-access file download; DOI prefix 10.17882), GeoScienceWorld (metadata-only, geoscience journal articles with GeoRef WKT coordinates; uses curl_cffi TLS impersonation for Cloudflare; various publisher DOI prefixes; planned refactor into ``journals/`` tracked in #115), UKCEH (UK Centre for Ecology & Hydrology EIDC, catalogue JSON API metadata extraction and dual download pattern: Apache datastore listing or data-package ZIP; DOI prefix 10.5285), GDI-DE (Geodateninfrastruktur Deutschland, national SDI catalogue with 771k+ records, metadata-only via CSW 2.0.2; geoportal.de URLs and bare UUIDs), STAC (SpatioTemporal Asset Catalog, metadata-only, extracts extent from STAC Collection JSON; supports known STAC API hosts and /stac/ URL patterns), DataONE (Data Observation Network for Earth, metadata-only via CN Solr API, covers ~20 member nodes including KNB, PISCO, EDI/LTER; DOI prefixes 10.5063/, 10.6085/; defers Arctic Data Center/PANGAEA/Dryad to dedicated providers))
   - ``InvenioRDM`` base provider supporting CaltechDATA, TU Wien, Frei-Data, GEO Knowledge Hub, TU Graz, Materials Cloud Archive, FDAT, DataPLANT ARChive, KTH, Prism, NYU Ultraviolet, B2SHARE (EUDAT)
   - Includes abstract ``CKANProvider`` base class for CKAN-based repositories (used by Senckenberg and generic CKAN provider)
   - Generic ``CKAN`` provider for any CKAN instance via dataset URL matching (``https://{host}/dataset/{id}``); known hosts include GeoKur TU Dresden, data.gov.uk, GovData.de, open.canada.ca, data.gov.au, catalog.data.gov; unknown hosts verified via API probe
   - ``STAC`` (SpatioTemporal Asset Catalog) metadata-only provider for STAC Collections served by any STAC-compliant API; extracts pre-computed ``extent.spatial.bbox`` and ``extent.temporal.interval`` directly from Collection JSON; supports known STAC API hosts (Element84, DLR, Terradue, WorldPop, Lantmateriet, etc.), ``/stac/`` URL path patterns, and JSON content-inspection fallback; handles content negotiation for HTML/JSON servers and open-ended temporal ranges
   - ``NFDI4Earth`` (NFDI4Earth Knowledge Hub) metadata-only provider for the Cordra-based digital object repository (1.3M+ datasets, 168 repositories, 415K data services); extracts spatial extent (WKT geometry) and temporal ranges from the SPARQL endpoint with Cordra REST API fallback; supports OneStop4All landing page URLs (``onestop4all.nfdi4earth.de/result/{id}``) and direct Cordra object URLs; follows ``landingPage`` to other supported providers (disable with ``--no-follow``)
   - ``GitHub`` data-download provider for public GitHub repositories; uses Git Trees API (2 API calls per repo) and raw file downloads; supports repository root, branch, and subdirectory URLs; preserves directory structure for co-located files; ``GitHostProvider`` abstract base class enables future git hosting providers
   - ``GitLab`` data-download provider for public GitLab repositories on gitlab.com and self-hosted instances; uses paginated Repository Tree API and raw file API; supports nested namespace paths (``group/subgroup/project``), ``/-/tree/{ref}/{path}`` URLs, and ``.git`` suffixes; three-stage instance detection: known hosts (20+ research/government instances), hostname heuristic (``gitlab`` in hostname), and API probe fallback; optional ``GITLAB_TOKEN`` for higher rate limits
   - ``Forgejo`` data-download provider for public Forgejo and Gitea repositories (including Codeberg.org, Helmholtz DataHub, DataLad Hub); uses Gitea REST API v1 for paginated tree listing and raw file downloads; three-stage instance detection: known hosts, hostname heuristic (``forgejo`` or ``gitea`` in hostname), and ``/api/v1/version`` probe fallback; optional ``FORGEJO_TOKEN`` for higher rate limits
   - ``SoftwareHeritage`` data-download provider for the universal software archive (Inria + UNESCO); supports persistent SWHIDs (``swh:1:dir:...``, ``swh:1:ori:...``, ``swh:1:rev:...``, ``swh:1:cnt:...``, ``swh:1:snp:...``, ``swh:1:rel:...``), browse URLs (``archive.softwareheritage.org``), and SWHID qualifiers (``origin=``, ``path=``); resolves through API chain (origin → visit → snapshot → revision → directory); optional ``SWH_TOKEN`` for 1200 req/hr (120 anonymous)
   - ``RemoteRaster`` metadata-only provider for direct HTTP(S) URLs to GeoTIFF/COG files; reads raster headers via GDAL ``/vsicurl/`` without downloading the full file; matches URLs ending in ``.tif`` or ``.tiff``; positioned last in provider list as catch-all
   - BGR, BAW, and MDI-DE all use CSW 2.0.2 with ISO 19115/19139 metadata via OWSLib; MDI-DE additionally supports WFS-based data download

### Handler Selection

The system automatically selects appropriate handlers based on file format:
- Files are tested against each handler module's `check_file_supported()` function
- Each handler provides format-specific `get_bounding_box()` and `get_temporal_extent()` methods
- All spatial extents are transformed to WGS84 (EPSG:4326) for consistency

### World File Support

World files provide geospatial transformation information for raster images without embedded georeferencing:

**Supported Extensions:**
- `.wld` (generic), `.jgw` (JPEG), `.pgw`/`.pngw` (PNG), `.tfw`/`.tifw` (TIFF), `.bpw` (BMP), `.gfw` (GIF)

**Implementation Details:**
- GDAL automatically detects world files when named correctly (e.g., `image.png` + `image.pngw`)
- `handle_raster.py` handles cases where projection reference is empty (world files without .prj)
- When no CRS is specified, assumes WGS84 (EPSG:4326)
- Test data available in `tests/testdata/worldfile/`

**Testing:**
- Test file: `test_api_worldfile.py`
- Example records: Zenodo 820562 (PNG+.pngw), Zenodo 7196949 (TIFF+.tfw)

### Key Functions

- `from_file()` - Extract extent from single file using threading for bbox/tbox extraction
- `from_directory()` - Recursively process directories and archives with timeout support
- `from_repository()` - Download and process data from research repositories
- `compute_bbox_wgs84()` - Transform bounding boxes to WGS84 coordinate system

### Dependencies

Key external dependencies:

- GDAL/OGR for geospatial data processing
- pandas for CSV handling
- pyproj for coordinate transformations
- patool for archive extraction
- requests for repository data downloading
- pangaeapy for PANGAEA data access
- crossref-commons for DOI metadata retrieval
- osfclient for OSF data access

**All packages listed in `setup.cfg` / `pyproject.toml` `install_requires` are required dependencies.** Do not wrap their imports in `try/except ImportError` — if they are missing, the installation is broken and should fail loudly. Only use `try/except ImportError` for genuinely optional dependencies that enable extra functionality (none exist currently).

### Adding New Content Providers or File Formats

When adding a new content provider or file format handler, it must be registered in **all** of the following places:

1. **`geoextent/lib/content_providers/__init__.py`** — import the module and add to `__all__`
2. **`geoextent/lib/extent.py`** — add to `_get_content_providers()` list (ordering matters for provider priority)
3. **Provider class** — add `provider_info()` classmethod (features.py reads it automatically)
4. **`tests/conftest.py`** — add the test file to `_PROVIDER_FILES` and a sample test to `_PROVIDER_SAMPLE_TESTS`
5. **`docs/source/changelog.rst`** — add changelog entry under "Unreleased"
6. **`CLAUDE.md`** — update the content providers list in the Architecture Overview section

For **journal-platform** providers (anything that scrapes article landing
pages), drop the new module into ``geoextent/lib/content_providers/journals/``
and subclass ``JournalProvider``. Override ``_is_my_platform`` (and, for
DOI-prefix shortcuts, ``validate_provider``). Reuse the shared meta-tag /
JSON-LD machinery rather than duplicating HTML parsing.

### Changelog Entry Style

``docs/source/changelog.rst`` is a release-notes artifact for end users, not
a design log. Keep entries short and intelligible to someone who has never
read the code.

**Aim for one sentence** announcing the change. Add a second only when the
user needs a workaround, a migration step, or a non-obvious "why".

**Do not include:**

- Internal symbols: private helpers (``signed_iso_format``,
  ``setuptools_scm.get_version``), private flags (``_internal=True``),
  module-internal function names (``handle_text.get_convex_hull``),
  call-graph mechanics ("propagated down to per-resource extractions").
- Implementation mechanics that will rot with the next refactor: byte
  sizes ("~325 KB → ~2.5 KB"), thresholds copied from upstream libraries
  ("150 KB MAX_URL_LEN"), third-party-library internals (``curl_cffi`` TLS
  impersonation, ``appimagetool`` zstd compression).
- Research notes, commentary, or rationale that belongs in commit messages
  or design docs ("research shows ``en_core_web_sm`` labels ``Holocene``
  as ``ORG``…").
- Multi-paragraph contracts. Link to the relevant how-to or reference
  page under ``docs/source/`` instead (assume docs are kept in step with
  the code on each release). **Never link the changelog to CLAUDE.md** —
  CLAUDE.md is internal contributor guidance and is not part of the
  user-facing documentation surface.

**Do include:**

- The user-visible behaviour change in plain language.
- New CLI flags, public API parameters, and their defaults.
- Migration steps for breaking changes.
- A short "why" only when the user would otherwise be surprised (e.g.
  default service swap because the old default required an env var).
- ``:issue:`N``` / ``:pr:`N``` cross-references.

If a bug fix only makes sense by exposing internals, either rewrite it
from the user's perspective ("Fix crash when ``--convex-hull`` is combined
with text-only inputs") or drop the entry — purely-internal bugs that no
user could have observed belong in the git log, not the changelog.

### Test Exception Handling

- **Never use broad `except Exception: pytest.skip(...)`** in tests — this silently hides real bugs.
- Use `except NETWORK_SKIP_EXCEPTIONS` (defined in `conftest.py`) for network-dependent tests that should be skipped on transient network failures: `(requests.RequestException, ConnectionError, TimeoutError, OSError)`.
- Only catch exceptions that are expected and specific. If a test fails due to a code bug, it should fail loudly, not be silently skipped.
- Periodically audit tests for overly broad exception catches that may mask regressions.

### Documentation Code Snippets (Smoke-Check)

Hand-written output blocks in the docs drift silently. The
`scripts/check_docs_examples.py` smoke-check script extracts tagged code
chunks, runs them, and diffs the result against the immediately following
expected-output block. Tag every new doc snippet you add so future code
changes break the doc build (or CI) instead of producing stale outputs.

**Tagging RST** — add the `:class:` option to a `code-block` directive:

```
.. code-block:: python
   :class: smoke-check

   from geoextent.lib import extent
   r = extent.from_file("tests/testdata/csv/wf.csv", bbox=True)
   print(r["envelope"])

.. code-block:: text
   :class: smoke-check-output

   [51.94881477206191, 7.6016807556152335, 51.974624029877454, 7.647256851196289]
```

**Tagging Markdown** — append the class to the fence info string:

````
```python smoke-check
print(2 + 2)
```

```text smoke-check-output
4
```
````

**Network-dependent examples** — use `smoke-check-network` instead of
`smoke-check` for snippets that need internet (remote DOIs, providers).
These are skipped by default in CI; run them locally with
`--include-network`.

**Masking environment-dependent values** — the literal token `<...>`
inside an expected-output block matches any non-empty run of non-quote,
non-newline characters. Use it to keep the rest of the diff sharp when a
field is non-deterministic across environments: `geoextent_extraction.version`
(setuptools-scm derives a dev-tag in CI), `statistics.total_size` (locale-
dependent formatting), absolute file paths, etc. Example:

```
.. code-block:: text
   :class: smoke-check-output

   {"version": "<...>", "envelope": [51.94, 7.60, 51.97, 7.65]}
```

Use sparingly — every wildcard is a piece of the output the check no
longer guards.

**When to tag (default: tag everything)**:

- Any new `.. code-block:: python`, `.. code-block:: bash`, `.. code-block:: shell`,
  or `.. code-block:: console` in `docs/` or `README.md`.
- Any new fenced Python / bash block in `README.md` or other Markdown.
- Exception: blocks that intentionally show wrong-way usage, fragments
  with placeholder identifiers (`<dataset_id>`), or pseudocode — leave
  those untagged. Add a comment if it's not obvious why.

**Relationship to `jupyter-execute`**: the `cli.rst`, `api.rst`, and
`supportedformats/index_supportedformats.rst` howtos use
`.. jupyter-execute::` directives, which run the code at doc-build time
and embed the actual output. That gives stronger drift protection than
the smoke-check (Sphinx fails the build on any error or output change).
Prefer `jupyter-execute` for Python-API examples; use `smoke-check` for
shell/CLI invocations and for examples in files that are not part of the
Sphinx doc build (README.md).

**Workflow**:

```bash
# Run all non-network examples (CI does this):
.venv/bin/python scripts/check_docs_examples.py

# Run including remote-provider examples:
.venv/bin/python scripts/check_docs_examples.py --include-network

# Rewrite expected-output blocks in place after an intentional change:
.venv/bin/python scripts/check_docs_examples.py --regenerate
```

The script returns 0 on full agreement and 1 on any diff or execution
failure. CI runs it as part of the `pythonpackage` workflow (without
`--include-network`).

## File Structure

```
geoextent/
├── __main__.py              # CLI entry point
├── lib/
│   ├── extent.py           # Core extraction logic
│   ├── handle_csv.py       # CSV format handler
│   ├── handle_raster.py    # Raster format handler
│   ├── handle_vector.py    # Vector format handler
│   ├── handle_pointcloud.py # Point cloud format handler (LAS/LAZ)
│   ├── helpfunctions.py    # Utility functions
│   └── content_providers/  # Repository integrations
tests/                      # Test files organized by format
```

## Testing Data

Test data is located in `tests/testdata/` with sample files for each supported format.

## Background Agent Research Reports

Background agent research results are saved in the `.claude/` directory (project-level). When running background research agents, save output reports to `.claude/research_<topic>.md`.

## Global rules

<!-- Source: own rule, added 2026-10-23; see ~/.claude/CLAUDE.md, rule G0.2. -->

This applies only if a user-level `~/.claude/CLAUDE.md` exists; otherwise
ignore this section. That file holds rules for all projects, with IDs such as
G1.1. Whenever one of them changes what you do, say so in your reply and name
the rule, e.g. "I found X. I did not do Y but suggest Z, following global rule
G1.1."

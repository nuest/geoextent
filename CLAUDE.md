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
# Run the core suite (default: offline, network blocked by a conftest fixture)
pytest

# Run provider smoke tests (one network test per provider)
pytest -m provider_sample

# Run network tests except large downloads
pytest -m "network and not large_download"

# Run all network tests
pytest -m network

# Run large download tests explicitly
pytest -m large_download

# Run ALL tests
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

**Test suites and markers:**
- **`core`** — Auto-applied to every test without `network`. Runs by default. The autouse `no_network` fixture in `conftest.py` refuses non-local connections, so core tests must mock HTTP (it does not reach subprocesses or GDAL's curl).
- **`network`** — Needs internet. Set it explicitly on the test, class, or module (`pytestmark = pytest.mark.network`); never per file name.
- **`provider_sample`** — One representative network test per provider, listed in `_PROVIDER_SAMPLE_TESTS` in `conftest.py`.
- **`large_download`** — Tests that download >100MB of data; always also `network`.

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

3. **Content Providers** (in `geoextent/lib/content_providers/`): one module per repository or platform. The full list, platform notes and gotchas are in `geoextent/lib/content_providers/CLAUDE.md`, which loads when working in that folder.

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

### Dependencies

**All packages listed in `setup.cfg` / `pyproject.toml` `install_requires` are required dependencies.** Do not wrap their imports in `try/except ImportError` — if they are missing, the installation is broken and should fail loudly. Only use `try/except ImportError` for genuinely optional dependencies that enable extra functionality (none exist currently).

### Adding New Content Providers or File Formats

When adding a new content provider or file format handler, it must be registered in **all** of the following places:

1. **`geoextent/lib/content_providers/__init__.py`** — import the module and add to `__all__`
2. **`geoextent/lib/extent.py`** — add to `_get_content_providers()` list (ordering matters for provider priority)
3. **Provider class** — add `provider_info()` classmethod (features.py reads it automatically)
4. **Tests** — mark the new test file's network tests with `@pytest.mark.network` (or `pytestmark` for the module) and add one sample test to `_PROVIDER_SAMPLE_TESTS` in `tests/conftest.py`
5. **`docs/source/changelog.rst`** — add changelog entry under "Unreleased"
6. **`CLAUDE.md`** — update the content providers list in the Architecture Overview section

For **journal-platform** providers (anything that scrapes article landing
pages), drop the new module into ``geoextent/lib/content_providers/journals/``
and subclass ``JournalProvider``. Override ``_is_my_platform`` (and, for
DOI-prefix shortcuts, ``validate_provider``). Reuse the shared meta-tag /
JSON-LD machinery rather than duplicating HTML parsing.

### Test Exception Handling

- **Never use broad `except Exception: pytest.skip(...)`** in tests — this silently hides real bugs.
- Use `except NETWORK_SKIP_EXCEPTIONS` (defined in `conftest.py`) for network-dependent tests that should be skipped on transient network failures: `(requests.RequestException, ConnectionError, TimeoutError, OSError)`.
- Only catch exceptions that are expected and specific. If a test fails due to a code bug, it should fail loudly, not be silently skipped.
- Periodically audit tests for overly broad exception catches that may mask regressions.

## Background Agent Research Reports

Background agent research results are saved in the `.claude/` directory (project-level). When running background research agents, save output reports to `.claude/research_<topic>.md`.

## Development Queue

<!-- Own rule, 2026-12-09 -->

At the start of a session, read `.claude/continuation.md` if it exists. It is a local, untracked queue of open work, with the working rules for picking it up. Update it when you finish or add an item.

## Documentation and Changelog

Tag every new code block in `docs/` and `README.md` for the smoke-check (`:class: smoke-check` in RST, ```` ```python smoke-check ```` in Markdown) and keep changelog entries to one user-facing sentence. The full rules are in `docs/CLAUDE.md`.

## Global rules

<!-- Source: own rule, added 2026-10-23; see ~/.claude/CLAUDE.md, rule G0.2. -->

This applies only if a user-level `~/.claude/CLAUDE.md` exists; otherwise
ignore this section. That file holds rules for all projects, with IDs such as
G1.1. Whenever one of them changes what you do, say so in your reply and name
the rule, e.g. "I found X. I did not do Y but suggest Z, following global rule
G1.1."

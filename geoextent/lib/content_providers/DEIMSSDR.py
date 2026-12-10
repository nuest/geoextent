"""
DEIMS-SDR content provider for geoextent.

DEIMS-SDR (Dynamic Ecological Information Management System - Site and Dataset Registry)
is a metadata registry for long-term ecological research sites, powered by eLTER. It does
not host data files.

Supported identifiers:
- Site URLs: https://deims.org/{uuid}, https://deims.org/sites/{uuid}
- API URLs: https://deims.org/api/sites/{uuid}

The site boundary is read from the DEIMS-SDR REST API as WKT (POINT, POLYGON,
MULTIPOLYGON); the temporal extent is the period the site has been running
(yearEstablished to yearClosed, or to today).

DEIMS-SDR no longer serves dataset records (nuest/geoextent#140): /api/datasets is
not in its API anymore. Dataset URLs are recognised only to fail with a clear
message; eLTER datasets are now catalogued in the eLTER Digital Asset Register
(nuest/geoextent#146).
"""

import datetime
import json
import logging
import os
import re

import requests
from osgeo import ogr

from geoextent.lib.content_providers.providers import (
    ContentProvider,
    create_session,
)

logger = logging.getLogger("geoextent")

_DEIMS_API_BASE = "https://deims.org/api"

# UUID pattern (RFC 4122)
_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
)

# URL patterns for DEIMS-SDR
_DATASET_URL_RE = re.compile(
    r"https?://deims\.org/(?:api/)?dataset[s]?/(" + _UUID_RE.pattern + r")",
    re.IGNORECASE,
)
_SITE_URL_RE = re.compile(
    r"https?://deims\.org/(?:api/)?site[s]?/(" + _UUID_RE.pattern + r")",
    re.IGNORECASE,
)
# Bare site URL: https://deims.org/{uuid} (no /dataset/ or /site/ prefix)
_BARE_SITE_URL_RE = re.compile(
    r"https?://deims\.org/(" + _UUID_RE.pattern + r")$",
    re.IGNORECASE,
)


class DEIMSSDR(ContentProvider):
    """Content provider for DEIMS-SDR (Dynamic Ecological Information Management System)."""

    @classmethod
    def provider_info(cls):
        return {
            "name": "DEIMS-SDR",
            "description": "DEIMS-SDR (Dynamic Ecological Information Management System - Site and Dataset Registry) is a metadata registry for long-term ecological research sites, powered by eLTER. It catalogues environmental research and monitoring facilities globally, with their boundaries as WKT.",
            "website": "https://deims.org/",
            "supported_identifiers": [
                "https://deims.org/{uuid}",
                "https://deims.org/sites/{uuid}",
                "https://deims.org/api/sites/{uuid}",
            ],
            "examples": [
                "https://deims.org/8eda49e9-1f4e-4f3e-b58e-e0bb25dc32a6",
            ],
            "notes": "Metadata-only provider for sites: DEIMS-SDR does not host data files; it provides site boundaries and the years a site has been running via its REST API. DEIMS-SDR no longer serves dataset records.",
        }

    @property
    def supports_metadata_extraction(self):
        return True

    def __init__(self):
        super().__init__()
        self.name = "DEIMS-SDR"
        self.reference = None
        self.resource_type = None  # "dataset" (no longer served) or "site"
        self.resource_uuid = None
        self.session = create_session()
        self.session.headers.update(
            {"Accept": "application/json", "User-Agent": "nuest/geoextent"}
        )

    def validate_provider(self, reference):
        """Check if the reference is a DEIMS-SDR URL.

        Args:
            reference (str): Identifier to validate

        Returns:
            bool: True if this is a DEIMS-SDR identifier
        """
        self.reference = reference

        # Dataset URL: https://deims.org/dataset/{uuid} or API variant.
        # Recognised only to fail with a clear message in download().
        m = _DATASET_URL_RE.search(reference)
        if m:
            self.resource_type = "dataset"
            self.resource_uuid = m.group(1)
            return True

        # Site URL: https://deims.org/sites/{uuid} or API variant
        m = _SITE_URL_RE.search(reference)
        if m:
            self.resource_type = "site"
            self.resource_uuid = m.group(1)
            return True

        # Bare site URL: https://deims.org/{uuid}
        m = _BARE_SITE_URL_RE.search(reference)
        if m:
            self.resource_type = "site"
            self.resource_uuid = m.group(1)
            return True

        return False

    def _fetch_metadata(self):
        """Fetch metadata from DEIMS-SDR API.

        Returns:
            dict: Parsed JSON response from the API
        """
        url = f"{_DEIMS_API_BASE}/sites/{self.resource_uuid}"

        logger.debug(f"Fetching DEIMS-SDR metadata from: {url}")
        response = self._get(url, timeout=30)
        response.raise_for_status()
        return response.json()

    def _extract_geometry_from_wkt(self, wkt_string):
        """Parse a WKT string and return OGR geometry.

        Args:
            wkt_string (str): WKT geometry string

        Returns:
            ogr.Geometry or None: Parsed geometry, or None on failure
        """
        if not wkt_string:
            return None
        geom = ogr.CreateGeometryFromWkt(wkt_string)
        if geom is None:
            logger.warning(f"Failed to parse WKT: {wkt_string[:100]}...")
        return geom

    def _extract_geographic(self, data):
        """Extract the site boundary from API response.

        Args:
            data (dict): Parsed API response

        Returns:
            ogr.Geometry or None: Combined geometry from all boundaries
        """
        geographic = data.get("attributes", {}).get("geographic")
        if geographic is None:
            return None

        entries = geographic if isinstance(geographic, list) else [geographic]

        combined = None
        for entry in entries:
            wkt = entry.get("boundaries")
            if not wkt:
                # Sites may also have a coordinates field (centroid point)
                wkt = entry.get("coordinates")
            if not wkt:
                continue

            geom = self._extract_geometry_from_wkt(wkt)
            if geom is None:
                continue

            if combined is None:
                combined = geom.Clone()
            else:
                combined = combined.Union(geom)

        return combined

    def _extract_temporal(self, data):
        """Extract the period a site has been running.

        From ``yearEstablished`` (1 January) to ``yearClosed`` (31 December),
        or to today for a site that is still running.

        Args:
            data (dict): Parsed API response

        Returns:
            tuple or None: (start_date, end_date) as ISO strings, or None
        """
        general = data.get("attributes", {}).get("general") or {}
        established = general.get("yearEstablished")
        if not established:
            return None
        closed = general.get("yearClosed")
        end = f"{closed}-12-31" if closed else datetime.date.today().isoformat()
        return (f"{established}-01-01", end)

    def _create_geojson(self, geom, data, temporal, folder):
        """Create a GeoJSON file from extracted geometry and metadata.

        Args:
            geom (ogr.Geometry): The geometry to write
            data (dict): Original API response (for properties)
            temporal (tuple or None): (start, end) dates
            folder (str): Target directory

        Returns:
            str: Path to created GeoJSON file
        """
        geojson_geom = json.loads(geom.ExportToJson())
        title = data.get("title", "")

        properties = {
            "source": "DEIMS-SDR",
            "title": title,
            "resource_type": self.resource_type,
            "resource_id": self.resource_uuid,
            "url": self.reference,
        }

        if temporal:
            properties["start_time"] = temporal[0]
            properties["end_time"] = temporal[1]

        geojson = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": geojson_geom,
                    "properties": properties,
                }
            ],
        }

        filename = f"deims_{self.resource_type}_{self.resource_uuid}.geojson"
        filepath = os.path.join(folder, filename)
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(geojson, f, indent=2, ensure_ascii=False)

        logger.debug(f"Created GeoJSON file: {filepath}")
        return filepath

    def download(
        self,
        folder,
        throttle=False,
        download_data=True,
        show_progress=True,
        max_size_bytes=None,
        max_download_method="ordered",
        max_download_method_seed=None,
        download_skip_nogeo=False,
        download_skip_nogeo_exts=None,
        max_download_workers=4,
        progress_callback=None,
    ):
        """Extract the site boundary from DEIMS-SDR and create GeoJSON.

        DEIMS-SDR is metadata-only: it does not host data files.

        Args:
            folder (str): Target directory for GeoJSON output
            (other parameters accepted for API compatibility but not used)

        Raises:
            ValueError: for dataset URLs, which DEIMS-SDR no longer serves

        Returns:
            str: Path to output directory containing GeoJSON file(s)
        """
        if self.resource_type == "dataset":
            raise ValueError(
                f"DEIMS-SDR no longer serves dataset records, so {self.reference} "
                "cannot be read. eLTER datasets are now catalogued in the eLTER "
                "Digital Asset Register, https://dar.elter-ri.eu/"
            )

        logger.info(
            f"Extracting metadata from DEIMS-SDR: {self.resource_type} "
            f"{self.resource_uuid}"
        )

        download_dir = os.path.join(
            folder, f"deims_{self.resource_type}_{self.resource_uuid}"
        )
        os.makedirs(download_dir, exist_ok=True)

        try:
            data = self._fetch_metadata()

            geom = self._extract_geographic(data)
            if geom is None:
                logger.warning(
                    f"No geographic data found for DEIMS-SDR "
                    f"{self.resource_type} {self.resource_uuid}"
                )
                return download_dir

            temporal = self._extract_temporal(data)
            self._create_geojson(geom, data, temporal, download_dir)
            return download_dir

        except requests.RequestException as e:
            logger.error(f"Error fetching DEIMS-SDR metadata: {e}")
            raise

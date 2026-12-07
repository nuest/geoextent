"""
GEOMAR OSIS (Ocean Science Information System) content provider for geoextent.

OSIS catalogues the expeditions (cruise legs) of GEOMAR Helmholtz Centre for
Ocean Research Kiel with their events: station work and gear deployments, each
with a position and a time (issue #126).

Supported identifiers (numeric expedition ids only):
- App URLs: https://osis.geomar.de/app/expeditions/{id}
- API URLs: https://osis.geomar.de/api/v1/expeditions/{id}[/events]

Bare ids (``341032``) are not accepted, so that arbitrary numbers are not sent
to the service.

Metadata extraction (metadata-only):
- ``/api/v1/expeditions/{id}`` gives the leg name (e.g. ``SO255``) and the
  research area as text. Its ``planned_area_geojson`` field was empty in all
  records sampled on 2026-12-08, so it is not used.
- ``/api/v1/expeditions/{id}/events`` gives the events. Their positions form
  the spatial extent (a MultiPoint, longitudes normalised to [-180, 180]) and
  the first and last event time the temporal extent. The GEOMAR Maps
  ``researchArea`` of a leg is derived from the same events (identical box and
  times for SO255), so following to GEOMAR Maps would add only the ship
  track.

geoextent has no antimeridian support: events on both sides of it yield an
extent that spans all longitudes.
"""

import json
import logging
import os
import re
from datetime import datetime
from urllib.parse import urlparse

from geoextent.lib.content_providers.GEOMARMaps import _normalise_lon
from geoextent.lib.content_providers.providers import ContentProvider, create_session

logger = logging.getLogger("geoextent")

_HOST = "osis.geomar.de"
_API_BASE = f"https://{_HOST}/api/v1"

_PATH_RE = re.compile(
    r"^/(?:app|api/v1)/expeditions/(?P<id>\d+)(?:/events)?/?$", re.IGNORECASE
)


def _event_date(value):
    """ISO date from an OSIS event time ("2017-03-04 21:28"), or None."""
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.strip()).date().isoformat()
    except ValueError:
        return None


def _coordinate(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None  # not NaN


class OSIS(ContentProvider):
    """Content provider for GEOMAR OSIS expeditions (osis.geomar.de)."""

    @classmethod
    def provider_info(cls):
        return {
            "name": "GEOMAR OSIS",
            "description": (
                "OSIS, the Ocean Science Information System of the GEOMAR "
                "Helmholtz Centre for Ocean Research Kiel, catalogues research "
                "expeditions with their stations and gear deployments. This "
                "provider extracts the spatial extent from the positions of an "
                "expedition's events and the temporal extent from their times."
            ),
            "website": "https://osis.geomar.de/app/",
            "supported_identifiers": [
                "https://osis.geomar.de/app/expeditions/{id}",
                "https://osis.geomar.de/api/v1/expeditions/{id}",
            ],
            "examples": [
                "https://osis.geomar.de/app/expeditions/341032",
            ],
            "notes": (
                "Metadata-only provider. Only open-access expeditions are "
                "available. Events on both sides of the antimeridian give an "
                "extent spanning all longitudes."
            ),
        }

    @property
    def supports_metadata_extraction(self):
        return True

    def __init__(self):
        super().__init__()
        self.name = "GEOMAR OSIS"
        self.reference = None
        self.expedition_id = None
        self.session = create_session()

    def validate_provider(self, reference):
        """Accept OSIS expedition URLs (no network request)."""
        if not isinstance(reference, str):
            return False
        parsed = urlparse(reference.strip())
        if parsed.scheme not in ("http", "https") or parsed.hostname != _HOST:
            return False
        m = _PATH_RE.match(parsed.path)
        if not m:
            return False
        self.reference = reference
        self.expedition_id = m.group("id")
        return True

    # --- API ---------------------------------------------------------------

    def _get_json(self, url):
        """JSON from ``url``; None for 404, raises for other HTTP errors."""
        response = self._get(url, timeout=120)
        if response.status_code == 404:
            logger.warning("OSIS: %s", self._message(response))
            return None
        response.raise_for_status()
        return response.json()

    @staticmethod
    def _message(response):
        try:
            return response.json().get("message") or response.reason
        except ValueError:
            return response.reason

    def _fetch_expedition(self):
        data = self._get_json(f"{_API_BASE}/expeditions/{self.expedition_id}")
        return data if isinstance(data, dict) else None

    def _fetch_events(self):
        data = self._get_json(f"{_API_BASE}/expeditions/{self.expedition_id}/events")
        return data if isinstance(data, list) else []

    # --- extraction --------------------------------------------------------

    @staticmethod
    def _points(events):
        """Unique (lon, lat) positions of the events, longitudes normalised."""
        points = {}
        for event in events:
            lat = _coordinate(event.get("latitude"))
            lon = _coordinate(event.get("longitude"))
            if lat is None or lon is None or not -90 <= lat <= 90:
                continue
            point = [_normalise_lon(lon), lat]
            points[tuple(point)] = point
        return list(points.values())

    @staticmethod
    def _temporal(events):
        dates = sorted(d for d in (_event_date(e.get("time")) for e in events) if d)
        return (dates[0], dates[-1]) if dates else None

    def _build_feature(self, expedition, events):
        points = self._points(events)
        temporal = self._temporal(events)
        if not points and temporal is None:
            return None

        properties = {
            "source": "GEOMAR OSIS",
            "expedition_id": self.expedition_id,
            "url": f"https://{_HOST}/app/expeditions/{self.expedition_id}",
            "event_count": len(events),
        }
        if expedition:
            for key in ("name", "optional_label", "research_area", "expocode"):
                if expedition.get(key):
                    properties[key] = expedition[key]
        if temporal:
            properties["start_time"], properties["end_time"] = temporal

        geometry = {"type": "MultiPoint", "coordinates": points} if points else None
        return {"type": "Feature", "geometry": geometry, "properties": properties}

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
        """Write the expedition's event positions and dates as a GeoJSON file.

        OSIS offers no data files, so this provider always works in
        metadata-only mode, whatever ``download_data`` says.
        """
        logger.info("Extracting metadata from OSIS expedition %s", self.expedition_id)

        download_dir = os.path.join(folder, f"osis_{self.expedition_id}")
        os.makedirs(download_dir, exist_ok=True)

        expedition = self._fetch_expedition()
        if expedition is None:
            return download_dir
        events = self._fetch_events()

        feature = self._build_feature(expedition, events)
        if feature is None:
            logger.warning(
                "OSIS expedition %s (%s) has no events with a position or time",
                self.expedition_id,
                expedition.get("name"),
            )
            return download_dir

        filepath = os.path.join(download_dir, f"osis_{self.expedition_id}.geojson")
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(
                {"type": "FeatureCollection", "features": [feature]},
                f,
                indent=2,
                ensure_ascii=False,
            )
        logger.debug("Created GeoJSON file: %s", filepath)
        return download_dir

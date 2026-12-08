"""Network tests for the GEOMAR Maps provider (maps.geomar.de, issue #125).

Offline tests (identifiers, fallbacks, longitude normalisation) are in
``test_geomar_maps.py``.
"""

import pytest

import geoextent.lib.extent as geoextent
from conftest import NETWORK_SKIP_EXCEPTIONS

pytestmark = pytest.mark.network  # every test here needs the internet

_BASE = "https://maps.geomar.de/mapgen_ds/expeditions"


def test_geomar_maps_metadata_only_extraction():
    """Provider sample test: leg AL328/1 of RV Alkor, North Sea, October 2008."""
    try:
        result = geoextent.from_remote(
            f"{_BASE}/AL328%252F1/researchArea", bbox=True, tbox=True
        )
    except NETWORK_SKIP_EXCEPTIONS as e:
        pytest.skip(f"Network error: {e}")

    # Native EPSG:4326 order [minlat, minlon, maxlat, maxlon]; values of the
    # simplified track on 2026-12-07
    assert result["envelope"] == pytest.approx(
        [53.449, 6.078, 55.109, 10.180], abs=0.01
    )
    # researchArea start_date / end_date
    assert result["tbox"] == ["2008-10-09", "2008-10-28"]


def test_geomar_maps_track_crossing_the_antimeridian():
    """SO255 crosses 180°: valid output, spanning all longitudes (no antimeridian support)."""
    try:
        result = geoextent.from_remote(f"{_BASE}/SO255", bbox=True, tbox=True)
    except NETWORK_SKIP_EXCEPTIONS as e:
        pytest.skip(f"Network error: {e}")

    minlat, minlon, maxlat, maxlon = result["envelope"]
    assert (minlat, maxlat) == pytest.approx((-36.84, -27.99), abs=0.01)
    assert -180 <= minlon < -170 and 170 < maxlon <= 180
    assert result["tbox"] == ["2017-03-04", "2017-04-08"]

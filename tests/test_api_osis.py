"""Network tests for the GEOMAR OSIS provider (osis.geomar.de, issue #126).

Offline tests (identifiers, event parsing, error handling) are in
``test_osis.py``.
"""

import pytest

import geoextent.lib.extent as geoextent
from conftest import NETWORK_SKIP_EXCEPTIONS

pytestmark = pytest.mark.network  # every test here needs the internet


def test_osis_metadata_only_extraction():
    """Provider sample test: expedition AL556 (RV Alkor, Baltic Sea, May 2021)."""
    try:
        result = geoextent.from_remote(
            "https://osis.geomar.de/app/expeditions/358411", bbox=True, tbox=True
        )
    except NETWORK_SKIP_EXCEPTIONS as e:
        pytest.skip(f"Network error: {e}")

    # Native EPSG:4326 order [minlat, minlon, maxlat, maxlon]; event positions
    # on 2026-12-08
    assert result["envelope"] == pytest.approx(
        [54.1398, 10.0141, 55.7916, 19.2842], abs=0.01
    )
    assert result["tbox"] == ["2021-05-14", "2021-05-27"]

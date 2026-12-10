"""Tests for DEIMS-SDR provider integration.

Tests cover:
- URL validation (no network)
- Dataset URLs failing with a clear error: DEIMS-SDR no longer serves
  dataset records (nuest/geoextent#140)
- Metadata-only extraction of site boundaries (complex polygons, southern
  hemisphere)
- Integration with download_data=False, --no-metadata-fallback and
  metadata_first
"""

import datetime

import pytest
import geoextent.lib.extent as geoextent
from geoextent.lib.content_providers.DEIMSSDR import DEIMSSDR
from conftest import NETWORK_SKIP_EXCEPTIONS

# Tolerance for coordinate comparisons
_TOL = 0.01


# --- Validation tests (no network, fast) ---


class TestDEIMSSDRValidation:
    """Fast validation tests that do not require network access."""

    def test_deimssdr_dataset_url_validation(self):
        provider = DEIMSSDR()
        assert provider.validate_provider(
            "https://deims.org/dataset/1a179105-8f6d-416c-98a4-c819006a1255"
        )
        assert provider.resource_type == "dataset"
        assert provider.resource_uuid == "1a179105-8f6d-416c-98a4-c819006a1255"

    def test_deimssdr_site_url_validation(self):
        provider = DEIMSSDR()
        assert provider.validate_provider(
            "https://deims.org/8eda49e9-1f4e-4f3e-b58e-e0bb25dc32a6"
        )
        assert provider.resource_type == "site"
        assert provider.resource_uuid == "8eda49e9-1f4e-4f3e-b58e-e0bb25dc32a6"

    def test_deimssdr_api_dataset_url_validation(self):
        provider = DEIMSSDR()
        assert provider.validate_provider(
            "https://deims.org/api/datasets/3d87da8b-2b07-41c7-bf05-417832de4fa2"
        )
        assert provider.resource_type == "dataset"

    def test_deimssdr_api_site_url_validation(self):
        provider = DEIMSSDR()
        assert provider.validate_provider(
            "https://deims.org/api/sites/8eda49e9-1f4e-4f3e-b58e-e0bb25dc32a6"
        )
        assert provider.resource_type == "site"

    def test_deimssdr_invalid_identifiers(self):
        provider = DEIMSSDR()
        assert not provider.validate_provider("https://zenodo.org/records/820562")
        assert not provider.validate_provider("10.5281/zenodo.820562")
        assert not provider.validate_provider("Q64")
        assert not provider.validate_provider("not-a-url")
        # Bare UUID without deims.org hostname should not match
        assert not provider.validate_provider("1a179105-8f6d-416c-98a4-c819006a1255")

    def test_deimssdr_supports_metadata_extraction(self):
        provider = DEIMSSDR()
        assert provider.supports_metadata_extraction is True


class TestDEIMSSDRSiteTemporal:
    """Temporal extent of a site from yearEstablished / yearClosed."""

    @staticmethod
    def _site(established, closed):
        return {
            "title": "Test site",
            "attributes": {
                "general": {"yearEstablished": established, "yearClosed": closed},
                "geographic": {"coordinates": "POINT (14.442 47.842)"},
            },
        }

    def test_closed_site(self):
        assert DEIMSSDR()._extract_temporal(self._site(1992, 2010)) == (
            "1992-01-01",
            "2010-12-31",
        )

    def test_ongoing_site_ends_today(self):
        import datetime

        today = datetime.date.today().isoformat()
        assert DEIMSSDR()._extract_temporal(self._site(1992, None)) == (
            "1992-01-01",
            today,
        )

    def test_no_year_established(self):
        assert DEIMSSDR()._extract_temporal(self._site(None, None)) is None

    def test_site_tbox_through_pipeline(self, monkeypatch):
        """From the site record to the tbox of from_remote, without network."""
        monkeypatch.setattr(
            DEIMSSDR,
            "_fetch_metadata",
            lambda self: TestDEIMSSDRSiteTemporal._site(1992, 2010),
        )
        result = geoextent.from_remote(
            "https://deims.org/8eda49e9-1f4e-4f3e-b58e-e0bb25dc32a6",
            bbox=True,
            tbox=True,
        )
        assert result["tbox"] == ["1992-01-01", "2010-12-31"]
        assert result["envelope"][0] == pytest.approx(47.842)


def test_deims_url_matched_before_ckan_probe(monkeypatch):
    """deims.org/dataset/... looks like a CKAN URL; DEIMS-SDR must win without a probe."""
    import requests
    from geoextent.lib.extent import _get_content_providers
    from geoextent.lib.content_providers.providers import find_provider

    requested = []

    def record(self, request, **kwargs):
        requested.append(request.url)
        raise requests.ConnectionError("blocked in test")

    monkeypatch.setattr(requests.Session, "send", record)
    provider = find_provider(
        "https://deims.org/dataset/3d87da8b-2b07-41c7-bf05-417832de4fa2",
        _get_content_providers(),
    )
    assert provider.name == "DEIMS-SDR"
    assert requested == []


class TestDEIMSSDRDatasetsGone:
    """DEIMS-SDR no longer serves dataset records (nuest/geoextent#140)."""

    @pytest.mark.parametrize(
        "url",
        [
            "https://deims.org/dataset/3d87da8b-2b07-41c7-bf05-417832de4fa2",
            "https://deims.org/api/datasets/3d87da8b-2b07-41c7-bf05-417832de4fa2",
        ],
    )
    def test_dataset_url_gives_clear_error_without_request(self, url, tmp_path):
        provider = DEIMSSDR()
        assert provider.validate_provider(url)

        def no_request(*args, **kwargs):
            raise AssertionError("unexpected request")

        provider._get = no_request
        provider._request = no_request
        with pytest.raises(ValueError, match="no longer serves dataset records"):
            provider.download(str(tmp_path))


# --- Site extraction tests (network required) ---


@pytest.mark.network
class TestDEIMSSDRSites:
    """Network tests for DEIMS-SDR site-level extraction."""

    def test_deimssdr_site_zobelboden_austria(self):
        """LTER Zobelboden (Austria): complex POLYGON boundary, running since 1992."""
        try:
            result = geoextent.from_remote(
                "https://deims.org/8eda49e9-1f4e-4f3e-b58e-e0bb25dc32a6",
                bbox=True,
                tbox=True,
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")

        assert result is not None
        assert "envelope" in result

        # Zobelboden is in Austria (~14.4E, ~47.8N)
        bbox = result["envelope"]
        assert bbox[1] == pytest.approx(14.44, abs=0.1)
        assert bbox[0] == pytest.approx(47.84, abs=0.1)

        # yearEstablished 1992, yearClosed null: running until today
        assert result["tbox"][0] == "1992-01-01"
        assert result["tbox"][1] == datetime.date.today().isoformat()

    def test_deimssdr_site_rosalia_austria(self):
        """Lehrforst Rosalia (Austria): very complex POLYGON boundary."""
        try:
            result = geoextent.from_remote(
                "https://deims.org/77c127c4-2ebe-453b-b5af-61858ff02e31",
                bbox=True,
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")

        assert result is not None
        assert "envelope" in result
        # Rosalia is in Austria (~16.28E, ~47.70N)
        bbox = result["envelope"]
        assert bbox[1] == pytest.approx(16.28, abs=0.1)
        assert bbox[0] == pytest.approx(47.70, abs=0.1)

    def test_deimssdr_site_algoa_bay_south_africa(self):
        """Algoa Bay (South Africa): Southern hemisphere POLYGON."""
        try:
            result = geoextent.from_remote(
                "https://deims.org/6dfa31b5-f5d2-4579-b869-c329c2b76af6",
                bbox=True,
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")

        assert result is not None
        assert "envelope" in result
        # Algoa Bay is in South Africa (~24.6-26.9E, ~-34.3 to -33.6S)
        bbox = result["envelope"]
        assert bbox[0] == pytest.approx(-34.0, abs=1.0)  # minlat (southern hemisphere)
        assert bbox[1] == pytest.approx(24.61, abs=0.5)  # minlon
        assert bbox[3] == pytest.approx(26.91, abs=0.5)  # maxlon


# --- Integration tests ---


@pytest.mark.network
class TestDEIMSSDRIntegration:
    """Integration tests for DEIMS-SDR with various extraction modes."""

    def test_deimssdr_no_download_data(self):
        """With download_data=False, should still return metadata (DEIMS is always metadata)."""
        try:
            result = geoextent.from_remote(
                "https://deims.org/8eda49e9-1f4e-4f3e-b58e-e0bb25dc32a6",
                bbox=True,
                download_data=False,
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")

        assert result is not None
        assert "envelope" in result

    def test_deimssdr_no_metadata_fallback(self):
        """With metadata_fallback=False, should still work (DEIMS always produces metadata)."""
        try:
            result = geoextent.from_remote(
                "https://deims.org/8eda49e9-1f4e-4f3e-b58e-e0bb25dc32a6",
                bbox=True,
                metadata_fallback=False,
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")

        assert result is not None
        assert "envelope" in result

    def test_deimssdr_metadata_first(self):
        """With metadata_first=True, should use metadata extraction."""
        try:
            result = geoextent.from_remote(
                "https://deims.org/77c127c4-2ebe-453b-b5af-61858ff02e31",
                bbox=True,
                metadata_first=True,
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")

        assert result is not None
        assert "envelope" in result

    def test_deimssdr_bbox_only(self):
        """Extract only bbox (no tbox)."""
        try:
            result = geoextent.from_remote(
                "https://deims.org/api/sites/6dfa31b5-f5d2-4579-b869-c329c2b76af6",
                bbox=True,
                tbox=False,
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")

        assert result is not None
        assert "envelope" in result
        assert "tbox" not in result

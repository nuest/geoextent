"""Offline tests: RADAR reports a refused request (HTTP 403) as such (#141)."""

from unittest import mock

import pytest
import requests

import geoextent.lib.extent as geoextent
from geoextent.lib.content_providers.providers import DoiProvider
from geoextent.lib.content_providers.RADAR import RADAR
from geoextent.lib.exceptions import AccessRefusedError

DOI = "10.35097/tvn5vujqfvf99f32"


def _forbidden(url, **kwargs):
    r = requests.Response()
    r.status_code = 403
    r.reason = "Forbidden"
    r.url = url
    r._content = b"<html>Forbidden</html>"
    return r


def test_error_names_provider_host_and_status():
    err = AccessRefusedError("https://example.org/x", "RADAR", 403)
    assert not isinstance(err, requests.RequestException)
    assert "RADAR" in str(err) and "example.org" in str(err) and "403" in str(err)


def test_file_listing_403_raises_access_refused():
    provider = RADAR()
    provider.validate_provider(DOI)
    with mock.patch.object(DoiProvider, "_request", side_effect=_forbidden):
        with pytest.raises(AccessRefusedError) as exc:
            provider._get_file_metadata()
    assert "radar-service.eu" in str(exc.value)
    assert exc.value.status_code == 403


def test_download_403_raises_access_refused(tmp_path):
    provider = RADAR()
    provider.validate_provider(DOI)
    with mock.patch.object(DoiProvider, "_request", side_effect=_forbidden):
        with pytest.raises(AccessRefusedError):
            provider.download(str(tmp_path))


def test_from_remote_surfaces_access_refused():
    with mock.patch.object(DoiProvider, "_request", side_effect=_forbidden):
        with pytest.raises(AccessRefusedError):
            geoextent.from_remote(DOI, bbox=True, download_data=True)


def test_content_403_raises_access_refused(tmp_path):
    """The listing works but the archive download is refused."""
    provider = RADAR()
    provider.validate_provider(DOI)
    listing = requests.Response()
    listing.status_code = 200
    listing._content = b'[{"path": "a.gpkg", "size": 10, "archive_version": "1"}]'
    listing.url = "https://www.radar-service.eu/radar-backend/archives/x"
    with mock.patch.object(DoiProvider, "_request", return_value=listing):
        with mock.patch.object(
            RADAR,
            "_download_file_optimized",
            side_effect=requests.HTTPError(response=_forbidden("https://x/content")),
        ):
            with pytest.raises(AccessRefusedError):
                provider.download(str(tmp_path))

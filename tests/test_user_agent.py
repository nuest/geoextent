"""All HTTP sessions identify themselves as geoextent.

ioerDATA (data.fdz.ioer.de) answers 403 to the default ``python-requests/*``
User-Agent, and the failure showed up as a misleading Harvard Dataverse error
(nuest/geoextent#143).
"""

import pytest
import requests

import geoextent
import geoextent.lib.extent as extent
from geoextent.lib.content_providers import providers
from geoextent.lib.content_providers.Dataverse import Dataverse


def _agent(session):
    return session.headers["User-Agent"]


def test_create_session_identifies_geoextent():
    agent = _agent(providers.create_session())
    assert agent.startswith(f"geoextent/{geoextent.__version__} ")
    assert "https://github.com/nuest/geoextent" in agent
    assert "python-requests" not in agent


def test_every_provider_session_uses_the_shared_agent():
    expected = _agent(providers.create_session())
    checked = 0
    for provider_class in extent._get_content_providers():
        provider = provider_class()
        session = getattr(provider, "session", None)
        if session is None and hasattr(provider, "_get_session"):
            session = provider._get_session()
        if session is None:
            continue
        checked += 1
        assert _agent(session) == expected, provider_class.__name__
    assert checked > 20


def _http_error(url, status=403):
    response = requests.Response()
    response.status_code = status
    response.url = url
    return requests.HTTPError(
        f"{status} Client Error: Forbidden for url: {url}", response=response
    )


class TestDataverseHostDiscovery:
    def _provider(self, monkeypatch, error):
        provider = Dataverse()
        assert provider.validate_provider("10.71830/VDMUWW")

        def fail(url, **kwargs):
            raise error

        monkeypatch.setattr(provider, "_request", fail)
        return provider

    def test_refused_host_is_reported_not_replaced_by_harvard(self, monkeypatch):
        provider = self._provider(
            monkeypatch,
            _http_error(
                "https://data.fdz.ioer.de/citation?persistentId=doi:10.71830/VDMUWW"
            ),
        )
        with pytest.raises(requests.HTTPError) as excinfo:
            provider._get_api_base_url()
        assert "data.fdz.ioer.de" in str(excinfo.value)
        assert "403" in str(excinfo.value)
        assert provider.host is None

    def test_connection_error_still_defaults_with_a_warning(self, monkeypatch, caplog):
        provider = self._provider(monkeypatch, requests.ConnectionError("doi.org down"))
        with caplog.at_level("WARNING", logger="geoextent"):
            assert provider._get_api_base_url() == "https://dataverse.harvard.edu/api"
        assert "doi.org down" in caplog.text

    def test_unknown_doi_still_defaults_with_a_warning(self, monkeypatch, caplog):
        provider = self._provider(
            monkeypatch, _http_error("https://doi.org/10.71830/NOPE", status=404)
        )
        with caplog.at_level("WARNING", logger="geoextent"):
            assert provider._get_api_base_url() == "https://dataverse.harvard.edu/api"
        assert "404" in caplog.text

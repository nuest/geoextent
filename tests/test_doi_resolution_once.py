"""Offline tests: one provider lookup resolves a DOI via doi.org only once (#138)."""

from unittest import mock

import requests

from geoextent.lib.content_providers.providers import DoiProvider, find_provider
from geoextent.lib.content_providers.Zenodo import Zenodo
from geoextent.lib.extent import _get_content_providers


def _doi_response(url):
    r = requests.Response()
    r.status_code = 200
    r.url = url
    r._content = b""
    return r


def _doi_org_calls(request):
    return [
        c
        for c in request.call_args_list
        if str(c.args[0] if c.args else c.kwargs.get("url")).startswith(
            "https://doi.org/"
        )
    ]


def test_unresolvable_doi_hits_doi_org_once():
    with mock.patch.object(
        DoiProvider, "_request", side_effect=requests.ConnectionError("offline")
    ) as req:
        result = find_provider("10.1234/does-not-exist", _get_content_providers())
    assert result is None
    assert len(_doi_org_calls(req)) == 1


def test_http_error_is_cached_too():
    def fail(url, **kw):
        r = requests.Response()
        r.status_code = 404
        r.url = url
        return r

    with mock.patch.object(DoiProvider, "_request", side_effect=fail) as req:
        find_provider("10.1234/does-not-exist", _get_content_providers())
    assert len(_doi_org_calls(req)) == 1


def test_cache_does_not_outlive_lookup():
    with mock.patch.object(
        DoiProvider, "_request", return_value=_doi_response("https://example.org/a")
    ) as req:
        find_provider("10.1234/x", _get_content_providers())
        find_provider("10.1234/x", _get_content_providers())
    assert len(_doi_org_calls(req)) == 2


def test_get_url_outside_lookup_is_not_cached():
    provider = Zenodo()
    provider.reference = "10.1234/x"
    with mock.patch.object(
        DoiProvider, "_request", return_value=_doi_response("https://example.org/a")
    ) as req:
        assert provider.get_url == "https://example.org/a"
        assert provider.get_url == "https://example.org/a"
    assert len(_doi_org_calls(req)) == 2


def test_selected_provider_does_not_keep_the_lookup_cache():
    with mock.patch.object(
        DoiProvider,
        "_request",
        return_value=_doi_response("https://zenodo.org/records/1"),
    ):
        provider = find_provider("10.5281/zenodo.1", _get_content_providers())
    assert provider is not None
    assert provider._doi_cache is None

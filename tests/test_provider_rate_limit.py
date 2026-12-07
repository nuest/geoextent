"""Offline tests for HTTP 429 handling in the shared provider request code."""

import http.server
import io
import threading
import time
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone
from unittest import mock

import pytest
import requests

import geoextent.lib.content_providers.providers as providers
from geoextent.lib.content_providers.providers import (
    DEFAULT_RATE_LIMIT_MAX_WAIT,
    DoiProvider,
    RateLimitError,
)


class _Provider(DoiProvider):
    def validate_provider(self, reference):
        return False

    def download(self, *args, **kwargs):
        pass


def _response(status=200, headers=None, url="https://api.example.org/data"):
    r = requests.Response()
    r.status_code = status
    r.url = url
    r._content = b"{}"
    r.raw = io.BytesIO(b"")  # real responses always have a raw stream
    for key, value in (headers or {}).items():
        r.headers[key] = str(value)
    return r


def _provider(*responses):
    """Provider whose session returns the given responses in order."""
    provider = _Provider()
    provider.session = mock.Mock()
    provider.session.get.side_effect = list(responses)
    return provider


@pytest.fixture
def sleeps():
    """Record sleeps requested by the provider code instead of waiting."""
    recorded = []
    with mock.patch.object(providers.time, "sleep", recorded.append):
        yield recorded


def test_default_maximum_wait_is_60_seconds():
    assert DEFAULT_RATE_LIMIT_MAX_WAIT == 60
    assert _Provider().rate_limit_max_wait == 60


# --- how long does the server ask us to wait? -------------------------------


@pytest.mark.parametrize(
    "headers,expected",
    [
        ({"Retry-After": "7"}, 7),
        ({"Retry-After": "0"}, 1),  # never a busy loop
        ({}, 60),  # no information: historical default
        ({"Retry-After": "bogus"}, 60),
        # gitlab.com style: reset header without a remaining header (used to crash)
        ({"RateLimit-Reset": "{epoch+30}"}, 30),
        ({"X-RateLimit-Reset": "{epoch+12}", "X-RateLimit-Remaining": "0"}, 12),
        # reset given as a number of seconds
        ({"RateLimit-Reset": "45", "RateLimit-Remaining": "0"}, 45),
        # Retry-After wins over reset headers
        ({"Retry-After": "5", "RateLimit-Reset": "{epoch+500}"}, 5),
    ],
)
def test_wait_seconds_from_headers(headers, expected):
    now = int(time.time())
    headers = {
        k: v.format(
            **{"epoch+30": now + 30, "epoch+12": now + 12, "epoch+500": now + 500}
        )
        for k, v in headers.items()
    }
    wait = _Provider()._rate_limit_wait(_response(429, headers))
    assert wait == pytest.approx(expected, abs=1)


def test_wait_seconds_from_http_date():
    when = datetime.now(timezone.utc) + timedelta(seconds=20)
    wait = _Provider()._rate_limit_wait(
        _response(429, {"Retry-After": format_datetime(when, usegmt=True)})
    )
    assert wait == pytest.approx(20, abs=2)


def test_reset_in_the_past_waits_at_least_one_second():
    past = int(time.time()) - 100
    assert _Provider()._rate_limit_wait(_response(429, {"RateLimit-Reset": past})) == 1


# --- _request ---------------------------------------------------------------


def test_short_rate_limit_is_waited_out_and_retried(sleeps):
    provider = _provider(_response(429, {"Retry-After": 5}), _response(200))
    assert provider._request("https://api.example.org/data").status_code == 200
    assert sleeps == [5]
    assert provider.session.get.call_count == 2


def test_long_rate_limit_fails_immediately_with_clear_error(sleeps):
    provider = _provider(_response(429, {"Retry-After": 3226}))
    with pytest.raises(RateLimitError) as exc:
        provider._request("https://api.example.org/data")
    assert sleeps == []
    assert provider.session.get.call_count == 1
    message = str(exc.value)
    assert "api.example.org" in message
    assert "3226" in message
    assert "60" in message  # the limit that was exceeded
    assert exc.value.retry_after == 3226


def test_maximum_wait_can_be_raised_per_request(sleeps):
    provider = _provider(_response(429, {"Retry-After": 300}), _response(200))
    response = provider._request("https://api.example.org/data", max_wait=600)
    assert response.status_code == 200
    assert sleeps == [300]


def test_maximum_wait_can_be_lowered_per_request(sleeps):
    provider = _provider(_response(429, {"Retry-After": 30}))
    with pytest.raises(RateLimitError):
        provider._request("https://api.example.org/data", max_wait=10)
    assert sleeps == []


def test_maximum_wait_can_be_set_per_provider(sleeps):
    provider = _provider(_response(429, {"Retry-After": 30}), _response(200))
    provider.rate_limit_max_wait = 120
    assert provider._request("https://api.example.org/data").status_code == 200
    assert sleeps == [30]


def test_zero_maximum_wait_never_waits(sleeps):
    provider = _provider(_response(429, {"Retry-After": 1}))
    with pytest.raises(RateLimitError):
        provider._request("https://api.example.org/data", max_wait=0)
    assert sleeps == []


def test_maximum_wait_is_a_total_budget_per_request(sleeps):
    """Three 429s of 30 s each: two are waited out (60 s), the third would exceed it."""
    provider = _provider(*[_response(429, {"Retry-After": 30})] * 3)
    with pytest.raises(RateLimitError):
        provider._request("https://api.example.org/data")
    assert sleeps == [30, 30]
    assert provider.session.get.call_count == 3


def test_budget_is_per_request_not_per_provider(sleeps):
    provider = _provider(
        _response(429, {"Retry-After": 50}),
        _response(200),
        _response(429, {"Retry-After": 50}),
        _response(200),
    )
    assert provider._request("https://api.example.org/a").status_code == 200
    assert provider._request("https://api.example.org/b").status_code == 200
    assert sleeps == [50, 50]


def test_max_wait_is_not_passed_on_to_requests(sleeps):
    provider = _provider(_response(200))
    provider._request("https://api.example.org/data", max_wait=5, timeout=7)
    assert provider.session.get.call_args.kwargs == {"timeout": 7}


def test_other_http_errors_are_raised_unchanged(sleeps):
    provider = _provider(_response(404))
    with pytest.raises(requests.HTTPError):
        provider._request("https://api.example.org/data")
    assert sleeps == []


def test_rate_limit_error_is_a_request_exception():
    """So `except NETWORK_SKIP_EXCEPTIONS` in network tests also covers it."""
    assert issubclass(RateLimitError, requests.RequestException)
    assert not issubclass(RateLimitError, requests.HTTPError)


# --- proactive throttling (throttle=True) -----------------------------------


def test_throttle_pauses_one_second_between_requests(sleeps):
    provider = _provider(_response(200))
    provider._request("https://api.example.org/data", throttle=True)
    assert sleeps == [1]


def test_throttle_waits_for_reset_when_quota_is_used_up_but_capped(sleeps):
    reset = int(time.time()) + 5000
    ok = _response(200, {"X-RateLimit-Remaining": 0, "X-RateLimit-Reset": reset})
    provider = _provider(ok)
    provider._request("https://api.example.org/data", throttle=True)
    assert sleeps == [60]


# --- the real session ---------------------------------------------------------


def test_session_does_not_sleep_through_retry_after(monkeypatch):
    """urllib3 used to wait Retry-After up to 3 times (hours for gitlab.com)."""
    # The local test server must be reached directly, also when a proxy is set
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "127.0.0.1,localhost")
    hits = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(1)
            self.send_response(429)
            self.send_header("Retry-After", "30")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        start = time.time()
        response = _Provider().session.get(
            f"http://127.0.0.1:{server.server_address[1]}/"
        )
        elapsed = time.time() - start
    finally:
        server.shutdown()
    assert response.status_code == 429
    assert len(hits) == 1
    assert elapsed < 5


# --- downloads use the same bounded wait -------------------------------------


def _stream_response(body=b"hello", status=200, headers=None):
    import io

    r = _response(status, headers)
    r._content = False
    r.raw = io.BytesIO(body)
    return r


def test_download_waits_out_a_short_rate_limit(tmp_path, sleeps):
    provider = _provider(
        _stream_response(b"", 429, {"Retry-After": 4}), _stream_response(b"hello")
    )
    target = tmp_path / "file.bin"
    assert (
        provider._download_file_optimized("https://api.example.org/f", str(target)) == 5
    )
    assert target.read_bytes() == b"hello"
    assert sleeps == [4]
    assert provider.session.get.call_args.kwargs == {"stream": True}


def test_download_fails_fast_on_a_long_rate_limit(tmp_path, sleeps):
    provider = _provider(_stream_response(b"", 429, {"Retry-After": 3600}))
    target = tmp_path / "file.bin"
    with pytest.raises(RateLimitError):
        provider._download_file_optimized("https://api.example.org/f", str(target))
    assert sleeps == []
    assert not target.exists()


# --- non-raising helpers for call sites with their own status handling ------


def test_get_helper_returns_error_responses_without_raising(sleeps):
    provider = _provider(_response(404))
    assert provider._get("https://api.example.org/data", timeout=5).status_code == 404
    assert provider.session.get.call_args.kwargs == {"timeout": 5}
    assert sleeps == []


def test_get_helper_waits_out_a_short_rate_limit(sleeps):
    provider = _provider(_response(429, {"Retry-After": 3}), _response(200))
    assert provider._get("https://api.example.org/data").status_code == 200
    assert sleeps == [3]


def test_get_helper_fails_fast_on_a_long_rate_limit(sleeps):
    provider = _provider(_response(429, {"Retry-After": 900}))
    with pytest.raises(RateLimitError):
        provider._get("https://api.example.org/data")
    assert sleeps == []


def test_head_helper_uses_head_with_the_same_bounded_wait(sleeps):
    provider = _Provider()
    provider.session = mock.Mock()
    provider.session.head.side_effect = [
        _response(429, {"Retry-After": 2}),
        _response(200, {"Content-Length": 42}),
    ]
    response = provider._head("https://api.example.org/f", allow_redirects=True)
    assert response.headers["Content-Length"] == "42"
    assert sleeps == [2]
    assert provider.session.head.call_args.kwargs == {"allow_redirects": True}
    provider.session.get.assert_not_called()


def test_providers_make_no_direct_session_calls():
    """Every provider request goes through the bounded rate-limit wait."""
    import pathlib
    import re

    folder = pathlib.Path(providers.__file__).parent
    # GeoScienceWorld uses curl_cffi (browser impersonation), not requests
    pattern = re.compile(r"\b(session|requests)\.(get|head|post|request)\(")
    files = [*folder.rglob("*.py"), folder.parent / "external_metadata.py"]
    offenders = [
        f"{path.name}:{number}"
        for path in files
        if path.name != "providers.py"
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if pattern.search(line)
    ]
    assert offenders == []


def test_gitlab_instance_probe_waits_out_a_short_rate_limit(sleeps):
    from geoextent.lib.content_providers.GitLab import GitLab

    ok = _response(200)
    ok._content = b"[]"
    provider = GitLab()
    provider.session = mock.Mock()
    provider.session.get.side_effect = [_response(429, {"Retry-After": 5}), ok]
    assert provider._probe_gitlab_api("gitlab.example.org") is True
    assert sleeps == [5]


# --- module-level helper (code without a provider object) -------------------


def test_module_helper_waits_out_a_short_rate_limit(sleeps):
    session = mock.Mock()
    session.get.side_effect = [_response(429, {"Retry-After": 4}), _response(200)]
    response = providers.send_with_rate_limit(
        session, "get", "https://x.org/a", timeout=3
    )
    assert response.status_code == 200
    assert sleeps == [4]
    assert session.get.call_args.kwargs == {"timeout": 3}


def test_module_helper_fails_fast_on_a_long_rate_limit(sleeps):
    session = mock.Mock()
    session.get.side_effect = [_response(429, {"Retry-After": 999})]
    with pytest.raises(RateLimitError):
        providers.send_with_rate_limit(session, "get", "https://x.org/a")
    assert sleeps == []


def _datacite_ok():
    r = _response(200)
    r._content = b'{"data": {"attributes": {"titles": [{"title": "T"}]}}}'
    return r


def test_datacite_lookup_waits_out_a_short_rate_limit(sleeps):
    from geoextent.lib import external_metadata

    session = mock.Mock()
    session.get.side_effect = [_response(429, {"Retry-After": 2}), _datacite_ok()]
    with mock.patch.object(external_metadata, "_get_session", return_value=session):
        metadata = external_metadata.get_datacite_metadata("10.1234/abc")
    assert metadata["title"] == "T"
    assert sleeps == [2]


def test_datacite_lookup_gives_up_on_a_long_rate_limit(sleeps):
    from geoextent.lib import external_metadata

    session = mock.Mock()
    session.get.side_effect = [_response(429, {"Retry-After": 3600})]
    with mock.patch.object(external_metadata, "_get_session", return_value=session):
        assert external_metadata.get_datacite_metadata("10.1234/abc") is None
    assert sleeps == []


# --- header values a server could use to break the wait computation ---------


@pytest.mark.parametrize(
    "headers,expected",
    [
        ({"Retry-After": "nan"}, 60),
        ({"Retry-After": "inf"}, 60),
        ({"Retry-After": "-inf"}, 60),
        ({"RateLimit-Reset": "nan"}, 60),
        ({"X-RateLimit-Reset": "inf"}, 60),
        # a non-finite Retry-After falls through to a usable reset header
        ({"Retry-After": "nan", "RateLimit-Reset": "45"}, 45),
    ],
)
def test_non_finite_header_values_are_ignored(headers, expected):
    assert _Provider()._rate_limit_wait(_response(429, headers)) == expected


@pytest.mark.parametrize("retry_after", ["1e308", "99999999999"])
def test_absurd_wait_fails_with_rate_limit_error(retry_after, sleeps):
    provider = _provider(_response(429, {"Retry-After": retry_after}))
    with pytest.raises(RateLimitError) as exc:
        provider._request("https://api.example.org/data")
    assert sleeps == []
    assert "api.example.org" in str(exc.value)


def test_rate_limit_error_names_the_date_of_a_long_wait(sleeps):
    provider = _provider(_response(429, {"Retry-After": 3 * 86400}))
    with pytest.raises(RateLimitError) as exc:
        provider._request("https://api.example.org/data")
    day = (datetime.now(timezone.utc) + timedelta(days=3)).strftime("%Y-%m-%d")
    assert f"until {day} " in str(exc.value)


# --- failed streaming downloads give their connection back ------------------


def test_failed_streaming_download_closes_the_response(tmp_path, sleeps):
    failed = _stream_response(b"not found", 404)
    provider = _provider(failed)
    with pytest.raises(requests.HTTPError):
        provider._download_file_optimized(
            "https://api.example.org/f", str(tmp_path / "f.bin")
        )
    assert failed.raw.closed


def test_non_streaming_error_body_stays_readable(sleeps):
    """Callers inspect error bodies (e.g. Software Heritage token errors)."""
    failed = _response(403)
    failed._content = b'{"exception": "AuthenticationFailed"}'
    provider = _provider(failed)
    with pytest.raises(requests.HTTPError) as exc:
        provider._request("https://api.example.org/data")
    assert exc.value.response.json() == {"exception": "AuthenticationFailed"}


# --- DOIs are encoded into the DataCite URL ---------------------------------


@pytest.mark.parametrize(
    "doi,path",
    [
        ("10.1234/abc", "/dois/10.1234%2Fabc"),
        (
            "10.1234/../../providers?query=x#y",
            "/dois/10.1234%2F..%2F..%2Fproviders%3Fquery%3Dx%23y",
        ),
    ],
)
def test_datacite_url_encodes_the_doi(doi, path, sleeps):
    from geoextent.lib import external_metadata

    session = mock.Mock()
    session.get.side_effect = [_datacite_ok()]
    with mock.patch.object(external_metadata, "_get_session", return_value=session):
        external_metadata.get_datacite_metadata(doi)
    url = session.get.call_args.args[0]
    assert url == "https://api.datacite.org" + path
    assert requests.Request("GET", url).prepare().path_url == path

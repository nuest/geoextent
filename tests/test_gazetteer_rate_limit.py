"""geoextent sends at most one request per second to public Nominatim (#164).

The clock is a fake, so nothing here waits for real.
"""

import socket
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from geopy.adapters import RequestsAdapter
from urllib3 import HTTPResponse

from geoextent.lib import gazetteer

REQUEST_SECONDS = 0.3


class FakeClock:
    """Stands in for the ``time`` module; sleeping only moves the clock."""

    def __init__(self):
        self.now = 1000.0
        self._lock = threading.Lock()

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        with self._lock:
            self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(gazetteer, "time", clock)
    monkeypatch.setattr(gazetteer, "_NOMINATIM_LIMIT", gazetteer._RequestLimit(1))
    for name in ("NOMINATIM_DOMAIN", "NOMINATIM_USER_AGENT", "PHOTON_DOMAIN"):
        monkeypatch.delenv(name, raising=False)
    return clock


@pytest.fixture
def requests_sent(clock, monkeypatch):
    """Answer every request with "no match"; list its (start, end, URL)."""
    sent = []

    def get_json(self, url, *, timeout, headers):
        start = clock.monotonic()
        clock.sleep(REQUEST_SECONDS)
        sent.append((start, clock.monotonic(), url))
        return []

    monkeypatch.setattr(RequestsAdapter, "get_json", get_json)
    return sent


def pauses(sent):
    """Seconds between the end of each request and the start of the next."""
    sent = sorted(sent)
    return [after[0] - before[1] for before, after in zip(sent, sent[1:])]


def test_first_request_does_not_wait(clock, requests_sent):
    gazetteer.NominatimService().geocode("Berlin")
    assert requests_sent[0][0] == 1000


def test_two_requests_in_a_row_are_a_second_apart(requests_sent):
    service = gazetteer.NominatimService()
    service.geocode("Berlin")
    service.geocode("Paris")
    assert pauses(requests_sent) == pytest.approx([1])


def test_no_wait_when_the_last_request_is_long_ago(clock, requests_sent):
    service = gazetteer.NominatimService()
    service.geocode("Berlin")
    clock.sleep(5)
    service.geocode("Paris")
    assert pauses(requests_sent) == pytest.approx([5])


def test_threads_and_instances_share_the_limit(requests_sent):
    ready = threading.Barrier(8)

    def request(name):
        service = gazetteer.NominatimService()
        ready.wait(timeout=10)
        service.geocode(name)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(request, [f"Place {i}" for i in range(8)]))

    assert len(requests_sent) == 8
    assert pauses(requests_sent) == pytest.approx([1] * 7)


def test_forward_and_reverse_requests_share_the_limit(requests_sent):
    gazetteer.forward_geocode_names(["Berlin", "Paris"], service_name="nominatim")
    gazetteer.get_placename_for_geometry(bbox=[7, 51, 8, 52], service_name="nominatim")
    paths = [url.split("?")[0].rsplit("/", 1)[1] for _, _, url in requests_sent]
    assert paths == ["search"] * 2 + ["reverse"] * 5
    assert pauses(requests_sent) == pytest.approx([1] * 6)


def test_cached_names_do_not_wait(clock, requests_sent):
    cache = {}
    names = ["Berlin", "berlin", "Berlin "]
    gazetteer.forward_geocode_names(names, service_name="nominatim", cache=cache)
    finished = clock.monotonic()
    gazetteer.forward_geocode_names(names, service_name="nominatim", cache=cache)
    assert len(requests_sent) == 1
    assert clock.monotonic() == finished


def test_name_in_several_files_is_requested_once(requests_sent):
    all_missed = threading.Barrier(8)
    thread = threading.local()

    class Cache(dict):
        """Lets no thread go on before all have looked for the name in vain."""

        def __contains__(self, key):
            found = super().__contains__(key)
            if not hasattr(thread, "looked"):
                thread.looked = True
                all_missed.wait(timeout=10)
            return found

    cache = Cache()

    def read_file(_):
        return gazetteer.forward_geocode_names(["Berlin"], "nominatim", cache=cache)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(read_file, range(8)))

    assert results == [[("Berlin", None, [])]] * 8
    assert len(requests_sent) == 1


def test_failed_request_does_not_block_the_next(requests_sent, monkeypatch):
    answer = RequestsAdapter.get_json

    def fail(self, url, *, timeout, headers):
        answer(self, url, timeout=timeout, headers=headers)
        raise RuntimeError("no answer")

    service = gazetteer.NominatimService()
    with monkeypatch.context() as failing:
        failing.setattr(RequestsAdapter, "get_json", fail)
        assert service.geocode("Berlin") == []
        assert service.reverse_geocode(52, 13) is None
    service.geocode("Paris")
    assert pauses(requests_sent) == pytest.approx([1, 1])


def test_retries_of_a_failed_request_are_a_second_apart(clock, monkeypatch):
    tries = []

    def no_connection(*args, **kwargs):
        tries.append(clock.monotonic())
        raise OSError("no connection")

    monkeypatch.setattr(socket, "getaddrinfo", no_connection)
    service = gazetteer.NominatimService()
    assert service.geocode("Berlin") == []
    assert service.geocode("Paris") == []
    assert tries == [1000 + i for i in range(6)]


def test_wait_asked_for_by_the_server_is_logged(clock, monkeypatch, caplog):
    monkeypatch.setattr("urllib3.util.retry.time", clock)
    answer = HTTPResponse(status=429, headers={"Retry-After": "60"})
    gazetteer._PausingRetry(2).sleep(answer)
    assert clock.monotonic() == 1061
    assert "asks to wait 60 seconds" in caplog.text


@pytest.mark.parametrize(
    "domain",
    [
        "",
        "nominatim.openstreetmap.org",
        "Nominatim.OpenStreetMap.org",
        "nominatim.openstreetmap.org/",
        "nominatim.openstreetmap.org.",
        "nominatim.openstreetmap.org:443",
        "https://nominatim.openstreetmap.org",
        "HTTP://NOMINATIM.openstreetmap.org/",
        " nominatim.openstreetmap.org ",
        "nominatim.osm.org",
    ],
)
def test_public_server_is_recognised(domain, requests_sent, monkeypatch):
    monkeypatch.setenv("NOMINATIM_DOMAIN", domain)
    service = gazetteer.NominatimService()
    service.geocode("Berlin")
    service.geocode("Paris")
    assert pauses(requests_sent) == pytest.approx([1])
    for _, _, url in requests_sent:
        assert url.startswith("https://nominatim.openstreetmap.org/search?")


@pytest.mark.parametrize(
    "domain, url_start",
    [
        ("nominatim.example.org", "https://nominatim.example.org/search?"),
        ("http://localhost:8080/", "http://localhost:8080/search?"),
        ("example.org/nominatim", "https://example.org/nominatim/search?"),
        (
            "nominatim.openstreetmap.org.example.org",
            "https://nominatim.openstreetmap.org.example.org/search?",
        ),
    ],
)
def test_own_server_has_no_limit(domain, url_start, requests_sent, monkeypatch):
    monkeypatch.setenv("NOMINATIM_DOMAIN", domain)
    service = gazetteer.NominatimService()
    service.geocode("Berlin")
    service.geocode("Paris")
    service.reverse_geocode(52, 13)
    assert pauses(requests_sent) == [0, 0]
    assert requests_sent[0][2].startswith(url_start)


def test_warning_names_the_own_server_without_login(clock, monkeypatch, caplog):
    def fail(self, url, *, timeout, headers):
        raise RuntimeError("no answer")

    monkeypatch.setattr(RequestsAdapter, "get_json", fail)
    monkeypatch.setenv("NOMINATIM_DOMAIN", "https://user:secret@example.org:8080")
    service = gazetteer.NominatimService()
    service.geocode("Berlin")
    service.reverse_geocode(52, 13)
    assert caplog.text.count("via example.org:8080") == 2
    assert "secret" not in caplog.text


def test_other_gazetteers_have_no_limit(requests_sent, monkeypatch):
    monkeypatch.setenv("GEONAMES_USERNAME", "test")
    for service in (gazetteer.PhotonService(), gazetteer.GeoNamesService()):
        service.geocode("Berlin")
        service.geocode("Paris")
    assert pauses(requests_sent) == [0, 0, 0]


@pytest.mark.parametrize("provider", ["nominatim", "geonames", "photon"])
def test_outage_stops_requests_but_keeps_cached_hits(
    provider, clock, monkeypatch, caplog
):
    monkeypatch.setenv("GEONAMES_USERNAME", "test")
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        raise gazetteer.GeocoderTimedOut("offline")

    monkeypatch.setattr(RequestsAdapter, "get_json", fail)
    hit = {"name": "Berlin"}
    cache = {(provider, "berlin"): [hit]}
    names = ["A", "B", "C", "D", "Berlin"]
    result = gazetteer.forward_geocode_names(names, provider, cache=cache)
    assert len(calls) == 3
    assert [row[0] for row in result] == names
    assert [row[2].status for row in result[:-1]] == [
        "failed",
        "failed",
        "failed",
        "skipped",
    ]
    assert result[-1][1] == hit
    assert caplog.text.count("consecutive failures") == 1
    assert list(cache) == [(provider, "berlin")]
    gazetteer.forward_geocode_names(["A"], provider, cache=cache)
    assert len(calls) == 4


def test_real_miss_resets_failures_and_is_cached(clock, monkeypatch):
    calls = []

    def answer(*args, **kwargs):
        calls.append(1)
        if len(calls) == 3:
            return []
        raise gazetteer.GeocoderTimedOut("offline")

    monkeypatch.setattr(RequestsAdapter, "get_json", answer)
    cache = {}
    gazetteer.forward_geocode_names(
        ["A", "B", "C", "D", "E", "C"], "nominatim", cache=cache
    )
    assert len(calls) == 5
    assert cache == {("nominatim", "c"): []}


def test_long_retry_after_does_not_block_or_retry_early(clock, monkeypatch):
    monkeypatch.setattr("urllib3.util.retry.time", clock)
    answer = HTTPResponse(status=429, headers={"Retry-After": "3600"})
    with pytest.raises(gazetteer.GeocoderServiceError):
        gazetteer._PausingRetry(2).sleep(answer)
    assert clock.monotonic() == 1000
    with pytest.raises(gazetteer.GeocoderServiceError):
        with gazetteer._NOMINATIM_LIMIT.request():
            pytest.fail("request sent during Retry-After")
    clock.sleep(3600)
    with gazetteer._NOMINATIM_LIMIT.request():
        assert clock.monotonic() == 4600

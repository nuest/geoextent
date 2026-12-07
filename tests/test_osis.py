"""Offline tests for the GEOMAR OSIS provider (osis.geomar.de, issue #126).

The responses mimic the service's answers seen on 2026-12-08 (shortened).
Network tests are in ``test_api_osis.py``.
"""

import json
import logging
from unittest import mock

import pytest
import requests

import geoextent.lib.extent as geoextent
from geoextent.lib.content_providers.OSIS import OSIS

_APP = "https://osis.geomar.de/app/expeditions"
_API = "https://osis.geomar.de/api/v1/expeditions"


# --- identifiers --------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        f"{_APP}/341032",
        f"{_APP}/341032/",
        f"{_API}/341032",
        f"{_API}/341032/events",
        "http://osis.geomar.de/app/expeditions/341032",
    ],
)
def test_expedition_urls_are_accepted(url):
    provider = OSIS()
    assert provider.validate_provider(url)
    assert provider.expedition_id == "341032"


@pytest.mark.parametrize(
    "reference",
    [
        "341032",  # bare ids would send arbitrary numbers to OSIS
        f"{_APP}/SO255",
        f"{_APP}",
        "https://osis.geomar.de/app/",
        f"{_API}/341032/legs",
        "https://example.org/app/expeditions/341032",
        "https://maps.geomar.de/mapgen_ds/expeditions/SO255",
        "",
    ],
)
def test_other_references_are_rejected(reference):
    assert not OSIS().validate_provider(reference)


def test_validation_makes_no_network_request():
    provider = OSIS()
    with mock.patch.object(provider, "_send_with_rate_limit") as send:
        provider.validate_provider(f"{_APP}/341032")
    send.assert_not_called()


# --- extraction ----------------------------------------------------------------

_EXPEDITION = {
    "id": 341032,
    "name": "SO255",
    "optional_label": None,
    "research_area": "Colville Ridge, Havre Trough, Kermadec Ridge",
    "planned_area_geojson": None,
    "openaccess": True,
}


def _event(lon, lat, time):
    return {"longitude": lon, "latitude": lat, "time": time, "openaccess": True}


_EVENTS = [
    _event("10.5", "54.2", "2021-05-27 15:24"),
    _event("19.25", "55.75", "2021-05-14 07:47"),
    _event("10.5", "54.2", "2021-05-20 12:00"),  # duplicate position
    _event("190.0", "55.0", "2021-05-21 08:00"),  # normalised to -170
    _event(None, "55.0", "not a time"),  # skipped
    _event("12.0", "95.0", ""),  # invalid latitude, skipped
]


def _response(body, status=200):
    r = requests.Response()
    r.status_code = status
    r.headers["Content-Type"] = "application/json"
    r._content = json.dumps(body).encode()
    return r


def _provider(expedition=_EXPEDITION, events=_EVENTS, expedition_status=200):
    provider = OSIS()
    assert provider.validate_provider(f"{_APP}/341032")
    requested = []

    def fake_get(url, **kwargs):
        requested.append(url)
        if url.endswith("/events"):
            return _response(events)
        if expedition_status == 404:
            return _response(
                {"message": "A leg with id 341032 does not exist in OSIS"}, 404
            )
        return _response(expedition, expedition_status)

    provider._get = fake_get
    provider.requested = requested
    return provider


def _feature(provider, tmp_path):
    provider.download(str(tmp_path))
    files = list(tmp_path.rglob("*.geojson"))
    return json.loads(files[0].read_text())["features"][0] if files else None


def test_event_positions_and_times(tmp_path):
    provider = _provider()
    feature = _feature(provider, tmp_path)
    assert feature["geometry"]["type"] == "MultiPoint"
    assert feature["geometry"]["coordinates"] == [
        [10.5, 54.2],
        [19.25, 55.75],
        [-170.0, 55.0],
    ]
    props = feature["properties"]
    assert (props["start_time"], props["end_time"]) == ("2021-05-14", "2021-05-27")
    assert props["name"] == "SO255"
    assert props["event_count"] == 6
    assert provider.requested == [f"{_API}/341032", f"{_API}/341032/events"]


def test_expedition_without_events_writes_no_file(tmp_path, caplog):
    # Set the level explicitly: CLI tests in the same worker may leave the
    # geoextent logger at CRITICAL
    with caplog.at_level(logging.WARNING, logger="geoextent"):
        assert _feature(_provider(events=[]), tmp_path) is None
    assert "has no events" in caplog.text


def test_unknown_expedition_reports_the_service_message(tmp_path, caplog):
    provider = _provider(expedition_status=404)
    with caplog.at_level(logging.WARNING, logger="geoextent"):
        assert _feature(provider, tmp_path) is None
    assert "does not exist in OSIS" in caplog.text
    assert provider.requested == [f"{_API}/341032"]


def test_other_http_errors_are_raised(tmp_path):
    with pytest.raises(requests.HTTPError):
        _provider(expedition_status=500).download(str(tmp_path))


def test_extent_from_the_written_file(tmp_path):
    """The written GeoJSON yields bbox and tbox through the normal file handlers."""
    events = [e for e in _EVENTS if e["longitude"] != "190.0"]
    provider = _provider(events=events)
    out = provider.download(str(tmp_path))
    result = geoextent.from_directory(out, bbox=True, tbox=True)
    assert result["envelope"] == pytest.approx([54.2, 10.5, 55.75, 19.25])
    assert result["tbox"] == ["2021-05-14", "2021-05-27"]

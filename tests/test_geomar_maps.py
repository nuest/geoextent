"""Offline tests for the GEOMAR Maps provider (maps.geomar.de, issue #125).

The responses mimic the service's answers seen on 2026-12-07 (shortened).
Network tests are in ``test_api_geomar_maps.py``.
"""

import json
from unittest import mock

import pytest
import requests

import geoextent.lib.extent as geoextent
from geoextent.lib.content_providers.GEOMARMaps import (
    GEOMARMaps,
    _encode_label,
    _normalise_lon,
)

_BASE = "https://maps.geomar.de/mapgen_ds"


# --- identifiers --------------------------------------------------------------


@pytest.mark.parametrize(
    "url,leg",
    [
        (f"{_BASE}/expeditions/SO255", "SO255"),
        (f"{_BASE}/expeditions/SO255/", "SO255"),
        (f"{_BASE}/expeditions/SO255/researchArea", "SO255"),
        (f"{_BASE}/expeditions/SO255/webinfo", "SO255"),
        (f"{_BASE}/expeditions/SO255/track", "SO255"),
        (f"{_BASE}/expeditions/trackPostGis/SO255", "SO255"),
        (f"{_BASE}/expeditions/AL328%252F1/researchArea", "AL328/1"),
        (f"{_BASE}/expeditions/AL328%2F1", "AL328/1"),
        (f"{_BASE}/expeditions/trackPostGis/AL328%252F1", "AL328/1"),
        (f"{_BASE}/expeditions/AL328/1", "AL328/1"),
        ("http://maps.geomar.de/mapgen_ds-0.1/expeditions/M105", "M105"),
    ],
)
def test_expedition_urls_are_accepted(url, leg):
    provider = GEOMARMaps()
    assert provider.validate_provider(url)
    assert provider.leg == leg


@pytest.mark.parametrize(
    "reference",
    [
        "SO255",  # bare labels collide with OSF ids
        "AL328/1",
        "https://maps.geomar.de/maps_docu/",
        f"{_BASE}/expeditions",
        f"{_BASE}/tracks/list",
        "https://example.org/mapgen_ds/expeditions/SO255",
        "ftp://maps.geomar.de/mapgen_ds/expeditions/SO255",
        "",
    ],
)
def test_other_references_are_rejected(reference):
    assert not GEOMARMaps().validate_provider(reference)


def test_validation_makes_no_network_request():
    provider = GEOMARMaps()
    with mock.patch.object(provider, "_send_with_rate_limit") as send:
        provider.validate_provider(f"{_BASE}/expeditions/SO255")
        provider.validate_provider("SO255")
    send.assert_not_called()


def test_labels_are_encoded_twice():
    assert _encode_label("SO255") == "SO255"
    assert _encode_label("AL328/1") == "AL328%252F1"
    assert _encode_label("AL660 - cancelled") == "AL660%2520-%2520cancelled"


@pytest.mark.parametrize(
    "lon,expected",
    [
        (183.861666667, -176.138333333),
        (180, 180),
        (-180, -180),
        (12.5, 12.5),
        (-190, 170),
        (540, -180),
    ],
)
def test_longitudes_are_normalised(lon, expected):
    assert _normalise_lon(lon) == pytest.approx(expected)


# --- extraction ----------------------------------------------------------------

_TRACK = {
    "type": "Feature",
    "geometry": {
        "type": "LineString",
        "coordinates": [[178.5, -30.0], [181.5, -31.0], [183.0, -29.5]],
    },
    "properties": {"leg_label": "SO255", "webinfo_id": 341934},
}
_RESEARCH_AREA = {
    "type": "Feature",
    "geometry": {
        "type": "Polygon",
        "coordinates": [[[10, 54], [10, 55], [11, 55], [11, 54], [10, 54]]],
    },
    "properties": {
        "leg_label": "SO255",
        "start_date": "2017-03-04T21:28:38",
        "end_date": "2017-04-08T22:49:07",
    },
}
_WEBINFO = {
    "id": 341934,
    "name": "SO255",
    "departure": "1488412800",  # 2017-03-02
    "arrival": "1492128000",  # 2017-04-14
    "platform_name": "SONNE",
    "chief_scientist": "Kaj Hoernle",
}
_HTML_ERROR = "<!doctype html><html><head><title>Error</title></head></html>"


def _response(body, status=200, content_type="application/json"):
    r = requests.Response()
    r.status_code = status
    r.headers["Content-Type"] = content_type
    r._content = (body if isinstance(body, str) else json.dumps(body)).encode()
    return r


def _provider(track=_TRACK, research_area=_RESEARCH_AREA, webinfo=_WEBINFO):
    provider = GEOMARMaps()
    assert provider.validate_provider(f"{_BASE}/expeditions/SO255")
    answers = {"trackPostGis": track, "researchArea": research_area, "webinfo": webinfo}
    requested = []

    def fake_get(url, **kwargs):
        requested.append(url)
        for key, body in answers.items():
            if key in url:
                if body is _HTML_ERROR:
                    return _response(body, content_type="text/html")
                return _response(body)
        return _response("not found", status=404, content_type="text/plain")

    provider._get = fake_get
    provider.requested = requested
    return provider


def _feature(provider, tmp_path):
    out = provider.download(str(tmp_path))
    files = list((tmp_path).rglob("*.geojson"))
    if not files:
        return out, None
    data = json.loads(files[0].read_text())
    return out, data["features"][0]


def test_track_and_research_area_dates_are_used(tmp_path):
    provider = _provider()
    _, feature = _feature(provider, tmp_path)
    assert feature["geometry"]["type"] == "LineString"
    assert [c[0] for c in feature["geometry"]["coordinates"]] == pytest.approx(
        [178.5, -178.5, -177.0]
    )
    props = feature["properties"]
    assert (props["start_time"], props["end_time"]) == ("2017-03-04", "2017-04-08")
    assert props["geometry_source"] == "track"
    assert props["platform_name"] == "SONNE"
    assert f"{_BASE}/expeditions/trackPostGis/SO255" in provider.requested


def test_slash_labels_are_requested_double_encoded(tmp_path):
    provider = _provider()
    provider.leg = "AL328/1"
    provider.download(str(tmp_path))
    assert f"{_BASE}/expeditions/trackPostGis/AL328%252F1" in provider.requested
    assert f"{_BASE}/expeditions/AL328%252F1/researchArea" in provider.requested
    assert list(tmp_path.glob("geomar_maps_AL328_1/*.geojson"))


def test_research_area_is_the_spatial_fallback(tmp_path):
    _, feature = _feature(_provider(track=_HTML_ERROR), tmp_path)
    assert feature["geometry"]["type"] == "Polygon"
    assert feature["properties"]["geometry_source"] == "researchArea"


def test_webinfo_dates_are_the_temporal_fallback(tmp_path):
    area = {**_RESEARCH_AREA, "properties": {"start_date": None, "end_date": None}}
    _, feature = _feature(_provider(research_area=area), tmp_path)
    props = feature["properties"]
    assert (props["start_time"], props["end_time"]) == ("2017-03-02", "2017-04-14")


def test_webinfo_null_is_handled(tmp_path):
    _, feature = _feature(_provider(webinfo=None), tmp_path)
    assert feature["properties"]["start_time"] == "2017-03-04"
    assert "platform_name" not in feature["properties"]


def test_unknown_leg_writes_no_file(tmp_path):
    unknown_area = {
        "type": "Feature",
        "geometry": None,
        "properties": {"start_date": None, "end_date": None},
    }
    out, feature = _feature(
        _provider(track=_HTML_ERROR, research_area=unknown_area, webinfo=None),
        tmp_path,
    )
    assert feature is None
    assert out.startswith(str(tmp_path))


def test_extent_from_the_written_file(tmp_path):
    """The written GeoJSON yields bbox and tbox through the normal file handlers."""
    provider = _provider(
        track={
            "type": "Feature",
            "geometry": {
                "type": "LineString",
                "coordinates": [[6.08, 53.45], [8.0, 54.2], [10.18, 55.11]],
            },
        }
    )
    out = provider.download(str(tmp_path))
    result = geoextent.from_directory(out, bbox=True, tbox=True)
    assert result["envelope"] == pytest.approx([53.45, 6.08, 55.11, 10.18])
    assert result["tbox"] == ["2017-03-04", "2017-04-08"]

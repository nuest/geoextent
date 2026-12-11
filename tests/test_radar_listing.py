"""Offline tests: RADAR lists files from the landing page and the public
folder listing instead of the 403ing /radar-backend/archives/{id} (#141)."""

import copy
import json
import os
from unittest import mock

import pytest
import requests

from geoextent.lib.content_providers.providers import DoiProvider
from geoextent.lib.content_providers.RADAR import RADAR
from geoextent.lib.exceptions import AccessRefusedError

DOI = "10.35097/tvn5vujqfvf99f32"
DATA = os.path.join(os.path.dirname(__file__), "testdata", "radar")


def _read(name):
    with open(os.path.join(DATA, name), encoding="utf-8") as f:
        return f.read()


LANDING = _read("landing_tvn5vujqfvf99f32.html")
FOLDER = json.loads(_read("getFolderContent_tvn5vujqfvf99f32.json"))


def _response(url, text="", status=200, payload=None):
    r = requests.Response()
    r.status_code = status
    r.url = url
    r._content = (json.dumps(payload) if payload is not None else text).encode()
    return r


def _fake_request(landing=LANDING, folders=None, landing_status=200):
    """A replacement for DoiProvider._request serving landing page and listing."""
    folders = folders if folders is not None else {"tvn5vujqfvf99f32": FOLDER}
    calls = []

    def fake(self, url, **kwargs):
        calls.append((url, kwargs))
        if "/ajax/getFolderContent" in url:
            folder_id = kwargs["params"]["folderId"]
            body = folders[folder_id]
            start = int(kwargs["params"].get("start", 0))
            length = int(kwargs["params"].get("length", 25))
            page = dict(body, data=body["data"][start : start + length])
            return _response(url, payload=page)
        return _response(url, text=landing, status=landing_status)

    return fake, calls


def _provider():
    provider = RADAR()
    provider.validate_provider(DOI)
    return provider


def test_files_and_version_come_from_landing_page_and_folder_listing():
    fake, calls = _fake_request()
    with mock.patch.object(DoiProvider, "_request", fake):
        files, version = _provider()._get_file_metadata()
    assert version == "1"
    # Sizes are the per-file binary sizes: the repeated `children` list of each
    # row must not be summed up once per row.
    assert files == [
        {"name": "prediction_parking_pv_hesse.gpkg", "size": 4096000},
        {"name": "prediction_parking_pv_hesse.qml", "size": 27002},
    ]
    assert not any("/radar-backend/archives/tvn5vujqfvf99f32?" in c[0] for c in calls)
    assert not any(
        c[0].endswith("/radar-backend/archives/tvn5vujqfvf99f32") for c in calls
    )


def test_listing_request_carries_the_datatables_parameters():
    """The server answers HTTP 400 without the DataTables column parameters."""
    fake, calls = _fake_request()
    with mock.patch.object(DoiProvider, "_request", fake):
        _provider()._get_file_metadata()
    params = [c[1]["params"] for c in calls if "/ajax/getFolderContent" in c[0]][0]
    assert params["folderId"] == "tvn5vujqfvf99f32"
    assert params["columns[0][data]"] == "titleName"
    assert params["order[0][column]"] == "0" and params["order[0][dir]"] == "asc"
    assert "start" in params and "length" in params and "draw" in params


def test_subfolders_are_listed_with_their_path():
    root = copy.deepcopy(FOLDER)
    root["data"] = [
        {"id": "subfolder1", "contentType": "folder", "titleName": "maps", "size": ""},
        root["data"][1],
    ]
    root["recordsTotal"] = root["recordsFiltered"] = 2
    sub = copy.deepcopy(FOLDER)
    sub["data"] = [FOLDER["data"][0]]
    sub["recordsTotal"] = sub["recordsFiltered"] = 1
    fake, _ = _fake_request(folders={"tvn5vujqfvf99f32": root, "subfolder1": sub})
    with mock.patch.object(DoiProvider, "_request", fake):
        files, _ = _provider()._get_file_metadata()
    assert {"name": "maps/prediction_parking_pv_hesse.gpkg", "size": 4096000} in files
    assert {"name": "prediction_parking_pv_hesse.qml", "size": 27002} in files


def test_listing_is_paged_until_all_records_are_read():
    rows = []
    for i in range(130):
        row = copy.deepcopy(FOLDER["data"][1])
        row["id"] = f"file{i}"
        row["titleName"] = f"f{i}.csv"
        row["children"] = [{"id": f"file{i}", "binary": {"size": i + 1}}]
        rows.append(row)
    big = dict(FOLDER, data=rows, recordsTotal=130, recordsFiltered=130)
    fake, calls = _fake_request(folders={"tvn5vujqfvf99f32": big})
    with mock.patch.object(DoiProvider, "_request", fake):
        files, _ = _provider()._get_file_metadata()
    assert len(files) == 130
    assert files[129] == {"name": "f129.csv", "size": 130}
    assert sum("/ajax/getFolderContent" in c[0] for c in calls) >= 2


def test_landing_page_without_download_node_gives_no_version():
    fake, _ = _fake_request(landing="<html><body>no json-ld</body></html>")
    with mock.patch.object(DoiProvider, "_request", fake):
        files, version = _provider()._get_file_metadata()
    assert version is None
    assert len(files) == 2


@pytest.mark.parametrize("status", [401, 403])
def test_refused_landing_page_raises_access_refused(status):
    fake, _ = _fake_request(landing_status=status)
    with mock.patch.object(DoiProvider, "_request", fake):
        with pytest.raises(AccessRefusedError) as exc:
            _provider()._get_file_metadata()
    assert exc.value.status_code == status


def test_refused_folder_listing_raises_access_refused():
    def fake(self, url, **kwargs):
        if "/ajax/getFolderContent" in url:
            return _response(url, text="Forbidden", status=403)
        return _response(url, text=LANDING)

    with mock.patch.object(DoiProvider, "_request", fake):
        with pytest.raises(AccessRefusedError):
            _provider()._get_file_metadata()


def test_download_uses_the_version_from_the_landing_page(tmp_path):
    fake, _ = _fake_request()
    seen = {}

    def fake_download(self, url, path, **kwargs):
        seen["url"] = url
        with open(path, "wb") as f:
            f.write(b"")

    with mock.patch.object(DoiProvider, "_request", fake):
        with mock.patch.object(RADAR, "_download_file_optimized", fake_download):
            _provider().download(str(tmp_path))
    assert seen["url"] == (
        "https://www.radar-service.eu/radar-backend/archives/"
        "tvn5vujqfvf99f32/versions/1/content"
    )


def test_download_stops_when_the_archive_exceeds_the_size_limit(tmp_path):
    """The summed file sizes of the listing are checked against the limit."""
    fake, _ = _fake_request()
    with mock.patch.object(DoiProvider, "_request", fake):
        with mock.patch.object(RADAR, "_download_file_optimized") as dl:
            _provider().download(str(tmp_path), max_size_bytes=1000)
    dl.assert_not_called()

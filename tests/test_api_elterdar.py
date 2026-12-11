"""Tests for the eLTER Digital Asset Register (DAR) provider (nuest/geoextent#146).

The DAR (https://dar.elter-ri.eu/) catalogues eLTER datasets: its own
``datasets`` (DOI prefix 10.71900) and ``external-datasets`` that describe
data held elsewhere. Extents come from ``geoLocations`` (points, bounding
boxes) and ``temporalCoverages``.
"""

import pytest

import geoextent.lib.extent as geoextent
from geoextent.lib.content_providers.ELTERDAR import ELTERDAR
from conftest import NETWORK_SKIP_EXCEPTIONS

# Trimmed copies of DAR records (2026-12-10)
NATIVE_RECORD = {
    "id": "3a22g-vn835",
    "pids": {"doi": {"identifier": "10.71900/n7gp-1794", "provider": "datacite"}},
    "metadata": {
        "titles": [{"titleText": "Lago Maggiore SOBIO"}],
        "geoLocations": [
            {
                "geographicDescription": "Ghiffa sampling station in lago Maggiore",
                "point": {"latitude": 45.9547, "longitude": 8.63403},
            }
        ],
        "temporalCoverages": [{"startDate": "1988-01-01", "endDate": "2023-12-31"}],
    },
}

EXTERNAL_RECORD = {
    "id": "ab96a-fyv60",
    "pids": {"doi": {"identifier": "NotDefined", "provider": "datacite"}},
    "metadata": {
        "titles": [{"titleText": "Braila Islands"}],
        "geoLocations": [
            {
                "geographicDescription": "Braila Islands - Romania",
                "point": {
                    "latitude": 44.89220520085259,
                    "longitude": 28.020175425420287,
                },
            },
            {
                "geographicDescription": "Braila Islands - Romania",
                "boundingBox": {
                    "eastBoundLongitude": 28.39641117314238,
                    "northBoundLatitude": 45.151989314298525,
                    "southBoundLatitude": 44.63242108740665,
                    "westBoundLongitude": 27.643939677698196,
                },
            },
        ],
        "temporalCoverages": [
            {"startDate": "2020-01-01", "endDate": "2020-12-31"},
            {"startDate": "2018-06-01", "endDate": "2019-01-31"},
        ],
    },
}


class TestELTERDARValidation:
    @pytest.mark.parametrize(
        "url, record_type, record_id",
        [
            ("https://dar.elter-ri.eu/datasets/3a22g-vn835", "datasets", "3a22g-vn835"),
            (
                "https://dar.elter-ri.eu/api/datasets/3a22g-vn835",
                "datasets",
                "3a22g-vn835",
            ),
            (
                "https://dar.elter-ri.eu/external-datasets/ab96a-fyv60",
                "external-datasets",
                "ab96a-fyv60",
            ),
            (
                "https://dar.elter-ri.eu/api/external-datasets/ab96a-fyv60/",
                "external-datasets",
                "ab96a-fyv60",
            ),
        ],
    )
    def test_urls(self, url, record_type, record_id):
        provider = ELTERDAR()
        assert provider.validate_provider(url) is True
        assert provider.record_type == record_type
        assert provider.record_id == record_id

    @pytest.mark.parametrize(
        "doi", ["10.71900/n7gp-1794", "https://doi.org/10.71900/n7gp-1794"]
    )
    def test_doi_validates_without_request(self, doi, monkeypatch):
        provider = ELTERDAR()

        def no_request(*args, **kwargs):
            raise AssertionError("unexpected request")

        monkeypatch.setattr(provider, "_get", no_request)
        assert provider.validate_provider(doi) is True
        assert provider.doi == "10.71900/n7gp-1794"

    @pytest.mark.parametrize(
        "reference",
        [
            "https://dar.elter-ri.eu/",
            "https://dar.elter-ri.eu/search?q=soil",
            "https://deims.org/8eda49e9-1f4e-4f3e-b58e-e0bb25dc32a6",
            "10.5281/zenodo.820562",
            "3a22g-vn835",
        ],
    )
    def test_invalid(self, reference):
        assert ELTERDAR().validate_provider(reference) is False

    def test_supports_metadata_extraction(self):
        assert ELTERDAR().supports_metadata_extraction is True


class TestELTERDARExtents:
    def test_temporal_merges_all_coverages(self):
        assert ELTERDAR()._extract_temporal(EXTERNAL_RECORD["metadata"]) == (
            "2018-06-01",
            "2020-12-31",
        )

    def test_temporal_missing(self):
        assert ELTERDAR()._extract_temporal({"temporalCoverages": None}) is None

    def test_geometries_point_and_box(self):
        geometries = ELTERDAR()._extract_geometries(EXTERNAL_RECORD["metadata"])
        assert [g["type"] for g in geometries] == ["Point", "Polygon"]
        assert geometries[0]["coordinates"] == [28.020175425420287, 44.89220520085259]
        ring = geometries[1]["coordinates"][0]
        assert ring[0] == [27.643939677698196, 44.63242108740665]
        assert ring[2] == [28.39641117314238, 45.151989314298525]

    def test_geometries_missing(self):
        assert ELTERDAR()._extract_geometries({"geoLocations": None}) == []

    def _extract(self, monkeypatch, url, record, **kwargs):
        monkeypatch.setattr(ELTERDAR, "_fetch_record", lambda self: record)
        monkeypatch.setattr(ELTERDAR, "_list_files", lambda self: [])
        return geoextent.from_remote(url, bbox=True, tbox=True, **kwargs)

    def test_extraction_external_dataset(self, monkeypatch):
        result = self._extract(
            monkeypatch,
            "https://dar.elter-ri.eu/external-datasets/ab96a-fyv60",
            EXTERNAL_RECORD,
        )
        assert result["envelope"] == pytest.approx(
            [
                44.63242108740665,
                27.643939677698196,
                45.151989314298525,
                28.39641117314238,
            ]
        )
        assert result["tbox"] == ["2018-06-01", "2020-12-31"]

    def test_extraction_point_dataset(self, monkeypatch):
        result = self._extract(
            monkeypatch,
            "https://dar.elter-ri.eu/datasets/3a22g-vn835",
            NATIVE_RECORD,
            download_data=False,
        )
        assert result["envelope"] == pytest.approx([45.9547, 8.63403, 45.9547, 8.63403])
        assert result["tbox"] == ["1988-01-01", "2023-12-31"]

    def test_record_without_extents(self, monkeypatch):
        empty = {"id": "x", "metadata": {"geoLocations": None}}
        result = self._extract(
            monkeypatch, "https://dar.elter-ri.eu/datasets/aaaaa-bbbbb", empty
        )
        assert "envelope" not in result
        assert "tbox" not in result


class TestELTERDARFollowReferences:
    """Which references of a record are followed to other providers."""

    def test_doi_alternate_identifiers(self):
        metadata = {
            "alternateIdentifiers": [
                {
                    "alternateID": "https://doi.org/10.23728/b2share.9752dbeeab904279a422d7fae4b31ae4",
                    "alternateIDType": "DOI",
                },
                {"alternateID": "10.23728/b2share.abc", "alternateIDType": "DOI"},
                {
                    "alternateID": "http://hdl.handle.net/11304/66509c64",
                    "alternateIDType": "Handle",
                },
                {"alternateID": "NotDefined", "alternateIDType": "DOI"},
            ]
        }
        assert ELTERDAR()._extract_external_references(metadata) == [
            "https://doi.org/10.23728/b2share.9752dbeeab904279a422d7fae4b31ae4",
            "10.23728/b2share.abc",
        ]

    def test_source_uri_only_when_it_names_a_record(self):
        provider = ELTERDAR()
        homepage = {
            "externalSourceInformation": {
                "externalSourceName": "B2Share",
                "externalSourceURI": "https://b2share.eudat.eu/",
            }
        }
        assert provider._extract_external_references(homepage) == []
        record = {
            "externalSourceInformation": {
                "externalSourceURI": "https://b2share.eudat.eu/api/records/3shbj-y6q77"
            }
        }
        assert provider._extract_external_references(record) == [
            "https://b2share.eudat.eu/api/records/3shbj-y6q77"
        ]

    def test_no_references(self):
        assert ELTERDAR()._extract_external_references({}) == []

    def test_duplicates_dropped(self):
        uri = "https://b2share.eudat.eu/records/z0vq2-19533"
        metadata = {
            "alternateIdentifiers": [{"alternateID": uri, "alternateIDType": "URL"}],
            "externalSourceInformation": {"externalSourceURI": uri},
        }
        assert ELTERDAR()._extract_external_references(metadata) == [uri]


class TestELTERDARFollowDownload:
    """download() follows references only with follow and download_data."""

    RECORD = {
        "id": "am12t-qks17",
        "metadata": {
            "geoLocations": EXTERNAL_RECORD["metadata"]["geoLocations"],
            "temporalCoverages": [{"startDate": "2020-01-01", "endDate": "2020-12-31"}],
            "alternateIdentifiers": [
                {"alternateID": "10.23728/b2share.abc", "alternateIDType": "DOI"}
            ],
        },
    }

    def _provider(self, monkeypatch, follow_result):
        provider = ELTERDAR()
        provider.validate_provider(
            "https://dar.elter-ri.eu/external-datasets/am12t-qks17"
        )
        monkeypatch.setattr(provider, "_fetch_record", lambda: self.RECORD)
        followed = []

        def fake_follow(reference, folder, download_kwargs):
            followed.append(reference)
            return follow_result

        monkeypatch.setattr(provider, "_try_follow_reference", fake_follow)
        return provider, followed

    def _own_geojson(self, folder):
        import pathlib

        return list(pathlib.Path(folder).rglob("elterdar_*.geojson"))

    def test_follow_success_skips_own_metadata(self, monkeypatch, tmp_path):
        info = {"from": "eLTER DAR", "to": "B2SHARE", "via": "10.23728/b2share.abc"}
        provider, followed = self._provider(monkeypatch, info)
        provider.download(str(tmp_path), show_progress=False)
        assert followed == ["10.23728/b2share.abc"]
        assert provider._follow_info == info
        assert self._own_geojson(tmp_path) == []

    def test_follow_failure_falls_back_to_own_metadata(self, monkeypatch, tmp_path):
        provider, followed = self._provider(monkeypatch, None)
        provider.download(str(tmp_path), show_progress=False)
        assert followed == ["10.23728/b2share.abc"]
        assert provider._follow_info is None
        assert len(self._own_geojson(tmp_path)) == 1

    def test_no_follow(self, monkeypatch, tmp_path):
        provider, followed = self._provider(monkeypatch, None)
        provider.download(str(tmp_path), show_progress=False, follow=False)
        assert followed == []
        assert len(self._own_geojson(tmp_path)) == 1

    def test_no_download_data_does_not_follow(self, monkeypatch, tmp_path):
        provider, followed = self._provider(monkeypatch, None)
        provider.download(str(tmp_path), show_progress=False, download_data=False)
        assert followed == []
        assert len(self._own_geojson(tmp_path)) == 1


FILES_RESPONSE = {
    "entries": [
        {
            "key": "a.csv",
            "size": 12,
            "status": "completed",
            "checksum": "md5:aa",
            "links": {
                "content": "https://dar.elter-ri.eu/api/datasets/3a22g-vn835/files/a.csv/content"
            },
        },
        {
            "key": "readme.txt",
            "size": 30,
            "status": "completed",
            "links": {
                "content": "https://dar.elter-ri.eu/api/datasets/3a22g-vn835/files/readme.txt/content"
            },
        },
        {
            "key": "../escape.csv",
            "size": 5,
            "status": "completed",
            "links": {
                "content": "https://dar.elter-ri.eu/api/datasets/3a22g-vn835/files/x/content"
            },
        },
        {
            "key": "pending.csv",
            "size": 5,
            "status": "pending",
            "links": {
                "content": "https://dar.elter-ri.eu/api/datasets/3a22g-vn835/files/p/content"
            },
        },
    ]
}


class _FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def iter_content(self, chunk_size=8192):
        yield self.payload

    def close(self):
        pass


class TestELTERDAROwnFiles:
    """Files of DAR's own ``datasets`` are downloaded (nuest/geoextent#146)."""

    def _provider(self, monkeypatch, record=NATIVE_RECORD, url=None):
        provider = ELTERDAR()
        provider.validate_provider(
            url or "https://dar.elter-ri.eu/datasets/3a22g-vn835"
        )
        monkeypatch.setattr(provider, "_fetch_record", lambda: record)
        requested = []

        def fake_request(url, **kwargs):
            requested.append(url)
            return _FakeResponse(b"lat,lon\n45.0,8.0\n")

        monkeypatch.setattr(provider, "_request", fake_request)
        return provider, requested

    def _names(self, folder):
        import pathlib

        return sorted(p.name for p in pathlib.Path(folder).rglob("*") if p.is_file())

    def test_list_files(self, monkeypatch):
        provider, _ = self._provider(monkeypatch)

        class Response:
            def raise_for_status(self):
                pass

            def json(self):
                return FILES_RESPONSE

        urls = []
        monkeypatch.setattr(
            provider, "_get", lambda url, **kw: urls.append(url) or Response()
        )
        files = provider._list_files()
        assert urls == ["https://dar.elter-ri.eu/api/datasets/3a22g-vn835/files"]
        # files not completed are left out
        assert [f["name"] for f in files] == ["a.csv", "readme.txt", "../escape.csv"]
        assert files[0]["size"] == 12
        assert files[0]["url"].endswith("/files/a.csv/content")

    def test_download_files_and_metadata(self, monkeypatch, tmp_path):
        provider, requested = self._provider(monkeypatch)
        monkeypatch.setattr(
            provider, "_list_files", lambda: provider._parse_files(FILES_RESPONSE)
        )
        folder = provider.download(str(tmp_path), show_progress=False)
        # the file name pointing outside the folder is skipped
        assert self._names(folder) == [
            "a.csv",
            "elterdar_3a22g-vn835.geojson",
            "readme.txt",
        ]
        assert len(requested) == 2
        assert not (tmp_path / "escape.csv").exists()

    def test_size_limit_selects_files(self, monkeypatch, tmp_path):
        provider, _ = self._provider(monkeypatch)
        monkeypatch.setattr(
            provider, "_list_files", lambda: provider._parse_files(FILES_RESPONSE)
        )
        folder = provider.download(
            str(tmp_path), show_progress=False, max_size_bytes=20
        )
        assert "a.csv" in self._names(folder)
        assert "readme.txt" not in self._names(folder)

    def test_skip_nogeo(self, monkeypatch, tmp_path):
        provider, _ = self._provider(monkeypatch)
        monkeypatch.setattr(
            provider, "_list_files", lambda: provider._parse_files(FILES_RESPONSE)
        )
        folder = provider.download(
            str(tmp_path), show_progress=False, download_skip_nogeo=True
        )
        assert "readme.txt" not in self._names(folder)
        assert "a.csv" in self._names(folder)

    def test_no_download_data_lists_nothing(self, monkeypatch, tmp_path):
        provider, requested = self._provider(monkeypatch)

        def fail():
            raise AssertionError("files must not be listed")

        monkeypatch.setattr(provider, "_list_files", fail)
        folder = provider.download(
            str(tmp_path), show_progress=False, download_data=False
        )
        assert self._names(folder) == ["elterdar_3a22g-vn835.geojson"]
        assert requested == []

    def test_external_dataset_has_no_own_files(self, monkeypatch, tmp_path):
        provider, requested = self._provider(
            monkeypatch,
            record=EXTERNAL_RECORD,
            url="https://dar.elter-ri.eu/external-datasets/ab96a-fyv60",
        )

        def fail():
            raise AssertionError("external records have no files")

        monkeypatch.setattr(provider, "_list_files", fail)
        folder = provider.download(str(tmp_path), show_progress=False)
        assert self._names(folder) == ["elterdar_ab96a-fyv60.geojson"]

    def test_listing_failure_falls_back_to_metadata(self, monkeypatch, tmp_path):
        import requests

        provider, requested = self._provider(monkeypatch)

        def fail():
            raise requests.HTTPError("403")

        monkeypatch.setattr(provider, "_list_files", fail)
        folder = provider.download(str(tmp_path), show_progress=False)
        assert self._names(folder) == ["elterdar_3a22g-vn835.geojson"]

    def test_no_files_keeps_metadata_only(self, monkeypatch, tmp_path):
        provider, requested = self._provider(monkeypatch)
        monkeypatch.setattr(provider, "_list_files", lambda: [])
        folder = provider.download(str(tmp_path), show_progress=False)
        assert self._names(folder) == ["elterdar_3a22g-vn835.geojson"]
        assert requested == []


SITE_ID = "f30007c4-8a6e-4f11-ab87-569db54638fe"
SITE_RESPONSE = {
    "title": "Lago Maggiore - Italy",
    "attributes": {
        "general": {"yearEstablished": 1978, "yearClosed": None},
        "geographic": {
            "boundaries": "POLYGON((8.5 45.7, 8.9 45.7, 8.9 46.1, 8.5 46.1, 8.5 45.7))"
        },
    },
}


class TestELTERDARSiteFallback:
    """Records without geoLocations get the extent of their DEIMS-SDR site."""

    def _record(self, geo=None, temporal=None, sites=True):
        metadata = {"titles": [{"titleText": "No locations"}]}
        if geo:
            metadata["geoLocations"] = geo
        if temporal:
            metadata["temporalCoverages"] = temporal
        if sites:
            metadata["siteReferences"] = [{"siteID": SITE_ID, "siteName": "Lago"}]
        return {"id": "aaaaa-bbbbb", "metadata": metadata}

    def _provider(self, monkeypatch, record, site=SITE_RESPONSE):
        from geoextent.lib.content_providers.DEIMSSDR import DEIMSSDR

        provider = ELTERDAR()
        provider.validate_provider("https://dar.elter-ri.eu/datasets/aaaaa-bbbbb")
        monkeypatch.setattr(provider, "_fetch_record", lambda: record)
        monkeypatch.setattr(provider, "_list_files", lambda: [])
        fetched = []

        def fake_fetch(self):
            fetched.append(self.resource_uuid)
            if isinstance(site, Exception):
                raise site
            return site

        monkeypatch.setattr(DEIMSSDR, "_fetch_metadata", fake_fetch)
        return provider, fetched

    def _feature(self, folder):
        import json
        import pathlib

        (path,) = pathlib.Path(folder).rglob("elterdar_*.geojson")
        (feature,) = json.loads(path.read_text())["features"]
        return feature

    def test_site_boundary_used(self, monkeypatch, tmp_path):
        provider, fetched = self._provider(monkeypatch, self._record())
        folder = provider.download(str(tmp_path), show_progress=False)
        assert fetched == [SITE_ID]
        feature = self._feature(folder)
        assert feature["geometry"]["type"] == "Polygon"
        assert feature["geometry"]["coordinates"][0][0] == [8.5, 45.7]
        assert feature["properties"]["site_id"] == SITE_ID
        assert provider._follow_info == {
            "from": "eLTER DAR",
            "to": "DEIMS-SDR",
            "via": f"https://deims.org/sites/{SITE_ID}",
        }

    def test_record_time_preferred(self, monkeypatch, tmp_path):
        record = self._record(
            temporal=[{"startDate": "2001-01-01", "endDate": "2002-12-31"}]
        )
        provider, _ = self._provider(monkeypatch, record)
        feature = self._feature(provider.download(str(tmp_path), show_progress=False))
        assert feature["properties"]["start_time"] == "2001-01-01"
        assert feature["properties"]["end_time"] == "2002-12-31"

    def test_site_time_without_record_time(self, monkeypatch, tmp_path):
        provider, _ = self._provider(monkeypatch, self._record())
        feature = self._feature(provider.download(str(tmp_path), show_progress=False))
        assert feature["properties"]["start_time"] == "1978-01-01"

    def test_record_locations_win(self, monkeypatch, tmp_path):
        record = self._record(geo=[{"point": {"latitude": 45.0, "longitude": 8.0}}])
        provider, fetched = self._provider(monkeypatch, record)
        feature = self._feature(provider.download(str(tmp_path), show_progress=False))
        assert fetched == []
        assert feature["geometry"]["type"] == "Point"
        assert provider._follow_info is None

    def test_metadata_path_uses_site(self, monkeypatch, tmp_path):
        """The metadata fallback of from_remote calls with follow=False."""
        provider, fetched = self._provider(monkeypatch, self._record())
        provider.download(
            str(tmp_path), show_progress=False, download_data=False, follow=False
        )
        assert fetched == [SITE_ID]

    def test_site_failure_gives_empty_result(self, monkeypatch, tmp_path):
        import pathlib
        import requests

        provider, _ = self._provider(
            monkeypatch, self._record(), site=requests.HTTPError("404")
        )
        folder = provider.download(str(tmp_path), show_progress=False)
        assert list(pathlib.Path(folder).rglob("*.geojson")) == []
        assert provider._follow_info is None

    def test_record_without_site(self, monkeypatch, tmp_path):
        import pathlib

        provider, fetched = self._provider(monkeypatch, self._record(sites=False))
        folder = provider.download(str(tmp_path), show_progress=False)
        assert fetched == []
        assert list(pathlib.Path(folder).rglob("*.geojson")) == []

    def test_extraction(self, monkeypatch):
        monkeypatch.setattr(ELTERDAR, "_fetch_record", lambda self: self._r)
        ELTERDAR._r = self._record()
        from geoextent.lib.content_providers.DEIMSSDR import DEIMSSDR

        monkeypatch.setattr(DEIMSSDR, "_fetch_metadata", lambda self: SITE_RESPONSE)
        monkeypatch.setattr(ELTERDAR, "_list_files", lambda self: [])
        result = geoextent.from_remote(
            "https://dar.elter-ri.eu/datasets/aaaaa-bbbbb", bbox=True, tbox=True
        )
        assert result["envelope"] == pytest.approx([45.7, 8.5, 46.1, 8.9])


@pytest.mark.network
class TestELTERDARNetwork:
    def test_elterdar_native_dataset_doi(self):
        """Provider sample: Lago Maggiore (Italy), point and 1988-2023."""
        try:
            result = geoextent.from_remote(
                "10.71900/n7gp-1794", bbox=True, tbox=True, download_data=False
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")

        assert result["envelope"] == pytest.approx(
            [45.9547, 8.63403, 45.9547, 8.63403], abs=0.01
        )
        assert result["tbox"] == ["1988-01-01", "2023-12-31"]

    def test_elterdar_native_dataset_files(self):
        """Lago Maggiore: the public data files are downloaded and extracted."""
        try:
            result = geoextent.from_remote(
                "10.71900/n7gp-1794", bbox=True, tbox=True, show_progress=False
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")

        # the data files hold station coordinates around the record's point
        assert result["envelope"] == pytest.approx([45.94, 8.63, 45.96, 8.64], abs=0.02)
        assert result["tbox"] == ["1988-01-01", "2023-12-31"]

    def test_elterdar_site_fallback(self):
        """Lago Maggiore record without locations: boundary of its DEIMS-SDR site."""
        try:
            result = geoextent.from_remote(
                "https://dar.elter-ri.eu/external-datasets/5k634-n6g83",
                bbox=True,
                tbox=True,
                follow=False,
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")

        assert result["envelope"] == pytest.approx([45.73, 8.48, 46.18, 8.86], abs=0.05)
        assert result["followed"]["to"] == "DEIMS-SDR"

    def test_elterdar_followed_data_and_site(self):
        """Followed B2SHARE files give dates but no coordinates: the box is the site's."""
        try:
            result = geoextent.from_remote(
                "https://dar.elter-ri.eu/external-datasets/5k634-n6g83",
                bbox=True,
                tbox=True,
                show_progress=False,
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")

        assert result["envelope"] == pytest.approx([45.73, 8.48, 46.18, 8.86], abs=0.05)
        assert result["tbox"][0] == "1988-01-01"
        assert result["followed"]["to"] == "B2SHARE"
        assert result["extraction_method"] == "download_with_metadata_fallback"

    def test_elterdar_external_dataset(self):
        """Braila Islands (Romania): point plus bounding box, 2020."""
        try:
            result = geoextent.from_remote(
                "https://dar.elter-ri.eu/external-datasets/ab96a-fyv60",
                bbox=True,
                tbox=True,
                download_data=False,
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")

        assert result["envelope"] == pytest.approx(
            [44.632, 27.644, 45.152, 28.396], abs=0.01
        )
        assert result["tbox"] == ["2020-01-01", "2020-12-31"]

    def test_elterdar_follow_to_b2share(self):
        """Kerkini Lake Hydroperiod: data held on B2SHARE (142 KB zip)."""
        try:
            result = geoextent.from_remote(
                "https://dar.elter-ri.eu/external-datasets/c9epk-9e910",
                bbox=True,
                tbox=True,
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")

        assert result["followed"]["from"] == "eLTER DAR"
        assert result["followed"]["to"] == "B2SHARE"
        assert "b2share" in result["followed"]["via"]
        # Extent of the data files, close to the DAR record's bounding box
        assert result["envelope"] == pytest.approx(
            [41.120, 22.861, 41.396, 23.438], abs=0.01
        )

    def test_elterdar_no_follow_uses_dar_metadata(self):
        try:
            result = geoextent.from_remote(
                "https://dar.elter-ri.eu/external-datasets/c9epk-9e910",
                bbox=True,
                tbox=True,
                follow=False,
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")

        assert "followed" not in result
        assert "tbox" in result

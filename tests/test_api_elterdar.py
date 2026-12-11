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

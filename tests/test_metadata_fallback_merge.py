"""The second metadata fallback fills only the missing part of a result.

When downloaded (or followed) data files give a bounding box but no time
range, or the other way round, the missing part comes from the repository's
metadata and the part the files gave is kept (nuest/geoextent#146).
"""

import json
import os

import pytest

import geoextent.lib.extent as geoextent
from geoextent.lib.content_providers.providers import ContentProvider

REFERENCE = "fake://record/1"

# What the data files hold
DATA_TIME_ONLY = "date,value\n2020-01-01,1\n2020-06-30,2\n"
DATA_BOX_ONLY = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [10.0, 50.0]},
            "properties": {"name": "x"},
        }
    ],
}
# What the repository's metadata holds: a different box and period
METADATA_BOTH = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[0, 0], [2, 0], [2, 2], [0, 2], [0, 0]]],
            },
            "properties": {"start_time": "1990-01-01", "end_time": "2000-12-31"},
        }
    ],
}
DATA_BOTH = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [10.0, 50.0]},
            "properties": {"start_time": "2020-01-01", "end_time": "2020-06-30"},
        }
    ],
}


def make_provider(
    data_file, metadata=METADATA_BOTH, data_follow=None, meta_follow=None
):
    """Provider whose data download gives ``data_file`` and metadata ``metadata``."""

    class FakeProvider(ContentProvider):
        name = "Fake"
        calls = []

        @property
        def supports_metadata_extraction(self):
            return True

        def validate_provider(self, reference):
            return reference == REFERENCE

        def _try_follow_reference(self):  # makes from_remote pass ``follow``
            pass

        def download(self, folder, throttle=False, download_data=True, *args, **kw):
            FakeProvider.calls.append(download_data)
            if download_data:
                self._follow_info = data_follow
                name, content = data_file
            else:
                self._follow_info = meta_follow
                name, content = "metadata.geojson", metadata
            if content is None:
                return folder
            with open(os.path.join(folder, name), "w") as f:
                f.write(content if isinstance(content, str) else json.dumps(content))
            return folder

    return FakeProvider


@pytest.fixture
def run(monkeypatch):
    def _run(provider_class, **kwargs):
        monkeypatch.setattr(
            geoextent, "_get_content_providers", lambda: [provider_class]
        )
        kwargs.setdefault("bbox", True)
        kwargs.setdefault("tbox", True)
        return geoextent.from_remote(REFERENCE, show_progress=False, **kwargs)

    return _run


def test_time_from_data_box_from_metadata(run):
    provider = make_provider(("data.csv", DATA_TIME_ONLY))
    result = run(provider)
    assert provider.calls == [True, False]
    assert result["tbox"] == ["2020-01-01", "2020-06-30"]
    assert result["envelope"] == pytest.approx([0, 0, 2, 2])
    assert result["extraction_method"] == "download_with_metadata_fallback"


def test_box_from_data_time_from_metadata(run):
    provider = make_provider(("data.geojson", DATA_BOX_ONLY))
    result = run(provider)
    assert result["envelope"] == pytest.approx([50.0, 10.0, 50.0, 10.0])
    assert result["tbox"] == ["1990-01-01", "2000-12-31"]
    assert result["extraction_method"] == "download_with_metadata_fallback"


def test_complete_data_needs_no_fallback(run):
    provider = make_provider(("data.geojson", DATA_BOTH))
    result = run(provider)
    assert provider.calls == [True]
    assert result["tbox"] == ["2020-01-01", "2020-06-30"]
    assert "extraction_method" not in result


def test_only_requested_parts_trigger_fallback(run):
    provider = make_provider(("data.geojson", DATA_BOX_ONLY))
    result = run(provider, tbox=False)
    assert provider.calls == [True]
    assert "tbox" not in result


def test_fallback_disabled(run):
    provider = make_provider(("data.csv", DATA_TIME_ONLY))
    result = run(provider, metadata_fallback=False)
    assert provider.calls == [True]
    assert result["tbox"] == ["2020-01-01", "2020-06-30"]
    assert "envelope" not in result


def test_metadata_with_nothing_to_add(run):
    provider = make_provider(("data.csv", DATA_TIME_ONLY), metadata={"type": "x"})
    result = run(provider)
    assert result["tbox"] == ["2020-01-01", "2020-06-30"]
    assert "envelope" not in result
    assert "extraction_method" not in result


def test_nothing_from_data_everything_from_metadata(run):
    provider = make_provider(("empty.txt", "nothing here"))
    result = run(provider)
    assert result["tbox"] == ["1990-01-01", "2000-12-31"]
    assert result["envelope"] == pytest.approx([0, 0, 2, 2])
    assert result["extraction_method"] == "metadata_fallback"


def test_follow_info_of_the_data_is_kept(run):
    data_follow = {"from": "Fake", "to": "Other", "via": "10.1/x"}
    provider = make_provider(
        ("data.csv", DATA_TIME_ONLY),
        data_follow=data_follow,
        meta_follow={"from": "Fake", "to": "Site", "via": "https://site"},
    )
    assert run(provider)["followed"] == data_follow


def test_follow_info_of_the_metadata_when_data_had_none(run):
    meta_follow = {"from": "Fake", "to": "Site", "via": "https://site"}
    provider = make_provider(("data.csv", DATA_TIME_ONLY), meta_follow=meta_follow)
    assert run(provider)["followed"] == meta_follow

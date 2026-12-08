"""Which files count as geospatial for --download-skip-nogeo."""

import pytest

from geoextent.lib.content_providers.Opara import Opara


@pytest.mark.parametrize(
    "filename",
    [
        "data.shp",
        "occurrence.txt",  # Darwin Core Archive (GBIF)
        "stations.csv",
    ],
)
def test_geospatial_files_are_kept(filename):
    assert Opara()._is_geospatial_file(filename)


@pytest.mark.parametrize(
    "filename",
    [
        "readme.txt",
        "README.TXT",
        "ReadMe_dataset.txt",
        "data/README.csv",
        "LICENSE.txt",
        "LICENCE",
        "CITATION.cff",
        "CHANGELOG.txt",
        "document.pdf",
    ],
)
def test_documentation_and_other_files_are_skipped(filename):
    assert not Opara()._is_geospatial_file(filename)


def test_documentation_files_are_skipped_even_with_extra_extensions():
    assert not Opara()._is_geospatial_file("readme.txt", additional_extensions={"txt"})

"""Offline tests for percent-encoded and space-containing paths in git host providers.

URLs copied from a browser encode spaces as ``%20``. The providers must decode the
sub-path before comparing it with the (decoded) file paths returned by the host API,
and must encode file paths correctly again when building raw-download URLs.
"""

import pytest

from geoextent.lib.content_providers.Forgejo import Forgejo
from geoextent.lib.content_providers.GitHub import GitHub
from geoextent.lib.content_providers.GitLab import GitLab

FILE_PATH = "My Data/sub dir/a b#1.gpkg"


@pytest.mark.parametrize(
    "provider_cls,url",
    [
        (GitHub, "https://github.com/owner/repo/tree/main/My%20Data/sub%20dir"),
        (GitLab, "https://gitlab.com/group/proj/-/tree/main/My%20Data/sub%20dir"),
        (Forgejo, "https://codeberg.org/owner/repo/tree/main/My%20Data/sub%20dir"),
    ],
    ids=["github", "gitlab", "forgejo"],
)
def test_parse_reference_decodes_percent_encoded_subpath(provider_cls, url):
    parsed = provider_cls()._parse_reference(url)
    assert parsed["ref"] == "main"
    assert parsed["path"] == "My Data/sub dir"


def test_parse_reference_keeps_unencoded_subpath():
    parsed = GitLab()._parse_reference("https://gitlab.com/g/p/-/tree/main/Data/sub")
    assert parsed["path"] == "Data/sub"


def test_gitlab_raw_url_encodes_path_for_a_path_segment():
    provider = GitLab()
    provider._api_base = "https://gitlab.example.org/api/v4"
    url = provider._get_raw_url("group", "proj", "main", FILE_PATH)
    # A space must be %20 (a "+" in a path segment is a literal plus sign)
    assert url == (
        "https://gitlab.example.org/api/v4/projects/group%2Fproj"
        "/repository/files/My%20Data%2Fsub%20dir%2Fa%20b%231.gpkg/raw?ref=main"
    )


def test_forgejo_raw_url_encodes_path():
    provider = Forgejo()
    provider._api_base = "https://codeberg.org/api/v1"
    assert provider._get_raw_url("owner", "repo", "main", FILE_PATH) == (
        "https://codeberg.org/api/v1/repos/owner/repo/raw/"
        "My%20Data/sub%20dir/a%20b%231.gpkg?ref=main"
    )


def test_github_raw_url_encodes_path():
    assert GitHub()._get_raw_url("owner", "repo", "main", FILE_PATH) == (
        "https://raw.githubusercontent.com/owner/repo/main/"
        "My%20Data/sub%20dir/a%20b%231.gpkg"
    )

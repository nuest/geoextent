"""Offline tests for percent-encoded and space-containing paths in git host providers.

URLs copied from a browser encode spaces as ``%20``. The providers must decode the
sub-path before comparing it with the (decoded) file paths returned by the host API,
and must encode file paths correctly again when building raw-download URLs.
"""

from unittest import mock

import pytest
import requests

from geoextent.lib.content_providers.Forgejo import Forgejo
from geoextent.lib.content_providers.GitHostProvider import GitHostResponseError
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


# --- Non-JSON (e.g. bot-protection) API responses ---------------------------

_ANUBIS_PAGE = (
    "<!doctype html><html><head><title>Making sure you're not a bot!</title>"
    "</head><body>...</body></html>"
)


def _http_response(body, content_type, url="https://git.example.org/api/v4/x"):
    r = requests.Response()
    r.status_code = 200
    r.url = url
    r.headers["Content-Type"] = content_type
    r._content = body.encode()
    return r


def _gitlab():
    provider = GitLab()
    provider._api_base = "https://git.example.org/api/v4"
    return provider


def _forgejo():
    provider = Forgejo()
    provider._api_base = "https://git.example.org/api/v1"
    return provider


@pytest.mark.parametrize(
    "provider,call",
    [
        (_gitlab(), lambda p: p._list_files("g", "p", "main", "dir")),
        (_gitlab(), lambda p: p._get_default_branch("g", "p")),
        (_forgejo(), lambda p: p._list_files("o", "r", "main")),
        (_forgejo(), lambda p: p._get_default_branch("o", "r")),
        (GitHub(), lambda p: p._list_files("o", "r", "main")),
        (GitHub(), lambda p: p._get_default_branch("o", "r")),
    ],
    ids=[
        "gitlab-list",
        "gitlab-branch",
        "forgejo-list",
        "forgejo-branch",
        "github-list",
        "github-branch",
    ],
)
def test_html_instead_of_json_gives_clear_error(provider, call):
    html = _http_response(_ANUBIS_PAGE, "text/html; charset=utf-8")
    with mock.patch.object(provider, "_request", return_value=html):
        with pytest.raises(GitHostResponseError) as exc:
            call(provider)
    message = str(exc.value)
    assert "HTML page instead of JSON" in message
    assert "bot" in message
    assert "https://git.example.org/api/v4/x" in message


def test_invalid_non_html_json_keeps_original_error():
    provider = _gitlab()
    garbage = _http_response("not json at all", "text/plain")
    with mock.patch.object(provider, "_request", return_value=garbage):
        with pytest.raises(ValueError) as exc:
            provider._list_files("g", "p", "main")
    assert not isinstance(exc.value, GitHostResponseError)


# --- Single-file (blob) URLs on GitLab ---------------------------------------


def _http_error(status):
    response = requests.Response()
    response.status_code = status
    response.url = "https://git.example.org/api/v4/x"
    return requests.HTTPError(f"{status} Client Error", response=response)


def test_gitlab_blob_url_lists_the_single_file():
    """The tree API rejects a file path (404); fall back to the file API."""
    provider = _gitlab()
    file_info = _http_response(
        '{"file_path": "dir/a b.geojson", "size": 1234, "file_name": "a b.geojson"}',
        "application/json",
    )
    calls = []

    def fake_request(url, **kwargs):
        calls.append(url)
        if "/repository/tree" in url:
            raise _http_error(404)
        return file_info

    with mock.patch.object(provider, "_request", side_effect=fake_request):
        files = provider._list_files("g", "p", "main", "dir/a b.geojson")

    assert files == [{"path": "dir/a b.geojson", "size": 1234, "type": "blob"}]
    assert calls[1] == (
        "https://git.example.org/api/v4/projects/g%2Fp/repository/files/"
        "dir%2Fa%20b.geojson?ref=main"
    )


def test_gitlab_missing_path_still_raises_404():
    provider = _gitlab()
    with mock.patch.object(provider, "_request", side_effect=_http_error(404)):
        with pytest.raises(requests.HTTPError):
            provider._list_files("g", "p", "main", "does/not/exist")


def test_gitlab_non_404_errors_are_not_masked():
    provider = _gitlab()
    with mock.patch.object(provider, "_request", side_effect=_http_error(500)) as req:
        with pytest.raises(requests.HTTPError):
            provider._list_files("g", "p", "main", "dir")
    assert req.call_count == 1


# --- File paths from the API must stay inside the download folder -------------


@pytest.mark.parametrize(
    "provider_cls,reference,subpath",
    [
        (GitHub, "https://github.com/o/r/tree/main", None),
        (GitLab, "https://gitlab.com/g/p/-/tree/main/dir", "dir"),
        (Forgejo, "https://codeberg.org/o/r/tree/main", None),
    ],
    ids=["github", "gitlab", "forgejo"],
)
def test_download_skips_paths_outside_the_folder(
    provider_cls, reference, subpath, tmp_path
):
    """A malicious host must not be able to write files outside ``folder``."""
    provider = provider_cls()
    provider.reference = reference
    provider._api_base = "https://git.example.org/api"
    prefix = f"{subpath}/" if subpath else ""
    listing = [
        {"path": f"{prefix}ok/good.geojson", "size": 1, "type": "blob"},
        {"path": f"{prefix}../../escaped.geojson", "size": 1, "type": "blob"},
        {"path": f"{prefix}ok/../../../escaped2.geojson", "size": 1, "type": "blob"},
        {"path": str(tmp_path.parent / "absolute.geojson"), "size": 1, "type": "blob"},
    ]
    target = tmp_path / "target"
    target.mkdir()
    written = []

    def fake_download(url, local_path):
        written.append(local_path)
        with open(local_path, "w") as f:
            f.write("{}")

    with (
        mock.patch.object(provider, "_list_files", return_value=listing),
        mock.patch.object(provider, "_download_file_optimized", fake_download),
        mock.patch.object(provider, "_get_raw_url", return_value="https://x/y"),
    ):
        provider.download(str(target), show_progress=False)

    assert written == [str(target / "ok" / "good.geojson")]
    assert sorted(p.name for p in tmp_path.rglob("*.geojson")) == ["good.geojson"]


@pytest.mark.parametrize(
    "relative_path",
    ["", ".", "..", "../x", "a/../../x", "/etc/passwd", "a/./../.."],
)
def test_local_path_inside_rejects_escaping_paths(relative_path, tmp_path):
    assert GitHub._local_path_inside(str(tmp_path), relative_path) is None


def test_local_path_inside_keeps_nested_paths(tmp_path):
    assert GitHub._local_path_inside(str(tmp_path), "a/../b/c d.tif") == str(
        tmp_path.resolve() / "b" / "c d.tif"
    )


# --- Decoded URL parts must not change which API request is made -------------


def test_gitlab_ref_is_encoded_in_api_urls():
    provider = _gitlab()
    ref = GitLab()._parse_reference(
        "https://gitlab.com/g/p/-/tree/main%26path%3D..%23x/sub"
    )["ref"]
    assert ref == "main&path=..#x"
    calls = []

    def fake_request(url, **kwargs):
        calls.append(url)
        return _http_response("[]", "application/json")

    with mock.patch.object(provider, "_request", side_effect=fake_request):
        provider._list_files("g", "p", ref)
    assert "?ref=main%26path%3D..%23x&recursive=true" in calls[0]
    assert provider._get_raw_url("g", "p", ref, "a.tif").endswith(
        "/raw?ref=main%26path%3D..%23x"
    )


def test_forgejo_ref_is_encoded_in_api_urls():
    provider = _forgejo()
    calls = []

    def fake_request(url, **kwargs):
        calls.append(url)
        return _http_response('{"tree": []}', "application/json")

    with mock.patch.object(provider, "_request", side_effect=fake_request):
        provider._list_files("o", "r", "main?x=1")
    assert "/git/trees/main%3Fx%3D1?recursive=true" in calls[0]
    assert provider._get_raw_url("o", "r", "main?x=1", "a.tif").endswith(
        "/raw/a.tif?ref=main%3Fx%3D1"
    )


@pytest.mark.parametrize(
    "provider_cls,url",
    [
        (GitLab, "https://gitlab.com/g/%2E%2E/p"),
        (GitLab, "https://gitlab.com/g/p/%2e%2e%2fother/-/tree/main"),
        (Forgejo, "https://codeberg.org/%2E%2E/r"),
        (Forgejo, "https://codeberg.org/o/./tree/main"),
    ],
)
def test_dot_segments_in_repository_path_are_rejected(provider_cls, url):
    with pytest.raises(ValueError, match="Invalid repository path"):
        provider_cls()._parse_reference(url)

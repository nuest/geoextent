"""Offline tests for percent-encoded and space-containing paths in git host providers.

URLs copied from a browser encode spaces as ``%20``. The providers must decode the
sub-path before comparing it with the (decoded) file paths returned by the host API,
and must encode file paths correctly again when building raw-download URLs.
"""

import io
import json
from unittest import mock

import pytest
import requests
from test_download_budget_providers import FakeResponse

import geoextent.__main__ as cli
import geoextent.lib.extent as extent
from geoextent.lib.content_providers.Forgejo import Forgejo
from geoextent.lib.content_providers.GitHostProvider import GitHostResponseError
from geoextent.lib.content_providers.GitHub import GitHub
from geoextent.lib.content_providers.GitLab import GitLab
from geoextent.lib.exceptions import DownloadSizeExceeded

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


# --- Download size limit (#161) -----------------------------------------------


def _point_file(lon, lat):
    return json.dumps({"type": "Point", "coordinates": [lon, lat]}).encode()


# Two GeoJSON files of the same size, a larger one and a file without geodata
REPO_FILES = {
    "a.geojson": _point_file(10, 50),
    "b.geojson": _point_file(20, 60),
    "large.geojson": _point_file(30, 70).ljust(5000),
    "notes.md": b"n" * 1000,
}
POINT_SIZE = len(REPO_FILES["a.geojson"])
REPO_SIZE = sum(len(content) for content in REPO_FILES.values())


class _TTY(io.StringIO):
    def isatty(self):
        return True


@pytest.fixture(
    params=[
        (GitHub, "https://github.com/o/r/tree/main"),
        (GitLab, "https://gitlab.com/g/p/-/tree/main"),
        (Forgejo, "https://codeberg.org/o/r/tree/main"),
    ],
    ids=["github", "gitlab", "forgejo"],
)
def git_repo(request, monkeypatch):
    """A repository with REPO_FILES: (provider class, URL, downloaded paths)."""
    provider_cls, url = request.param
    downloaded = []

    def fake_get(self, path, **kwargs):
        downloaded.append(path)
        return FakeResponse([REPO_FILES[path]])

    listing = [
        {"path": path, "size": len(content), "type": "blob"}
        for path, content in REPO_FILES.items()
    ]
    monkeypatch.setattr(extent, "_get_content_providers", lambda: [provider_cls])
    monkeypatch.setattr(provider_cls, "_list_files", lambda *args: listing)
    monkeypatch.setattr(provider_cls, "_get_raw_url", lambda *args: args[-1])
    monkeypatch.setattr(provider_cls, "_get_with_rate_limit", fake_get)
    return provider_cls, url, downloaded


def _from_repo(url, limit, **kwargs):
    return extent.from_remote(
        url, bbox=True, show_progress=False, max_download_size=f"{limit}B", **kwargs
    )


@pytest.mark.parametrize("method", ["ordered", "random", "smallest", "largest"])
@pytest.mark.parametrize("limit", [1, 2 * POINT_SIZE], ids=["none-fits", "some-fit"])
def test_soft_limit_raises_when_files_would_be_dropped(git_repo, limit, method):
    provider_cls, url, downloaded = git_repo
    with pytest.raises(DownloadSizeExceeded) as exc_info:
        _from_repo(
            url, limit, max_download_method=method, download_size_soft_limit=True
        )
    assert str(exc_info.value) == (
        f"{provider_cls.__name__}: estimated download size {REPO_SIZE:,} bytes "
        f"exceeds limit of {limit:,} bytes"
    )
    assert downloaded == []


def test_without_soft_limit_the_files_that_fit_are_used(git_repo):
    _, url, downloaded = git_repo
    result = _from_repo(url, 2 * POINT_SIZE)
    assert downloaded == ["a.geojson", "b.geojson"]
    assert result["envelope"] == [50, 10, 60, 20]


def test_without_soft_limit_nothing_fits(git_repo):
    _, url, downloaded = git_repo
    assert "envelope" not in _from_repo(url, 1)
    assert downloaded == []


def test_soft_limit_does_not_count_files_dropped_for_other_reasons(git_repo):
    """--max-file-size and --download-skip-nogeo apply before the total limit."""
    _, url, downloaded = git_repo
    options = {"download_skip_nogeo": True, "download_size_soft_limit": True}
    _from_repo(url, 2 * POINT_SIZE, max_file_size="4999B", **options)
    assert downloaded == ["a.geojson", "b.geojson"]

    with pytest.raises(DownloadSizeExceeded) as exc_info:
        _from_repo(url, POINT_SIZE, max_file_size="4999B", **options)
    assert exc_info.value.estimated_size == 2 * POINT_SIZE


def _run_cli(monkeypatch, url, stdin, *more):
    monkeypatch.setattr("sys.stdin", stdin)
    monkeypatch.setattr(
        "sys.argv",
        ["geoextent", "-b", "--no-progress", "--max-download-size", "100B", url, *more],
    )
    cli.main()


def test_cli_downloads_all_files_after_yes(git_repo, monkeypatch, capsys):
    provider_cls, url, downloaded = git_repo
    _run_cli(monkeypatch, url, _TTY("y\n"))
    out, err = capsys.readouterr()
    assert f"{provider_cls.__name__}: the download is approximately" in err
    assert sorted(downloaded) == sorted(REPO_FILES)
    assert "limit is 100 bytes" in err
    assert "Proceed with download? [y/N]" in err
    geometry = json.loads(out)["features"][0]["geometry"]
    assert [10, 50] in geometry["coordinates"][0]
    assert [30, 70] in geometry["coordinates"][0]


@pytest.mark.parametrize("answer", ["n\n", "\n"])
def test_cli_downloads_nothing_after_no(git_repo, monkeypatch, capsys, answer):
    _, url, downloaded = git_repo
    _run_cli(monkeypatch, url, _TTY(answer))
    assert capsys.readouterr().out == ""
    assert downloaded == []


def test_cli_all_downloads_cancelled(git_repo, monkeypatch, capsys):
    _, url, downloaded = git_repo
    _run_cli(monkeypatch, url, _TTY("n\nn\n"), url.replace("main", "other"))
    out, err = capsys.readouterr()
    assert err.count("Proceed with download?") == 2
    assert out == ""
    assert downloaded == []


def test_cli_keeps_accepted_download(git_repo, monkeypatch, capsys):
    _, url, downloaded = git_repo
    _run_cli(monkeypatch, url, _TTY("n\ny\n"), url.replace("main", "other"))
    assert json.loads(capsys.readouterr().out)["features"]
    assert sorted(downloaded) == sorted(REPO_FILES)


def test_cli_no_partial_result_without_terminal(
    git_repo, monkeypatch, capsys, tmp_path
):
    _, url, downloaded = git_repo
    local = tmp_path / "point.geojson"
    local.write_bytes(_point_file(1, 2))
    with pytest.raises(SystemExit) as exc_info:
        _run_cli(monkeypatch, str(local), io.StringIO(), url)
    assert exc_info.value.code == 1
    assert capsys.readouterr().out == ""
    assert downloaded == []


def test_cli_fails_without_a_terminal(git_repo, monkeypatch, caplog):
    provider_cls, url, downloaded = git_repo
    with pytest.raises(SystemExit) as exc_info:
        _run_cli(monkeypatch, url, io.StringIO())
    assert exc_info.value.code == 1
    assert (
        f"{provider_cls.__name__}: estimated download size {REPO_SIZE:,} bytes "
        "exceeds limit of 100 bytes"
    ) in caplog.text
    assert downloaded == []


def test_cli_asks_when_sizes_are_not_reported(git_repo, monkeypatch, capsys):
    """The GitLab tree API gives no sizes; bytes are counted while they arrive."""
    provider_cls, url, downloaded = git_repo
    listing = [{"path": path, "size": 0, "type": "blob"} for path in REPO_FILES]
    monkeypatch.setattr(provider_cls, "_list_files", lambda *args: listing)
    _run_cli(monkeypatch, url, _TTY("y\n"))
    out, err = capsys.readouterr()
    assert "its total size is not known" in err
    assert "limit is 100 bytes" in err
    assert "Download without a size limit? [y/N]" in err
    assert json.loads(out)["features"]
    assert set(downloaded) == set(REPO_FILES)

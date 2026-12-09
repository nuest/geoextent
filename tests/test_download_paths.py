"""Core tests (mocked HTTP) that file names from a repository cannot make a
provider write outside the download folder.

A malicious or broken server can send ``..`` components or absolute paths in
a directory listing, a Content-Disposition header or an API answer. The file
is skipped with a warning, and the other files are still downloaded.
"""

import os

import pytest

from test_download_budget_providers import FakeResponse

ESCAPES = ["../escaped.csv", "sub/../../escaped.csv", "ABSOLUTE"]


@pytest.fixture
def folders(tmp_path):
    """The download folder, inside a folder that must stay free of other files."""
    target = tmp_path / "download"
    target.mkdir()
    return tmp_path, target


def outside(root, target):
    """Files below ``root`` that are not in the download folder."""
    return sorted(
        os.path.relpath(os.path.join(d, f), root)
        for d, _, files in os.walk(root)
        for f in files
        if not os.path.join(d, f).startswith(str(target) + os.sep)
    )


def hostile(name, root):
    """The escaping name to test; ``ABSOLUTE`` stands for an absolute path."""
    return str(root / "escaped_abs.csv") if name == "ABSOLUTE" else name


class TestBaseCheck:
    def test_check_is_available_to_every_provider(self, tmp_path):
        from geoextent.lib.content_providers.NFDI4Earth import NFDI4Earth
        from geoextent.lib.content_providers.Dryad import Dryad

        for provider in (Dryad(), NFDI4Earth()):
            assert provider._local_path_inside(str(tmp_path), "../x") is None
            assert provider._local_path_inside(str(tmp_path), "/etc/x") is None
            assert provider._local_path_inside(str(tmp_path), "a/b.csv") == str(
                tmp_path.resolve() / "a" / "b.csv"
            )


@pytest.mark.parametrize("escape", ESCAPES)
class TestGfzPaths:
    LISTING = "https://dataservices.gfz.de/data/"

    def _gfz(self, hrefs, headers=None):
        from geoextent.lib.content_providers.GFZ import GFZ

        provider = GFZ()
        page = "".join(f'<a href="{h}">x</a>' for h in hrefs)

        def fake_request(url, **kwargs):
            if url == self.LISTING:
                response = FakeResponse([], {"content-type": "text/html"})
                response.text = page
                return response
            return FakeResponse([b"1234"], headers or {"content-type": "x/csv"})

        provider._request = fake_request
        provider._head = lambda url, **kwargs: FakeResponse([])
        return provider

    def test_listing_skips_names_outside_the_folder(self, escape, folders):
        root, target = folders
        provider = self._gfz([hostile(escape, root), "ok.csv"])

        provider._download_files(self.LISTING, str(target), show_progress=False)

        assert outside(root, target) == []
        assert [p.name for p in target.iterdir()] == ["ok.csv"]

    def test_content_disposition_name_outside_the_folder_is_skipped(
        self, escape, folders
    ):
        root, target = folders
        name = hostile(escape, root)
        provider = self._gfz(
            [],
            {
                "content-type": "x/zip",
                "content-disposition": f'attachment; filename="{name}"',
            },
        )

        provider._download_files(
            "https://dataservices.gfz.de/data.zip", str(target), show_progress=False
        )

        assert outside(root, target) == []
        assert list(target.iterdir()) == []


@pytest.mark.parametrize("escape", ESCAPES)
def test_pangaea_skips_content_disposition_names_outside_the_folder(escape, folders):
    from geoextent.lib.content_providers.Pangaea import Pangaea

    root, target = folders
    names = {
        "https://download.pangaea.de/bad": hostile(escape, root),
        "https://download.pangaea.de/good": "ok.csv",
    }

    def headers(url):
        return {"content-disposition": f'attachment; filename="{names[url]}"'}

    provider = Pangaea()
    provider.dataset_id = "1"
    provider._get_web_metadata = lambda: {"download_urls": list(names)}
    provider._head = lambda url, **kw: FakeResponse([], headers(url))
    provider._get = lambda url, **kw: FakeResponse([b"1234"], headers(url))

    assert provider._download_files_fallback(str(target))

    assert outside(root, target) == []
    assert [p.name for p in target.iterdir()] == ["ok.csv"]


@pytest.mark.parametrize("escape", ESCAPES)
def test_dryad_skips_api_paths_outside_the_folder(escape, folders):
    from geoextent.lib.content_providers.Dryad import Dryad

    root, target = folders
    provider = Dryad()
    provider.record_id = "doi:10.5061/dryad.x"
    provider.record_id_html = "doi%3A10.5061%2Fdryad.x"
    files = [
        {"path": hostile(escape, root), "_links": {"stash:download": {"href": "/f/1"}}},
        {"path": "data/ok.csv", "_links": {"stash:download": {"href": "/f/2"}}},
    ]
    provider._get_metadata = lambda: {"_embedded": {"stash:files": files}}
    provider._request = lambda url, **kw: FakeResponse([b"1234"])

    provider.download(str(target), show_progress=False, max_size_bytes=10_000_000)

    assert outside(root, target) == []
    assert (target / "data" / "ok.csv").read_bytes() == b"1234"


@pytest.mark.parametrize("escape", ESCAPES)
class TestSoftwareHeritagePaths:
    def _swh(self, paths):
        from geoextent.lib.content_providers.SoftwareHeritage import SoftwareHeritage

        provider = SoftwareHeritage()
        provider._swhid_type = "dir"
        provider._swhid_hash = "c" * 40
        provider._resolve_to_directory = lambda: ("d" * 40, None)
        provider._list_files_recursive = lambda sha, prefix="": [
            {"path": path, "size": 0, "sha1_git": "a" * 40} for path in paths
        ]
        provider._request = lambda url, **kw: FakeResponse([b"1234"])
        return provider

    def test_directory_entries_outside_the_folder_are_skipped(self, escape, folders):
        root, target = folders
        provider = self._swh([hostile(escape, root), "data/ok.csv"])

        provider.download(str(target), show_progress=False)

        assert outside(root, target) == []
        assert (target / "data" / "ok.csv").read_bytes() == b"1234"

    def test_single_content_name_outside_the_folder_is_skipped(self, escape, folders):
        root, target = folders
        provider = self._swh([])

        provider._download_single_content(str(target), "a" * 40, hostile(escape, root))

        assert outside(root, target) == []
        assert list(target.iterdir()) == []


@pytest.mark.parametrize("escape", ESCAPES)
class TestOsfPaths:
    def _osf(self, names):
        from geoextent.lib.content_providers.OSF import OSF

        provider = OSF()
        provider.project_id = "abcde"
        file_info = [
            {"name": name, "url": f"https://files.osf.io/{i}", "size": 4}
            for i, name in enumerate(names)
        ]
        fake = lambda url, **kw: FakeResponse([b"1234"])
        provider._get_with_rate_limit = fake
        provider._get = fake
        return provider, file_info

    def test_osfclient_names_outside_the_folder_are_skipped(
        self, escape, folders, monkeypatch
    ):
        import osfclient

        root, target = folders

        class FakeFile:
            def __init__(self, name):
                self.name = name

            def write_to(self, fp):
                fp.write(b"1234")

        names = [hostile(escape, root), "ok.csv"]
        storage = type("Storage", (), {"files": [FakeFile(n) for n in names]})()
        project = type("Project", (), {"storage": lambda self, name: storage})()
        client = type("Client", (), {"project": lambda self, pid: project})
        monkeypatch.setattr(osfclient, "OSF", client)
        provider, _ = self._osf([])

        downloaded = provider._get_files_via_osfclient(str(target), show_progress=False)

        assert outside(root, target) == []
        assert [os.path.basename(p) for p in downloaded] == ["ok.csv"]

    def test_sequential_fallback_skips_names_outside_the_folder(
        self, escape, folders, monkeypatch
    ):
        from geoextent.lib.content_providers.providers import DoiProvider

        root, target = folders
        monkeypatch.delattr(DoiProvider, "_download_files_batch")
        provider, file_info = self._osf([hostile(escape, root), "ok.csv"])

        provider._get_files_via_api(
            str(target), show_progress=False, file_list=file_info
        )

        assert outside(root, target) == []
        assert [p.name for p in target.iterdir()] == ["ok.csv"]

    def test_batch_download_keeps_names_inside_the_folder(self, escape, folders):
        root, target = folders
        provider, file_info = self._osf([hostile(escape, root), "ok.csv"])

        provider._get_files_via_api(
            str(target), show_progress=False, file_list=file_info
        )

        assert outside(root, target) == []

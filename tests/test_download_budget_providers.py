"""Core tests (mocked HTTP) for the running download limit in providers that
make their own requests instead of using ``_download_file_optimized``.

Each provider is tested twice: without the soft limit the download stops and
the files downloaded completely are kept; with the soft limit
``DownloadLimitReached`` is raised for the CLI to ask the user.
"""

import os

import pytest

from geoextent.lib.content_providers.providers import DownloadBudget
from geoextent.lib.exceptions import DownloadLimitReached

EIGHT_BYTES = [b"1234", b"5678"]


class FakeResponse:
    """A streamed response without Content-Length."""

    def __init__(self, chunks, headers=None):
        self.chunks = chunks
        self.headers = headers or {}
        self.closed = False

    def iter_content(self, chunk_size=None):
        yield from self.chunks

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def raise_for_status(self):
        pass

    def close(self):
        self.closed = True


def with_budget(provider, max_bytes, soft=False):
    provider._download_size_soft_limit = soft
    provider._download_budget = DownloadBudget(max_bytes, provider.name)
    return provider


class TestWriteStream:
    def test_counts_chunks_and_removes_partial_file(self, tmp_path):
        from geoextent.lib.content_providers.providers import DoiProvider

        provider = DoiProvider()
        provider.name = "Test"
        with_budget(provider, 10)
        response = FakeResponse(EIGHT_BYTES * 2)
        target = tmp_path / "big.bin"

        with pytest.raises(DownloadLimitReached):
            provider._write_stream(response, str(target))

        assert not target.exists()
        assert response.closed

    def test_writes_everything_within_the_limit(self, tmp_path):
        from geoextent.lib.content_providers.providers import DoiProvider

        provider = DoiProvider()
        provider.name = "Test"
        provider._download_budget = DownloadBudget(100, "Test")
        seen = []
        target = tmp_path / "small.bin"

        written = provider._write_stream(
            FakeResponse(EIGHT_BYTES), str(target), on_chunk=seen.append
        )

        assert written == 8
        assert seen == [4, 4]
        assert target.read_bytes() == b"12345678"


# ---------------------------------------------------------------------------
# Dryad
# ---------------------------------------------------------------------------


def _dryad(monkeypatch, files, max_bytes, soft=False):
    """A Dryad provider whose files (name -> chunks) stream from memory."""
    from geoextent.lib.content_providers.Dryad import Dryad

    provider = with_budget(Dryad(), max_bytes, soft)
    provider.record_id = "doi:10.5061/dryad.test"
    provider.record_id_html = "doi%3A10.5061%2Fdryad.test"
    metadata = {
        "_embedded": {
            "stash:files": [
                {
                    "path": name,
                    "_links": {"stash:download": {"href": f"/files/{name}"}},
                }
                for name in files
            ]
        }
    }
    monkeypatch.setattr(provider, "_get_metadata", lambda: metadata)
    requested = []

    def fake_request(url, **kwargs):
        requested.append(url)
        return FakeResponse(files[url.rsplit("/", 1)[-1]])

    monkeypatch.setattr(provider, "_request", fake_request)
    return provider, requested


class TestDryadBudget:
    def test_stops_and_keeps_complete_files(self, tmp_path, monkeypatch):
        files = {n: EIGHT_BYTES for n in ("a.csv", "b.csv", "c.csv")}
        provider, requested = _dryad(monkeypatch, files, max_bytes=12)

        provider.download(str(tmp_path), show_progress=False, max_size_bytes=10_000_000)

        assert sorted(p.name for p in tmp_path.iterdir()) == ["a.csv"]
        # c.csv is not requested once the limit is passed
        assert [u.rsplit("/", 1)[-1] for u in requested] == ["a.csv", "b.csv"]

    def test_raises_with_soft_limit(self, tmp_path, monkeypatch):
        files = {n: EIGHT_BYTES for n in ("a.csv", "b.csv")}
        provider, _ = _dryad(monkeypatch, files, max_bytes=12, soft=True)

        with pytest.raises(DownloadLimitReached):
            provider.download(
                str(tmp_path), show_progress=False, max_size_bytes=10_000_000
            )

    def test_downloads_everything_within_the_limit(self, tmp_path, monkeypatch):
        files = {n: EIGHT_BYTES for n in ("a.csv", "b.csv")}
        provider, _ = _dryad(monkeypatch, files, max_bytes=16)

        provider.download(str(tmp_path), show_progress=False, max_size_bytes=10_000_000)

        assert sorted(p.name for p in tmp_path.iterdir()) == ["a.csv", "b.csv"]

    def test_bulk_zip_stops_without_soft_limit(self, tmp_path, monkeypatch):
        provider, _ = _dryad(monkeypatch, {}, max_bytes=10)
        monkeypatch.setattr(
            provider, "_request", lambda url, **kw: FakeResponse(EIGHT_BYTES * 3)
        )

        provider.download(str(tmp_path), show_progress=False)

        assert list(tmp_path.iterdir()) == []

    def test_bulk_zip_raises_with_soft_limit(self, tmp_path, monkeypatch):
        provider, _ = _dryad(monkeypatch, {}, max_bytes=10, soft=True)
        monkeypatch.setattr(
            provider, "_request", lambda url, **kw: FakeResponse(EIGHT_BYTES * 3)
        )

        with pytest.raises(DownloadLimitReached):
            provider.download(str(tmp_path), show_progress=False)


# ---------------------------------------------------------------------------
# Software Heritage
# ---------------------------------------------------------------------------


def _swh(monkeypatch, sizes, chunks, max_bytes, soft=False, swhid_type="dir"):
    """A Software Heritage provider whose files (sha -> chunks) stream from memory."""
    from geoextent.lib.content_providers.SoftwareHeritage import SoftwareHeritage

    provider = with_budget(SoftwareHeritage(), max_bytes, soft)
    provider._swhid_type = swhid_type
    provider._swhid_hash = "c" * 40
    provider._qualifiers = {"path": "/data/c.csv"}  # file name of a cnt: identifier
    monkeypatch.setattr(provider, "_resolve_to_directory", lambda: ("d" * 40, None))
    monkeypatch.setattr(
        provider,
        "_list_files_recursive",
        lambda sha, prefix="": [
            {"path": f"{name}.csv", "size": size, "sha1_git": name * 40}
            for name, size in sizes.items()
        ],
    )
    requested = []

    def fake_request(url, **kwargs):
        requested.append(url)
        sha = url.split("sha1_git:")[1].split("/")[0]
        return FakeResponse(chunks[sha[0]])

    monkeypatch.setattr(provider, "_request", fake_request)
    return provider, requested


class TestSoftwareHeritageBudget:
    def test_stops_and_keeps_complete_files(self, tmp_path, monkeypatch):
        provider, requested = _swh(
            monkeypatch,
            {n: 0 for n in "abc"},
            {n: EIGHT_BYTES for n in "abc"},
            max_bytes=12,
        )

        provider.download(str(tmp_path), show_progress=False, max_size_bytes=10_000_000)

        assert sorted(p.name for p in tmp_path.iterdir()) == ["a.csv"]
        assert len(requested) == 2  # c.csv is not requested

    def test_raises_with_soft_limit(self, tmp_path, monkeypatch):
        provider, _ = _swh(
            monkeypatch,
            {n: 0 for n in "ab"},
            {n: EIGHT_BYTES for n in "ab"},
            max_bytes=12,
            soft=True,
        )

        with pytest.raises(DownloadLimitReached):
            provider.download(
                str(tmp_path), show_progress=False, max_size_bytes=10_000_000
            )

    def test_single_content_stops_without_soft_limit(self, tmp_path, monkeypatch):
        provider, _ = _swh(
            monkeypatch, {}, {"c": EIGHT_BYTES * 3}, max_bytes=10, swhid_type="cnt"
        )

        provider.download(str(tmp_path), show_progress=False)

        assert list(tmp_path.iterdir()) == []

    def test_single_content_raises_with_soft_limit(self, tmp_path, monkeypatch):
        provider, _ = _swh(
            monkeypatch,
            {},
            {"c": EIGHT_BYTES * 3},
            max_bytes=10,
            soft=True,
            swhid_type="cnt",
        )

        with pytest.raises(DownloadLimitReached):
            provider.download(str(tmp_path), show_progress=False)

    def test_known_sizes_over_the_limit_raise_with_soft_limit(
        self, tmp_path, monkeypatch
    ):
        from geoextent.lib.exceptions import DownloadSizeExceeded

        provider, requested = _swh(
            monkeypatch,
            {"a": 500, "b": 500},
            {n: EIGHT_BYTES for n in "ab"},
            max_bytes=100,
            soft=True,
        )

        with pytest.raises(DownloadSizeExceeded):
            provider.download(str(tmp_path), show_progress=False, max_size_bytes=100)
        assert requested == []


# ---------------------------------------------------------------------------
# GFZ
# ---------------------------------------------------------------------------

GFZ_LISTING = "https://dataservices.gfz.de/data/"


def _gfz(monkeypatch, files, max_bytes, soft=False, listing=True):
    """A GFZ provider serving a directory listing (name -> chunks) from memory."""
    from geoextent.lib.content_providers.GFZ import GFZ

    provider = with_budget(GFZ(), max_bytes, soft)
    page = "".join(f'<a href="{name}">{name}</a>' for name in files)
    requested = []

    def fake_request(url, **kwargs):
        requested.append(url)
        if url == GFZ_LISTING:
            response = FakeResponse([], {"content-type": "text/html"})
            response.text = page
            return response
        return FakeResponse(files[url.rsplit("/", 1)[-1]], {"content-type": "x/zip"})

    monkeypatch.setattr(provider, "_request", fake_request)
    monkeypatch.setattr(provider, "_head", lambda url, **kwargs: FakeResponse([]))
    return provider, requested


class TestGfzBudget:
    def test_listing_stops_and_keeps_complete_files(self, tmp_path, monkeypatch):
        files = {n: EIGHT_BYTES for n in ("a.csv", "b.csv", "c.csv")}
        provider, requested = _gfz(monkeypatch, files, max_bytes=12)

        provider._download_files(
            GFZ_LISTING, str(tmp_path), show_progress=False, max_size_bytes=10_000_000
        )

        assert sorted(p.name for p in tmp_path.iterdir()) == ["a.csv"]
        # c.csv is not requested once the limit is passed
        assert not any(u.endswith("c.csv") for u in requested)

    def test_listing_raises_with_soft_limit(self, tmp_path, monkeypatch):
        files = {n: EIGHT_BYTES for n in ("a.csv", "b.csv")}
        provider, _ = _gfz(monkeypatch, files, max_bytes=12, soft=True)

        with pytest.raises(DownloadLimitReached):
            provider._download_files(
                GFZ_LISTING,
                str(tmp_path),
                show_progress=False,
                max_size_bytes=10_000_000,
            )

    def test_listing_downloads_everything_within_the_limit(self, tmp_path, monkeypatch):
        files = {n: EIGHT_BYTES for n in ("a.csv", "b.csv")}
        provider, _ = _gfz(monkeypatch, files, max_bytes=16)

        provider._download_files(
            GFZ_LISTING, str(tmp_path), show_progress=False, max_size_bytes=10_000_000
        )

        assert sorted(p.name for p in tmp_path.iterdir()) == ["a.csv", "b.csv"]

    def test_direct_file_stops_without_soft_limit(self, tmp_path, monkeypatch):
        provider, _ = _gfz(monkeypatch, {}, max_bytes=10)
        monkeypatch.setattr(
            provider,
            "_request",
            lambda url, **kw: FakeResponse(EIGHT_BYTES * 3, {"content-type": "x/zip"}),
        )

        provider._download_files(
            "https://dataservices.gfz.de/data.zip", str(tmp_path), show_progress=False
        )

        assert list(tmp_path.iterdir()) == []

    def test_direct_file_raises_with_soft_limit(self, tmp_path, monkeypatch):
        provider, _ = _gfz(monkeypatch, {}, max_bytes=10, soft=True)
        monkeypatch.setattr(
            provider,
            "_request",
            lambda url, **kw: FakeResponse(EIGHT_BYTES * 3, {"content-type": "x/zip"}),
        )

        with pytest.raises(DownloadLimitReached):
            provider._download_files(
                "https://dataservices.gfz.de/data.zip",
                str(tmp_path),
                show_progress=False,
            )


# ---------------------------------------------------------------------------
# PANGAEA
# ---------------------------------------------------------------------------


def _pangaea(monkeypatch, files, max_bytes, soft=False):
    """A PANGAEA provider whose distribution files (name -> chunks) stream from memory."""
    from geoextent.lib.content_providers.Pangaea import Pangaea

    provider = with_budget(Pangaea(), max_bytes, soft)
    provider.dataset_id = "123456"
    urls = [f"https://download.pangaea.de/{name}" for name in files]
    monkeypatch.setattr(provider, "_get_web_metadata", lambda: {"download_urls": urls})
    # no Content-Length: the size of each file is unknown
    monkeypatch.setattr(provider, "_head", lambda url, **kwargs: FakeResponse([]))
    requested = []

    def fake_get(url, **kwargs):
        requested.append(url)
        return FakeResponse(files[url.rsplit("/", 1)[-1]])

    monkeypatch.setattr(provider, "_get", fake_get)
    return provider, requested


class TestPangaeaBudget:
    def test_stops_and_keeps_complete_files(self, tmp_path, monkeypatch):
        files = {n: EIGHT_BYTES for n in ("a.csv", "b.csv", "c.csv")}
        provider, requested = _pangaea(monkeypatch, files, max_bytes=12)

        success = provider._download_files_fallback(
            str(tmp_path), max_size_bytes=10_000_000
        )

        assert success
        assert sorted(p.name for p in tmp_path.iterdir()) == ["a.csv"]
        # c.csv is not requested once the limit is passed
        assert not any(u.endswith("c.csv") for u in requested)

    def test_raises_with_soft_limit(self, tmp_path, monkeypatch):
        files = {n: EIGHT_BYTES for n in ("a.csv", "b.csv")}
        provider, _ = _pangaea(monkeypatch, files, max_bytes=12, soft=True)

        with pytest.raises(DownloadLimitReached):
            provider._download_files_fallback(str(tmp_path), max_size_bytes=10_000_000)

    def test_downloads_everything_within_the_limit(self, tmp_path, monkeypatch):
        files = {n: EIGHT_BYTES for n in ("a.csv", "b.csv")}
        provider, _ = _pangaea(monkeypatch, files, max_bytes=16)

        provider._download_files_fallback(str(tmp_path), max_size_bytes=10_000_000)

        assert sorted(p.name for p in tmp_path.iterdir()) == ["a.csv", "b.csv"]

    def test_limit_reached_in_first_file_reports_no_download(
        self, tmp_path, monkeypatch
    ):
        provider, _ = _pangaea(monkeypatch, {"a.csv": EIGHT_BYTES * 3}, max_bytes=10)

        success = provider._download_files_fallback(
            str(tmp_path), max_size_bytes=10_000_000
        )

        assert not success  # the caller falls back to the metadata
        assert list(tmp_path.iterdir()) == []

    def test_limit_passes_through_the_data_file_download(self, tmp_path, monkeypatch):
        """The broad handlers in _download_data_files must not swallow the limit."""
        import pangaeapy.pandataset

        class NoTable:
            data = None

            def __init__(self, dataset_id):
                pass

        monkeypatch.setattr(pangaeapy.pandataset, "PanDataSet", NoTable)
        provider, _ = _pangaea(
            monkeypatch, {"a.csv": EIGHT_BYTES * 3}, max_bytes=10, soft=True
        )

        with pytest.raises(DownloadLimitReached):
            provider._download_data_files(str(tmp_path), max_size_bytes=10_000_000)

    def test_table_over_the_limit_is_discarded_without_soft_limit(
        self, tmp_path, monkeypatch
    ):
        import pandas
        import pangaeapy.pandataset

        class Table:
            data = pandas.DataFrame({"lat": range(50), "lon": range(50)})

            def __init__(self, dataset_id):
                pass

        monkeypatch.setattr(pangaeapy.pandataset, "PanDataSet", Table)
        provider, _ = _pangaea(monkeypatch, {}, max_bytes=20)
        metadata_only = []
        monkeypatch.setattr(
            provider,
            "_download_metadata_only",
            lambda folder, **kwargs: metadata_only.append(folder),
        )

        provider._download_data_files(str(tmp_path), max_size_bytes=10_000_000)

        assert list(tmp_path.iterdir()) == []
        assert metadata_only == [str(tmp_path)]

    def test_table_over_the_limit_raises_with_soft_limit(self, tmp_path, monkeypatch):
        import pandas
        import pangaeapy.pandataset

        class Table:
            data = pandas.DataFrame({"lat": range(50), "lon": range(50)})

            def __init__(self, dataset_id):
                pass

        monkeypatch.setattr(pangaeapy.pandataset, "PanDataSet", Table)
        provider, _ = _pangaea(monkeypatch, {}, max_bytes=20, soft=True)

        with pytest.raises(DownloadLimitReached):
            provider._download_data_files(str(tmp_path), max_size_bytes=10_000_000)


# ---------------------------------------------------------------------------
# OSF
# ---------------------------------------------------------------------------


def _osf(monkeypatch, files, max_bytes, soft=False):
    """An OSF provider whose files (name -> chunks) are served from memory."""
    from geoextent.lib.content_providers.OSF import OSF

    provider = with_budget(OSF(), max_bytes, soft)
    provider.project_id = "abcde"
    file_info = [
        {"name": name, "url": f"https://files.osf.io/{name}", "size": 0}
        for name in files
    ]
    monkeypatch.setattr(provider, "_get_file_metadata_via_api", lambda: file_info)

    def fake_get(url, **kwargs):
        return FakeResponse(files[url.rsplit("/", 1)[-1]])

    # used by _download_file_optimized and the sequential fallback
    monkeypatch.setattr(provider, "_get_with_rate_limit", fake_get)
    monkeypatch.setattr(provider, "_get", fake_get)
    return provider


class TestOsfBudget:
    def test_api_download_stops_without_trying_osfclient(self, tmp_path, monkeypatch):
        files = {n: EIGHT_BYTES for n in ("a.csv", "b.csv", "c.csv")}
        provider = _osf(monkeypatch, files, max_bytes=12)
        osfclient_calls = []
        monkeypatch.setattr(
            provider,
            "_get_files_via_osfclient",
            lambda *args, **kwargs: osfclient_calls.append(args),
        )

        provider.download(str(tmp_path), show_progress=False, max_size_bytes=10_000_000)

        # The files download in parallel, so which one completes first varies;
        # with 8-byte files and a limit of 12 at most one can be complete, and
        # a stopped file leaves no partial file behind
        kept = list(tmp_path.iterdir())
        assert len(kept) <= 1
        assert all(p.read_bytes() == b"12345678" for p in kept)
        assert osfclient_calls == []

    def test_api_download_raises_with_soft_limit_instead_of_osfclient(
        self, tmp_path, monkeypatch
    ):
        files = {n: EIGHT_BYTES for n in ("a.csv", "b.csv")}
        provider = _osf(monkeypatch, files, max_bytes=12, soft=True)
        osfclient_calls = []
        monkeypatch.setattr(
            provider,
            "_get_files_via_osfclient",
            lambda *args, **kwargs: osfclient_calls.append(args),
        )

        with pytest.raises(DownloadLimitReached):
            provider.download(
                str(tmp_path), show_progress=False, max_size_bytes=10_000_000
            )
        assert osfclient_calls == []

    def test_sequential_fallback_stops_and_keeps_complete_files(
        self, tmp_path, monkeypatch
    ):
        from geoextent.lib.content_providers.providers import DoiProvider

        monkeypatch.delattr(DoiProvider, "_download_files_batch")
        files = {n: EIGHT_BYTES for n in ("a.csv", "b.csv", "c.csv")}
        provider = _osf(monkeypatch, files, max_bytes=12)

        provider._get_files_via_api(str(tmp_path), show_progress=False)

        assert sorted(p.name for p in tmp_path.iterdir()) == ["a.csv"]

    def test_sequential_fallback_raises_with_soft_limit(self, tmp_path, monkeypatch):
        from geoextent.lib.content_providers.providers import DoiProvider

        monkeypatch.delattr(DoiProvider, "_download_files_batch")
        files = {n: EIGHT_BYTES for n in ("a.csv", "b.csv")}
        provider = _osf(monkeypatch, files, max_bytes=12, soft=True)

        with pytest.raises(DownloadLimitReached):
            provider._get_files_via_api(str(tmp_path), show_progress=False)


def _fake_osfclient(monkeypatch, files):
    """Replace osfclient's OSF client by one serving ``files`` (name -> chunks)."""
    import osfclient

    class FakeFile:
        def __init__(self, name, chunks):
            self.name = name
            self.chunks = chunks

        def write_to(self, fp):
            # like osfclient: binary mode is required, the data arrives in chunks
            assert "b" in fp.mode
            for chunk in self.chunks:
                fp.write(chunk)

    file_objects = [FakeFile(name, chunks) for name, chunks in files.items()]

    class FakeStorage:
        files = file_objects

    class FakeProject:
        def storage(self, name):
            return FakeStorage()

    class FakeClient:
        def project(self, project_id):
            return FakeProject()

    monkeypatch.setattr(osfclient, "OSF", FakeClient)


class TestOsfclientBudget:
    def test_stops_and_keeps_complete_files(self, tmp_path, monkeypatch):
        from geoextent.lib.content_providers.OSF import OSF

        _fake_osfclient(
            monkeypatch, {n: EIGHT_BYTES for n in ("a.csv", "b.csv", "c.csv")}
        )
        provider = with_budget(OSF(), 12)
        provider.project_id = "abcde"

        downloaded = provider._get_files_via_osfclient(
            str(tmp_path), show_progress=False
        )

        assert sorted(p.name for p in tmp_path.iterdir()) == ["a.csv"]
        assert [os.path.basename(p) for p in downloaded] == ["a.csv"]

    def test_raises_with_soft_limit(self, tmp_path, monkeypatch):
        from geoextent.lib.content_providers.OSF import OSF

        _fake_osfclient(monkeypatch, {n: EIGHT_BYTES for n in ("a.csv", "b.csv")})
        provider = with_budget(OSF(), 12, soft=True)
        provider.project_id = "abcde"

        with pytest.raises(DownloadLimitReached):
            provider._get_files_via_osfclient(str(tmp_path), show_progress=False)


# ---------------------------------------------------------------------------
# MDI-DE (WFS)
# ---------------------------------------------------------------------------


class _WfsResponse:
    """The wrapper OWSLib returns from getfeature: the body is already received."""

    def __init__(self, body):
        self._body = body

    def read(self):
        return self._body


def _mdide_wfs(monkeypatch, layers, max_bytes, soft=False):
    """An MDI-DE provider whose WFS serves ``layers`` (name -> body) from memory."""
    from geoextent.lib.content_providers import MDIDE as mdide_module

    requested = []

    class FakeWfs:
        contents = {name: type("Layer", (), {"outputFormats": []})() for name in layers}
        operations = []

        def __init__(self, url=None, version=None, timeout=None):
            pass

        def getfeature(self, typename, **kwargs):
            requested.append(typename[0])
            return _WfsResponse(layers[typename[0]])

    monkeypatch.setattr(mdide_module, "WebFeatureService", FakeWfs)
    provider = with_budget(mdide_module.MDIDE(), max_bytes, soft)
    return provider, requested


WFS_RESOURCES = [{"url": "https://example.org/wfs"}]


class TestMdideWfsBudget:
    def test_stops_and_keeps_complete_layers(self, tmp_path, monkeypatch):
        layers = {name: b"12345678" for name in ("a", "b", "c")}
        provider, requested = _mdide_wfs(monkeypatch, layers, max_bytes=12)

        downloaded = provider._download_wfs_features(
            WFS_RESOURCES, str(tmp_path), show_progress=False
        )

        assert downloaded == 1
        assert [p.name for p in tmp_path.iterdir()] == ["wfs_a.gml"]
        # c is not requested once the limit is passed, and b is not written
        assert requested == ["a", "b"]

    def test_raises_with_soft_limit(self, tmp_path, monkeypatch):
        layers = {name: b"12345678" for name in ("a", "b")}
        provider, _ = _mdide_wfs(monkeypatch, layers, max_bytes=12, soft=True)

        with pytest.raises(DownloadLimitReached):
            provider._download_wfs_features(
                WFS_RESOURCES, str(tmp_path), show_progress=False
            )

    def test_downloads_everything_within_the_limit(self, tmp_path, monkeypatch):
        layers = {name: b"12345678" for name in ("a", "b")}
        provider, _ = _mdide_wfs(monkeypatch, layers, max_bytes=16)

        downloaded = provider._download_wfs_features(
            WFS_RESOURCES, str(tmp_path), show_progress=False
        )

        assert downloaded == 2
        assert sorted(p.name for p in tmp_path.iterdir()) == ["wfs_a.gml", "wfs_b.gml"]


# ---------------------------------------------------------------------------
# Providers that follow a reference to another provider (DEIMS-SDR, NFDI4Earth)
# ---------------------------------------------------------------------------


def _follow_target(monkeypatch):
    """A provider found for the followed reference, streaming from memory."""
    from geoextent.lib import extent
    from geoextent.lib.content_providers import providers
    from geoextent.lib.content_providers.providers import DoiProvider

    class Target(DoiProvider):
        name = "Target"

        def download(self, folder, **kwargs):
            file_list = [
                {"name": f"{n}.csv", "url": f"https://x/{n}.csv"} for n in "abc"
            ]
            self._download_files_batch(
                file_list, folder, show_progress=False, max_workers=1
            )

    target = Target()
    monkeypatch.setattr(
        target, "_get_with_rate_limit", lambda url, **kw: FakeResponse(EIGHT_BYTES)
    )
    monkeypatch.setattr(providers, "find_provider", lambda ref, provs: target)
    monkeypatch.setattr(extent, "_get_content_providers", lambda: [])
    return target


def _follower(kind, max_bytes, soft):
    from geoextent.lib.content_providers.DEIMSSDR import DEIMSSDR
    from geoextent.lib.content_providers.NFDI4Earth import NFDI4Earth

    return with_budget({"deims": DEIMSSDR, "nfdi": NFDI4Earth}[kind](), max_bytes, soft)


@pytest.mark.parametrize("kind", ["deims", "nfdi"])
class TestFollowedProviderBudget:
    def test_followed_provider_shares_budget_and_soft_limit(
        self, kind, tmp_path, monkeypatch
    ):
        target = _follow_target(monkeypatch)
        follower = _follower(kind, max_bytes=12, soft=False)

        follower._try_follow_reference("https://doi.org/10.1/x", str(tmp_path), {})

        assert target._download_budget is follower._download_budget
        assert target._download_size_soft_limit is False

    def test_stops_and_keeps_complete_files(self, kind, tmp_path, monkeypatch):
        _follow_target(monkeypatch)
        follower = _follower(kind, max_bytes=12, soft=False)

        result = follower._try_follow_reference(
            "https://doi.org/10.1/x", str(tmp_path), {}
        )

        assert result is not None  # the follow worked with the complete file
        assert sorted(p.name for p in tmp_path.iterdir()) == ["a.csv"]

    def test_raises_with_soft_limit_instead_of_failing_the_follow(
        self, kind, tmp_path, monkeypatch
    ):
        _follow_target(monkeypatch)
        follower = _follower(kind, max_bytes=12, soft=True)

        with pytest.raises(DownloadLimitReached):
            follower._try_follow_reference("https://doi.org/10.1/x", str(tmp_path), {})

    def test_known_size_over_the_limit_reaches_the_prompt(
        self, kind, tmp_path, monkeypatch
    ):
        from geoextent.lib.exceptions import DownloadSizeExceeded

        target = _follow_target(monkeypatch)

        def too_big(folder, **kwargs):
            raise DownloadSizeExceeded(500, 100, "Target")

        monkeypatch.setattr(target, "download", too_big)
        follower = _follower(kind, max_bytes=100, soft=True)

        with pytest.raises(DownloadSizeExceeded):
            follower._try_follow_reference("https://doi.org/10.1/x", str(tmp_path), {})

    def test_other_failures_still_only_fail_the_follow(
        self, kind, tmp_path, monkeypatch
    ):
        target = _follow_target(monkeypatch)

        def broken(folder, **kwargs):
            raise RuntimeError("repository down")

        monkeypatch.setattr(target, "download", broken)
        follower = _follower(kind, max_bytes=100, soft=True)

        result = follower._try_follow_reference(
            "https://doi.org/10.1/x", str(tmp_path), {}
        )

        assert result is None


def test_osf_reports_files_from_sub_folders_as_downloaded(tmp_path):
    """The batch download flattens ``sub/a.csv``; the report must find the file."""
    from geoextent.lib.content_providers.OSF import OSF

    provider = OSF()
    provider.project_id = "abcde"
    provider._get_with_rate_limit = lambda url, **kw: FakeResponse([b"1234"])
    file_info = [{"name": "sub/a.csv", "url": "https://files.osf.io/1", "size": 4}]

    downloaded = provider._get_files_via_api(
        str(tmp_path), show_progress=False, file_list=file_info
    )

    assert [os.path.basename(p) for p in downloaded] == ["sub_a.csv"]
    assert all(os.path.exists(p) for p in downloaded)

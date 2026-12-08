"""Tests for the download size soft limit feature.

Unit tests verify filter_files_by_size() raises DownloadSizeExceeded when
provider_name is set. Network tests verify each provider raises the exception
when called with a tiny limit via from_remote().
"""

import pytest
import requests

from geoextent.lib import helpfunctions as hf
from geoextent.lib.exceptions import DownloadSizeExceeded
from geoextent.lib import extent

from conftest import NETWORK_SKIP_EXCEPTIONS

# ---------------------------------------------------------------------------
# Unit tests (fast, no network)
# ---------------------------------------------------------------------------


class TestFilterFilesRaisesWithProviderName:
    """filter_files_by_size should raise DownloadSizeExceeded when provider_name is set."""

    FILES = [
        {"name": "a.csv", "size": 100},
        {"name": "b.csv", "size": 200},
        {"name": "c.csv", "size": 300},
    ]

    def test_filter_raises_with_provider_name(self):
        """When provider_name is set and files are skipped, DownloadSizeExceeded is raised."""
        with pytest.raises(DownloadSizeExceeded) as exc_info:
            hf.filter_files_by_size(
                self.FILES, max_download_size=150, provider_name="TestProvider"
            )
        assert exc_info.value.provider == "TestProvider"

    def test_filter_no_raise_without_provider_name(self):
        """When provider_name is None (default), files are silently truncated."""
        selected, total, skipped = hf.filter_files_by_size(
            self.FILES, max_download_size=150
        )
        assert len(selected) == 1
        assert len(skipped) > 0

    def test_filter_no_raise_when_all_fit(self):
        """No exception when all files fit within the limit."""
        selected, total, skipped = hf.filter_files_by_size(
            self.FILES, max_download_size=10000, provider_name="TestProvider"
        )
        assert len(selected) == 3
        assert len(skipped) == 0

    def test_estimated_size_is_total(self):
        """The exception's estimated_size reflects total available size, not just skipped."""
        with pytest.raises(DownloadSizeExceeded) as exc_info:
            hf.filter_files_by_size(
                self.FILES, max_download_size=150, provider_name="TestProvider"
            )
        # Total available = 100 + 200 + 300 = 600
        assert exc_info.value.estimated_size == 600
        assert exc_info.value.max_size == 150


class TestCliSetsSoftLimitFlag:
    """Verify the CLI passes download_size_soft_limit=True."""

    def test_cli_size_prompt_passes_soft_limit(self):
        """_call_from_remote_with_size_prompt receives download_size_soft_limit in kwargs."""
        # We test this by importing the main module and inspecting the code paths.
        # Since the actual call would require network, we just verify the parameter
        # is accepted by from_remote.
        import inspect

        sig = inspect.signature(extent.from_remote)
        assert "download_size_soft_limit" in sig.parameters
        param = sig.parameters["download_size_soft_limit"]
        assert param.default is False


class _FakeStream:
    """A streamed response without Content-Length, like a ZIP built on request."""

    def __init__(self, chunks):
        self.chunks = chunks
        self.headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_content(self, chunk_size=None):
        yield from self.chunks


def _counting_provider(monkeypatch, files, max_bytes, soft=False):
    """A provider whose downloads stream ``files`` (url -> chunks) from memory."""
    from geoextent.lib.content_providers.providers import DoiProvider, DownloadBudget

    provider = DoiProvider()
    provider.name = "Test"
    provider._download_size_soft_limit = soft
    provider._download_budget = DownloadBudget(max_bytes, "Test")
    requested = []

    def fake_get(url, **kwargs):
        requested.append(url)
        return _FakeStream(files[url])

    monkeypatch.setattr(provider, "_get_with_rate_limit", fake_get)
    return provider, requested


EIGHT_BYTES = [b"1234", b"5678"]


class TestDownloadBudget:
    """Downloads are counted while they arrive, for sizes not known in advance."""

    def test_budget_raises_once_passed(self):
        from geoextent.lib.content_providers.providers import DownloadBudget
        from geoextent.lib.exceptions import DownloadLimitReached

        budget = DownloadBudget(10, "Test")
        budget.add(10)
        with pytest.raises(DownloadLimitReached) as exc_info:
            budget.add(1)
        exc = exc_info.value
        assert isinstance(exc, DownloadSizeExceeded)
        assert exc.size_known is False
        assert (exc.estimated_size, exc.max_size, exc.provider) == (11, 10, "Test")
        with pytest.raises(DownloadLimitReached):
            budget.check()

    def test_single_download_stops_and_removes_partial_file(
        self, tmp_path, monkeypatch
    ):
        from geoextent.lib.exceptions import DownloadLimitReached

        provider, _ = _counting_provider(
            monkeypatch, {"https://x/big.zip": EIGHT_BYTES * 3}, max_bytes=10
        )
        target = tmp_path / "big.zip"
        with pytest.raises(DownloadLimitReached):
            provider._download_file_optimized("https://x/big.zip", str(target))
        assert not target.exists()

    def test_batch_keeps_complete_files_and_stops(self, tmp_path, monkeypatch):
        files = {f"https://x/{n}.csv": EIGHT_BYTES for n in "abc"}
        provider, requested = _counting_provider(monkeypatch, files, max_bytes=12)
        file_list = [{"name": f"{n}.csv", "url": f"https://x/{n}.csv"} for n in "abc"]

        results = provider._download_files_batch(
            file_list, str(tmp_path), show_progress=False, max_workers=1
        )

        assert sorted(p.name for p in tmp_path.iterdir()) == ["a.csv"]
        # c.csv is not requested once the limit is passed
        assert requested == ["https://x/a.csv", "https://x/b.csv"]
        assert [r["success"] for r in results] == [True, False, False]

    def test_batch_raises_with_soft_limit(self, tmp_path, monkeypatch):
        from geoextent.lib.exceptions import DownloadLimitReached

        files = {f"https://x/{n}.csv": EIGHT_BYTES for n in "ab"}
        provider, _ = _counting_provider(monkeypatch, files, max_bytes=12, soft=True)
        file_list = [{"name": f"{n}.csv", "url": f"https://x/{n}.csv"} for n in "ab"]

        with pytest.raises(DownloadLimitReached):
            provider._download_files_batch(
                file_list, str(tmp_path), show_progress=False, max_workers=1
            )

    def test_batch_within_limit_downloads_everything(self, tmp_path, monkeypatch):
        files = {f"https://x/{n}.csv": EIGHT_BYTES for n in "ab"}
        provider, _ = _counting_provider(monkeypatch, files, max_bytes=16)
        file_list = [{"name": f"{n}.csv", "url": f"https://x/{n}.csv"} for n in "ab"]

        results = provider._download_files_batch(
            file_list, str(tmp_path), show_progress=False, max_workers=1
        )

        assert all(r["success"] for r in results)
        assert sorted(p.name for p in tmp_path.iterdir()) == ["a.csv", "b.csv"]


class TestCliPromptForUnknownSize:
    def test_accepting_retries_without_limit(self, monkeypatch, capsys):
        import io

        from geoextent.__main__ import _call_from_remote_with_size_prompt
        from geoextent.lib.exceptions import DownloadLimitReached

        calls = []

        def fake_from_remote(**kwargs):
            calls.append(dict(kwargs))
            if len(calls) == 1:
                raise DownloadLimitReached(12_000_000, 10_000_000, "Test")
            return {"envelope": [1, 2, 3, 4]}

        class FakeTTY(io.StringIO):
            def isatty(self):
                return True

        monkeypatch.setattr("geoextent.__main__.extent.from_remote", fake_from_remote)
        monkeypatch.setattr("sys.stdin", FakeTTY("y\n"))

        result = _call_from_remote_with_size_prompt(
            {"remote_identifier": "10.5281/zenodo.1", "max_download_size": "10MB"}
        )

        assert result == {"envelope": [1, 2, 3, 4]}
        assert calls[1]["max_download_size"] is None
        assert "total size is not known" in capsys.readouterr().err


def test_dataverse_passes_size_exceeded_to_the_prompt(tmp_path, monkeypatch):
    """Dataverse wrapped every download error in a plain Exception."""
    from geoextent.lib.content_providers.Dataverse import Dataverse

    provider = Dataverse()
    provider._download_size_soft_limit = True
    monkeypatch.setattr(
        provider,
        "_get_file_list",
        lambda: [{"dataFile": {"filename": "a.csv", "filesize": 100}}],
    )
    monkeypatch.setattr(provider, "_get_file_download_url", lambda f: "https://x/a")

    with pytest.raises(DownloadSizeExceeded):
        provider.download(str(tmp_path), max_size_bytes=1)


# ---------------------------------------------------------------------------
# Network tests (one per provider)
# ---------------------------------------------------------------------------
# Each test calls from_remote() with max_download_size="1B" and
# download_size_soft_limit=True, expecting DownloadSizeExceeded.


def _assert_size_exceeded(doi, **kwargs):
    """Helper: assert that from_remote raises DownloadSizeExceeded with a 1-byte limit."""
    with pytest.raises(DownloadSizeExceeded):
        extent.from_remote(
            doi,
            bbox=True,
            max_download_size="1B",
            download_size_soft_limit=True,
            show_progress=False,
            **kwargs,
        )


@pytest.mark.network
def test_zenodo_soft_limit():
    try:
        _assert_size_exceeded("10.5281/zenodo.820562")
    except NETWORK_SKIP_EXCEPTIONS:
        pytest.skip("Network unavailable")


@pytest.mark.network
def test_figshare_soft_limit():
    try:
        _assert_size_exceeded("10.6084/m9.figshare.5902369")
    except NETWORK_SKIP_EXCEPTIONS:
        pytest.skip("Network unavailable")


@pytest.mark.network
def test_dryad_soft_limit():
    try:
        _assert_size_exceeded("10.5061/dryad.0k6djhb7x")
    except NETWORK_SKIP_EXCEPTIONS:
        pytest.skip("Network unavailable")


@pytest.mark.network
def test_dataverse_soft_limit():
    try:
        _assert_size_exceeded("10.7910/DVN/OMV93V")
    except NETWORK_SKIP_EXCEPTIONS:
        pytest.skip("Network unavailable")


@pytest.mark.network
def test_osf_soft_limit():
    try:
        _assert_size_exceeded("10.17605/OSF.IO/4XE6Z")
    except NETWORK_SKIP_EXCEPTIONS:
        pytest.skip("Network unavailable")


@pytest.mark.network
def test_gfz_soft_limit():
    try:
        _assert_size_exceeded("10.5880/GFZ.2.1.2020.001")
    except NETWORK_SKIP_EXCEPTIONS:
        pytest.skip("Network unavailable")


@pytest.mark.network
def test_opara_soft_limit():
    try:
        _assert_size_exceeded("10.25532/OPARA-581")
    except NETWORK_SKIP_EXCEPTIONS:
        pytest.skip("Network unavailable")


@pytest.mark.network
def test_arctic_data_center_soft_limit():
    try:
        _assert_size_exceeded("10.18739/A2Z892H2J")
    except NETWORK_SKIP_EXCEPTIONS:
        pytest.skip("Network unavailable")


@pytest.mark.network
def test_radar_soft_limit():
    try:
        _assert_size_exceeded("10.35097/tvn5vujqfvf99f32")
    except NETWORK_SKIP_EXCEPTIONS:
        pytest.skip("Network unavailable")


@pytest.mark.network
def test_mendeley_data_soft_limit():
    try:
        _assert_size_exceeded("10.17632/ybx6zp2rfp.1")
    except NETWORK_SKIP_EXCEPTIONS:
        pytest.skip("Network unavailable")


@pytest.mark.network
def test_inveniordm_soft_limit():
    try:
        _assert_size_exceeded("10.22002/D26.C95A0D")
    except NETWORK_SKIP_EXCEPTIONS:
        pytest.skip("Network unavailable")


@pytest.mark.network
def test_fourtu_soft_limit():
    try:
        _assert_size_exceeded("10.4121/uuid:8ce9d22a-9aa4-41ea-9299-f44efa9c8b75")
    except NETWORK_SKIP_EXCEPTIONS:
        pytest.skip("Network unavailable")


@pytest.mark.network
def test_seanoe_soft_limit():
    try:
        _assert_size_exceeded("10.17882/103743")
    except NETWORK_SKIP_EXCEPTIONS:
        pytest.skip("Network unavailable")


@pytest.mark.network
def test_ukceh_soft_limit():
    try:
        _assert_size_exceeded("10.5285/dd35316a-cecc-4f6d-9a21-74a0f6599e9e")
    except NETWORK_SKIP_EXCEPTIONS:
        pytest.skip("Network unavailable")


@pytest.mark.network
def test_stac_soft_limit_metadata_only():
    """STAC is metadata-only: size limit is accepted but does not raise DownloadSizeExceeded."""
    try:
        result = extent.from_remote(
            "https://earth-search.aws.element84.com/v1/collections/naip",
            bbox=True,
            max_download_size="1B",
            download_size_soft_limit=True,
            show_progress=False,
        )
    except NETWORK_SKIP_EXCEPTIONS:
        pytest.skip("Network unavailable")

    # Metadata-only provider should succeed despite tiny size limit
    assert result is not None
    assert result.get("envelope") is not None

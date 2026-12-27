"""Archives are unpacked into a temporary folder that is deleted afterwards (#163)."""

import errno
import io
import os
import shutil
import tarfile
import tempfile
import threading
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path

import pytest

from geoextent.lib import extent, handle_csv
from geoextent.lib import helpfunctions as hf

CSV_A = b"latitude,longitude,date\n52.0,7.0,2020-01-01\n53.0,8.0,2020-02-01\n"
CSV_B = b"latitude,longitude,date\n10.0,20.0,2021-01-01\n11.0,21.0,2021-02-01\n"
ENVELOPE_A = pytest.approx([52.0, 7.0, 53.0, 8.0])
ENVELOPE_AB = pytest.approx([10.0, 7.0, 53.0, 21.0])


def zip_bytes(members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def tar_bytes(members):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, content in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def snapshot(folder):
    """The paths below ``folder`` with the content of the files."""
    return {
        str(p.relative_to(folder)): p.read_bytes() if p.is_file() else None
        for p in Path(folder).rglob("*")
    }


@pytest.fixture
def data(tmp_path):
    """The user's folder."""
    folder = tmp_path / "data"
    folder.mkdir()
    return folder


@pytest.fixture
def temp(tmp_path, monkeypatch):
    """The temporary folder of the system."""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def extract(path, **kwargs):
    options = {"bbox": True, "tbox": True, "details": True, "show_progress": False}
    return extent.from_directory(str(path), **{**options, **kwargs})


@contextmanager
def leaves_no_trace(data, temp):
    before = snapshot(data)
    yield
    assert snapshot(data) == before
    assert list(temp.iterdir()) == []


def test_second_run_gives_the_same_result(data, temp):
    (data / "a.zip").write_bytes(zip_bytes({"a.csv": CSV_A}))
    with leaves_no_trace(data, temp):
        first = extract(data)
    with leaves_no_trace(data, temp):
        second = extract(data)
    assert first == second
    assert list(first["details"]) == ["a.zip"]
    assert first["envelope"] == ENVELOPE_A


INNER = zip_bytes({"b.csv": CSV_B})
LAYOUTS = {
    "zip": {"a.zip": zip_bytes({"a.csv": CSV_A, "b.csv": CSV_B})},
    "tar": {"a.tar.gz": tar_bytes({"a.csv": CSV_A, "sub/b.csv": CSV_B})},
    "two archives": {"a.zip": zip_bytes({"a.csv": CSV_A}), "b.zip": INNER},
    "archive in archive": {"a.zip": zip_bytes({"a.csv": CSV_A, "x/b.zip": INNER})},
    "tar in zip": {
        "a.zip": zip_bytes({"a.csv": CSV_A, "b.tgz": tar_bytes({"b.csv": CSV_B})})
    },
    "subfolder": {"a.csv": CSV_A, "sub/deep/b.zip": INNER},
}


@pytest.mark.parametrize(
    "layout, workers", [*((layout, 1) for layout in LAYOUTS), ("zip", 2)]
)
def test_input_folder_is_unchanged(data, temp, layout, workers):
    for name, content in LAYOUTS[layout].items():
        path = data / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    with leaves_no_trace(data, temp):
        assert extract(data, workers=workers)["envelope"] == ENVELOPE_AB


@pytest.mark.parametrize("layout", ["zip", "tar", "archive in archive", "tar in zip"])
def test_archive_as_input(data, temp, layout):
    ((name, content),) = LAYOUTS[layout].items()
    (data / name).write_bytes(content)
    with leaves_no_trace(data, temp):
        result = extract(data / name)
    assert result["format"] == "archive"
    assert result["envelope"] == ENVELOPE_AB


def test_warning_names_the_archive_member(data, temp, caplog):
    caplog.set_level("WARNING", logger="geoextent")
    path = data / "points.zip"
    path.write_bytes(zip_bytes({"bad.csv": b"latitude,longitude\n52,7\n53,8\n"}))
    with leaves_no_trace(data, temp):
        assert extract(path)["envelope"] == ENVELOPE_A
    assert f"{path / 'bad.csv'} has no TemporalExtent" in caplog.text
    assert str(temp) not in caplog.text


def test_warning_names_nested_archives(data, temp, caplog, monkeypatch):
    caplog.set_level("WARNING", logger="geoextent")
    monkeypatch.chdir(data)
    inner = zip_bytes({"good.csv": CSV_A, "bad.csv": b"latitude,longitude\n52,7\n"})
    path = Path("outer.zip")
    path.write_bytes(zip_bytes({"sub/inner.zip": inner}))
    with leaves_no_trace(data, temp):
        extract(path, workers=2)
    assert str(path / "sub" / "inner.zip" / "bad.csv") in caplog.text
    assert str(temp) not in caplog.text


def test_merge_warning_names_the_archive(data, temp, caplog):
    caplog.set_level("WARNING", logger="geoextent")
    path = data / "empty.zip"
    path.write_bytes(zip_bytes({"notes.txt": b"No coordinates here"}))
    extract(path)
    assert f"The archive {path} has no identifiable bbox" in caplog.text
    assert str(temp) not in caplog.text


def test_read_only_folder(data, temp):
    """Root and Windows can write here nevertheless, but must not do so."""
    (data / "a.zip").write_bytes(zip_bytes({"a.csv": CSV_A}))
    data.chmod(0o555)
    try:
        with leaves_no_trace(data, temp):
            assert extract(data)["envelope"] == ENVELOPE_A
            assert extract(data / "a.zip")["envelope"] == ENVELOPE_A
    finally:
        data.chmod(0o755)


def test_read_only_members_are_deleted(data, temp):
    path = data / "a.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for name, mode, content in [
            ("sub/", 0o40555, b""),
            ("sub/a.csv", 0o100444, CSV_A),
        ]:
            info = zipfile.ZipInfo(name)
            info.create_system = 3  # Unix
            info.external_attr = mode << 16
            archive.writestr(info, content)

    assert extract(path)["envelope"] == ENVELOPE_A
    assert list(temp.iterdir()) == []


def test_leftover_folder_of_an_earlier_version_is_kept(data, temp):
    leftover = data / "a.zip_6babef1e-850a-47ad-9ce2-4c04ee05de73"
    leftover.mkdir()
    (leftover / "b.csv").write_bytes(CSV_B)
    (data / "a.zip").write_bytes(zip_bytes({"a.csv": CSV_A}))
    with leaves_no_trace(data, temp):
        assert sorted(extract(data)["details"]) == ["a.zip", leftover.name]


def test_unsafe_member_is_not_written(data, temp, tmp_path, caplog):
    (data / "a.tar.gz").write_bytes(
        tar_bytes({"../../evil.csv": CSV_B, "../evil.csv": CSV_B, "a.csv": CSV_A})
    )
    with caplog.at_level("WARNING", logger="geoextent"):
        assert extract(data)["envelope"] == ENVELOPE_A
    assert "../evil.csv" in caplog.text
    assert list(tmp_path.rglob("evil.csv")) == []


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such permission bits")
def test_folder_is_private(data, temp, monkeypatch):
    modes = []
    from_file = extent.from_file

    def spy(path, **kwargs):
        modes.append([p.stat().st_mode & 0o777 for p in temp.iterdir()])
        return from_file(path, **kwargs)

    monkeypatch.setattr(extent, "from_file", spy)
    # The archive wants to open its folder to everyone
    path = data / "a.tar"
    with tarfile.open(path, "w") as archive:
        info = tarfile.TarInfo(".")
        info.type, info.mode = tarfile.DIRTYPE, 0o777
        archive.addfile(info)
        info = tarfile.TarInfo("a.csv")
        info.size = len(CSV_A)
        archive.addfile(info, io.BytesIO(CSV_A))
    extract(path)
    assert modes == [[0o700]]


class TestEarlyEnd:
    @pytest.fixture
    def archive(self, data):
        path = data / "a.zip"
        path.write_bytes(
            zip_bytes({"a.csv": CSV_A, "b.csv": CSV_B, "c.zip": INNER, "d.csv": CSV_B})
        )
        return path

    def test_extraction_raises(self, data, temp, archive, monkeypatch):
        unpacked = []
        filters = extent.logger.filters.copy()

        def fail(path, **kwargs):
            unpacked.append(Path(path).exists())
            raise RuntimeError("broken file")

        monkeypatch.setattr(extent, "from_file", fail)
        with leaves_no_trace(data, temp):
            with pytest.raises(RuntimeError, match="broken file"):
                extract(data)
        assert unpacked == [True]
        assert extent.logger.filters == filters

    @pytest.mark.parametrize("workers", [1, 2])
    def test_timeout(self, data, temp, archive, monkeypatch, workers):
        """The folder is there until the last file has been read."""
        existed = []
        from_file = extent.from_file

        def slow(path, **kwargs):
            time.sleep(0.2)
            existed.append(Path(path).exists())
            return from_file(path, **kwargs)

        monkeypatch.setattr(extent, "from_file", slow)
        with leaves_no_trace(data, temp):
            result = extract(archive, timeout=0.1, workers=workers)
        assert result["timeout"] == 0.1
        read = len(existed)
        time.sleep(0.3)
        assert len(existed) == read
        assert all(existed)

    def test_failing_callback_waits_for_the_threads(self, temp, archive, monkeypatch):
        """The time range is still being read when the callback fails."""
        reading = threading.Event()
        existed = []

        def slow(path, *args, **kwargs):
            reading.set()
            time.sleep(0.3)
            existed.append(Path(path).exists())

        def callback(event):
            if event.phase.name == "SPATIAL":
                reading.wait(5)
                raise RuntimeError("callback")

        monkeypatch.setattr(handle_csv, "get_temporal_extent", slow)
        from_file = extent.from_file
        monkeypatch.setattr(
            extent,
            "from_file",
            lambda path, **kw: from_file(path, progress_callback=callback, **kw),
        )
        with pytest.raises(RuntimeError, match="callback"):
            extract(archive)
        assert existed == [True]
        assert list(temp.iterdir()) == []


def test_folder_is_deleted_before_the_placename_lookup(data, temp, monkeypatch):
    """The lookup can take long, and the unpacked files can be large."""
    during_lookup = []
    monkeypatch.setattr(
        extent,
        "_apply_placename",
        lambda *args: during_lookup.append(list(temp.iterdir())),
    )
    (data / "a.zip").write_bytes(zip_bytes({"a.csv": CSV_A}))
    extract(data / "a.zip", placename="nominatim")
    assert during_lookup == [[]]


@pytest.mark.parametrize("error", [PermissionError("in use"), RecursionError()])
def test_undeletable_folder_gives_a_warning(data, temp, monkeypatch, caplog, error):
    """As on Windows while another program reads a file in it."""

    def fail(*args, **kwargs):
        raise error

    (data / "a.zip").write_bytes(zip_bytes({"a.csv": CSV_A}))
    with monkeypatch.context() as patch, caplog.at_level("WARNING", logger="geoextent"):
        patch.setattr(shutil, "rmtree", fail)
        assert extract(data)["envelope"] == ENVELOPE_A
    (leftover,) = temp.iterdir()
    assert str(leftover) in caplog.text


@pytest.mark.skipif(
    not os.path.isdir("/proc/self/fd"), reason="needs /proc to list the open files"
)
@pytest.mark.parametrize("convex_hull", [False, True])
def test_no_file_is_open_when_the_folder_is_deleted(
    data, temp, monkeypatch, convex_hull
):
    """Windows cannot delete open files."""
    names = [
        "geojson/muenster_ring_zeit.geojson",
        "tif/wf_100m_klas.tif",
        "csv/cities_NL.csv",
        "geopackage/nc.gpkg",
        "shapefile/gis_osm_buildings_a_free_1.shp",
        "zarr/wgs84_v2.zarr",
        "gdb/points_muenster.gdb",
        "nc/zeroes.nc",
    ]
    path = data / "a.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for name in names:
            source = Path("tests/testdata", name)
            if name.endswith(".shp"):
                files = source.parent.glob(f"{source.stem}.*")
            else:
                files = source.rglob("*") if source.is_dir() else [source]
            for file in files:
                archive.write(file, file.relative_to(source.parent))

    open_files = []
    rmtree = shutil.rmtree

    def spy(folder, *args, **kwargs):
        for fd in os.listdir("/proc/self/fd"):
            try:
                target = os.readlink(f"/proc/self/fd/{fd}")
            except OSError:
                continue
            if target.startswith(str(temp)):
                open_files.append(target)
        return rmtree(folder, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "rmtree", spy)
        result = extract(data, convex_hull=convex_hull)
    details = result["details"]["a.zip"]["details"]
    assert len([d for d in details.values() if d and "envelope" in d]) >= 6
    assert open_files == []
    assert list(temp.iterdir()) == []


class TestIncompleteArchive:
    """What cannot be unpacked is missing in the result, so there is a warning."""

    @pytest.mark.parametrize(
        "name, content",
        [
            ("broken.zip", b"This is not a ZIP file"),
            ("broken.tar.gz", tar_bytes({"b.csv": CSV_B})[:60]),
        ],
        ids=["zip", "tar.gz"],
    )
    def test_broken_archive(self, data, temp, caplog, name, content):
        (data / "a.zip").write_bytes(zip_bytes({"a.csv": CSV_A}))
        (data / name).write_bytes(content)
        with leaves_no_trace(data, temp):
            assert extract(data)["envelope"] == ENVELOPE_A
        assert caplog.text.count("Could not unpack") == 1
        assert f"Could not unpack all of {data / name}" in caplog.text

    def test_full_temporary_folder(self, data, temp, caplog, monkeypatch):
        def extractall(self, path, **kwargs):
            self.extract("a.csv", path, filter="data")
            raise OSError(errno.ENOSPC, "No space left on device")

        monkeypatch.setattr(tarfile.TarFile, "extractall", extractall)
        path = data / "a.tar.gz"
        path.write_bytes(tar_bytes({"a.csv": CSV_A, "b.csv": CSV_B}))
        with leaves_no_trace(data, temp):
            assert extract(path)["envelope"] == ENVELOPE_A
        assert f"Could not unpack all of {path}" in caplog.text
        assert "No space left on device" in caplog.text
        assert "TMPDIR" in caplog.text

    def test_no_warning_for_a_complete_archive(self, data, temp, caplog):
        (data / "a.zip").write_bytes(zip_bytes({"a.csv": CSV_A}))
        (data / "b.tar.gz").write_bytes(tar_bytes({"b.csv": CSV_B}))
        assert extract(data)["envelope"] == ENVELOPE_AB
        assert "Could not unpack" not in caplog.text


class TestRepositoryDownload:
    """The download folder already belongs to geoextent."""

    @pytest.fixture(autouse=True)
    def zenodo(self, monkeypatch):
        from geoextent.lib.content_providers.Zenodo import Zenodo

        content = LAYOUTS["archive in archive"]["a.zip"]
        files = [{"name": "a.zip", "url": "https://x/a.zip", "size": len(content)}]

        def fake_download(self, url, filepath, *args, **kwargs):
            Path(filepath).write_bytes(content)
            return len(content)

        monkeypatch.setattr(Zenodo, "_get_metadata", lambda self: {})
        monkeypatch.setattr(Zenodo, "_get_files_info", lambda self, record: files)
        monkeypatch.setattr(Zenodo, "_download_file_optimized", fake_download)

    def run(self, **kwargs):
        return extent.from_remote(
            "https://zenodo.org/records/820562",
            bbox=True,
            show_progress=False,
            **kwargs,
        )

    def test_everything_is_deleted(self, temp):
        assert self.run()["envelope"] == ENVELOPE_AB
        assert list(temp.iterdir()) == []

    @pytest.mark.parametrize("metadata_first", [False, True])
    def test_undeletable_folder_gives_a_warning(
        self, temp, monkeypatch, caplog, metadata_first
    ):
        from geoextent.lib.content_providers.Zenodo import Zenodo

        monkeypatch.setattr(Zenodo, "supports_metadata_extraction", False)

        def fail(*args, **kwargs):
            raise PermissionError("in use")

        with monkeypatch.context() as patch, caplog.at_level("WARNING"):
            patch.setattr(shutil, "rmtree", fail)
            result = self.run(metadata_first=metadata_first)
        assert result["envelope"] == ENVELOPE_AB
        (leftover,) = temp.iterdir()
        assert str(leftover) in caplog.text

    def test_keep_files_keeps_the_unpacked_files(self, temp):
        assert self.run(keep_files=True)["envelope"] == ENVELOPE_AB
        (kept,) = temp.iterdir()
        assert kept.name.startswith("geoextent_keep_")
        assert sorted(p.name for p in kept.rglob("*") if p.is_file()) == [
            "a.csv",
            "a.zip",
            "b.csv",
            "b.zip",
        ]


def test_extract_archive_unpacks_next_to_the_archive_by_default(data, temp):
    path = data / "a.zip"
    path.write_bytes(zip_bytes({"a.csv": CSV_A}))
    folder = hf.extract_archive(path)
    assert folder.parent == data
    assert (folder / "a.csv").read_bytes() == CSV_A
    assert list(temp.iterdir()) == []

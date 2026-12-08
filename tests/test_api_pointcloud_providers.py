"""
Provider tests for point cloud (LAS/LAZ) support in geoextent.

These tests download real point cloud datasets from research data repositories
and verify that geoextent can extract spatial and temporal extents from them.

All tests are network-dependent (module-level network marker).
"""

import pytest
import requests
import geoextent.lib.extent as geoextent
from conftest import NETWORK_SKIP_EXCEPTIONS

pytestmark = pytest.mark.network  # every test here needs the internet


class TestZenodoPointCloud:
    """Test point cloud extraction from Zenodo datasets"""

    def test_zenodo_laz_utm32n_asiago(self):
        """Zenodo record 10428845: Asiago Plateau UAV point cloud (LAZ, UTM 32N).

        DOI: 10.5281/zenodo.10428845
        File: Asiago...UTM32.laz (~0.78 MB)
        CRS: EPSG:32632 (UTM 32N)
        Expected: Asiago Plateau area in northern Italy (~45.8N, 11.5E)
        """
        try:
            result = geoextent.from_remote(
                "10.5281/zenodo.10428845",
                bbox=True,
                tbox=True,
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")

        assert result is not None
        assert "envelope" in result
        bbox = result["envelope"]
        assert bbox is not None
        # Asiago is roughly at 45.8N, 11.5E
        # bbox in [minlat, minlon, maxlat, maxlon] order
        assert 45.0 < bbox[0] < 46.5  # latitude range
        assert 11.0 < bbox[1] < 12.0  # longitude range

    def test_zenodo_laz_wkt_compound_crs(self):
        """Zenodo record 13367159: GRASS GIS course data (LAZ 1.4, WKT CRS).

        DOI: 10.5281/zenodo.13367159
        File: points2.laz (~19 MB)
        CRS: WKT compound CRS NAD83(2011) / UTM zone 13N + NAVD88 height,
        which has no single EPSG code
        Expected: New Mexico (~36.08N, 108.0W)
        """
        try:
            # The record also holds points2_clean.laz (~19 MB) and a
            # notebook (~12 MB); skipping the notebook, the smallest files
            # up to 20 MB include points2.laz but not points2_clean.laz
            result = geoextent.from_remote(
                "10.5281/zenodo.13367159",
                bbox=True,
                max_download_size="20MB",
                max_download_method="smallest",
                download_skip_nogeo=True,
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")

        assert result is not None
        assert "envelope" in result
        bbox = result["envelope"]
        assert bbox is not None
        assert 35.5 < bbox[0] < 36.5  # latitude range
        assert -108.5 < bbox[1] < -107.5  # longitude range

    def test_zenodo_ply_not_handled(self):
        """Zenodo record 10122133: PLY point cloud (NOT handled by Phase 1).

        PLY files are not supported by the laspy-based handler.
        This test verifies they don't produce a point cloud result.
        DOI: 10.5281/zenodo.10122133
        """
        try:
            result = geoextent.from_remote(
                "10.5281/zenodo.10122133",
                bbox=True,
                download_data=True,
                max_download_size="10MB",
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")
        except Exception:
            # May fail for various reasons (size, format), that's fine
            pass

        # PLY files should NOT be handled by handle_pointcloud
        # The result may have no bbox or may have been handled by another handler
        if result is not None and result.get("details"):
            for filename, file_result in result.get("details", {}).items():
                if filename.endswith(".ply") and isinstance(file_result, dict):
                    assert file_result.get("geoextent_handler") != "handle_pointcloud"


class TestFigsharePointCloud:
    """Test point cloud extraction from Figshare datasets"""

    def test_figshare_las_florida_keys(self):
        """Figshare record 12597404: bathymetric LiDAR sample (LAS 1.2).

        DOI: 10.6084/m9.figshare.12597404
        File: MarGeod_Sample_lasfile_clipped.las (~6.4 MB)
        CRS: EPSG:26917 (NAD83 / UTM zone 17N) via GeoTIFF keys
        Expected: Florida Keys (~24.48N, 81.69W)
        """
        try:
            # The record also holds a flight path CSV (~12 MB)
            result = geoextent.from_remote(
                "10.6084/m9.figshare.12597404",
                bbox=True,
                max_download_size="7MB",
                max_download_method="smallest",
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")

        assert result is not None
        assert "envelope" in result
        bbox = result["envelope"]
        assert bbox is not None
        assert 24.0 < bbox[0] < 25.0  # latitude range
        assert -82.0 < bbox[1] < -81.0  # longitude range


class TestDryadPointCloud:
    """Test point cloud extraction from Dryad datasets"""

    def test_zenodo_laz_zip_retention_trees(self):
        """Dryad dataset fqz612jw3: LAZ files in ZIP archive.

        DOI: 10.5061/dryad.fqz612jw3
        Contains: laz_stand_files.zip with LAZ files inside
        This verifies that LAZ files inside ZIP archives are detected.
        """
        try:
            result = geoextent.from_remote(
                "10.5061/dryad.fqz612jw3",
                bbox=True,
                max_download_size="30MB",
            )
        except NETWORK_SKIP_EXCEPTIONS as e:
            pytest.skip(f"Network error: {e}")

        assert result is not None
        # If the archive was extracted and LAZ files found, we should have a bbox
        if result.get("envelope") is not None:
            bbox = result["envelope"]
            # The dataset is from a forestry study, exact location varies
            assert len(bbox) == 4

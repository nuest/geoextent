import geoextent.lib.extent as geoextent
from geoextent.__main__ import get_arg_parser
from help_functions_test import tolerance
import pytest


def test_geotiff_extract_bbox():
    result = geoextent.from_file("tests/testdata/tif/wf_100m_klas.tif", bbox=True)
    assert "envelope" in result

    assert result["envelope"] == pytest.approx(
        [50.310251, 5.915300, 52.530775, 9.468398], abs=tolerance
    )


def test_geotiff_extract_time():
    result = geoextent.from_file("tests/testdata/tif/wf_100m_klas.tif", tbox=True)
    assert "temporal_extent" not in result


def test_geotiff_crs_used():
    result = geoextent.from_file("tests/testdata/tif/wf_100m_klas.tif", bbox=True)


def test_ungeoreferenced_raster_skipped_by_default():
    """Test that raster files with pixel-based coordinates are skipped.

    A GeoTIFF without CRS and with pixel coordinates (0, 0, 500, 500)
    which are outside valid WGS84 bounds should be rejected.
    """
    import tempfile
    import os
    import numpy as np
    from osgeo import gdal

    with tempfile.NamedTemporaryFile(suffix=".tif", delete=False) as f:
        tmp_path = f.name

    try:
        driver = gdal.GetDriverByName("GTiff")
        ds = driver.Create(tmp_path, 500, 500, 1, gdal.GDT_Byte)
        # Default geotransform: (0, 1, 0, 0, 0, 1) → pixel coordinates [0, 0, 500, 500]
        # These exceed WGS84 bounds and should be rejected
        ds.GetRasterBand(1).WriteArray(np.zeros((500, 500), dtype=np.uint8))
        ds = None

        result = geoextent.from_file(tmp_path, bbox=True)
        # Should return no bbox since pixel coords are outside WGS84 bounds
        assert result is None or "bbox" not in result
    finally:
        os.unlink(tmp_path)


def _raster_without_crs(path, geotransform):
    from osgeo import gdal

    ds = gdal.GetDriverByName("GTiff").Create(str(path), 10, 10, 1, gdal.GDT_Byte)
    ds.SetGeoTransform(geotransform)
    return str(path)


def test_raster_without_crs_within_wgs84_bounds(tmp_path):
    """Coordinates that fit WGS84 are read as such, e.g. of world files."""
    path = _raster_without_crs(tmp_path / "a.tif", [10.0, 0.1, 0, 51.0, 0, -0.1])
    result = geoextent.from_file(path, bbox=True)
    assert result["envelope"] == pytest.approx([50.0, 10.0, 51.0, 11.0])


def test_raster_without_crs_outside_wgs84_bounds(tmp_path, caplog):
    """The warning does not recommend the removed --assume-wgs84 (issue #160)."""
    path = _raster_without_crs(tmp_path / "a.tif", [350.0, 1, 0, 51.0, 0, -0.1])
    result = geoextent.from_file(path, bbox=True)
    assert result is None or "envelope" not in result
    assert "outside valid WGS84 bounds" in caplog.text
    assert "assume" not in caplog.text


def test_assume_wgs84_is_removed():
    """The option had no effect (issue #160)."""
    path = "tests/testdata/tif/tif_no_temporal.tif"
    with pytest.raises(TypeError, match="assume_wgs84"):
        geoextent.from_file(path, bbox=True, assume_wgs84=True)
    assert "--assume-wgs84" not in get_arg_parser().format_help()


# Issue #134: geographic (EPSG:4326) rasters must not get lon/lat swapped.
# Expected envelopes in native EPSG:4326 order [minlat, minlon, maxlat, maxlon],
# taken from `gdalinfo` (wgs84Extent) of each file.
@pytest.mark.parametrize(
    "path,expected",
    [
        ("tests/testdata/tif/tif_no_temporal.tif", [54.5, 12.0, 55.5, 13.0]),
        ("tests/testdata/tif/tif_acq_datetime.tif", [3.0, -73.5, 4.0, -72.5]),
        # |lon| > 90: was skipped as "outside valid WGS84 ranges" before the fix
        ("tests/testdata/tif/tif_both_tifftag_and_acq.tif", [-9.0, 115.0, -8.0, 116.0]),
    ],
)
def test_geographic_raster_envelope(path, expected):
    result = geoextent.from_file(path, bbox=True)
    assert result["envelope"] == pytest.approx(expected, abs=tolerance)


def test_geographic_raster_envelope_legacy_order():
    result = geoextent.from_file(
        "tests/testdata/tif/tif_no_temporal.tif", bbox=True, legacy=True
    )
    assert result["envelope"] == pytest.approx([12.0, 54.5, 13.0, 55.5], abs=tolerance)


def test_projected_raster_envelope_legacy_order():
    result = geoextent.from_file(
        "tests/testdata/tif/wf_100m_klas.tif", bbox=True, legacy=True
    )
    assert result["envelope"] == pytest.approx(
        [5.915300, 50.310251, 9.468398, 52.530775], abs=tolerance
    )


def test_global_geographic_raster_envelope(tmp_path):
    """Global EPSG:4326 raster spanning lon -180..180 (like Mendeley ybx6zp2rfp)."""
    from osgeo import gdal, osr

    path = str(tmp_path / "global.tif")
    ds = gdal.GetDriverByName("GTiff").Create(path, 36, 10, 1, gdal.GDT_Byte)
    # 10 degree pixels in x, 4.71 degree pixels in y: lon -180..180, lat -23.55..23.55
    ds.SetGeoTransform([-180.0, 10.0, 0.0, 23.55, 0.0, -4.71])
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    ds.SetProjection(srs.ExportToWkt())
    ds = None

    result = geoextent.from_file(path, bbox=True)
    assert result["envelope"] == pytest.approx(
        [-23.55, -180.0, 23.55, 180.0], abs=tolerance
    )

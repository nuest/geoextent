import json
import tempfile
import os
import pytest
from unittest.mock import patch
import logging

from geoextent.lib.extent import from_remote
from geoextent.lib.helpfunctions import (
    is_geometry_a_point,
    create_geojson_feature_collection,
    format_extent_output,
)
from geojson_validator import validate_structure


class TestPointDetection:
    """Test point geometry detection functionality"""

    def test_is_geometry_a_point_envelope(self):
        """Point detection for a 4-tuple envelope."""
        is_point, coords = is_geometry_a_point([76.5, -21.5, 76.5, -21.5])
        assert is_point is True
        assert coords == [76.5, -21.5]

        is_point, coords = is_geometry_a_point([76.5, -21.5, 77.0, -21.0])
        assert is_point is False
        assert coords is None

        # Within tolerance
        is_point, coords = is_geometry_a_point(
            [76.5, -21.5, 76.5000001, -21.5000001], tolerance=1e-5
        )
        assert is_point is True
        assert coords == [76.5, -21.5]

    def test_is_geometry_a_point_geojson_polygon(self):
        """Point detection for a GeoJSON Polygon dict."""
        geojson_point = {
            "type": "Polygon",
            "coordinates": [
                [
                    [76.5, -21.5],
                    [76.5, -21.5],
                    [76.5, -21.5],
                    [76.5, -21.5],
                    [76.5, -21.5],
                ]
            ],
        }
        is_point, coords = is_geometry_a_point(geojson_point)
        assert is_point is True
        assert coords == [76.5, -21.5]

        geojson_polygon = {
            "type": "Polygon",
            "coordinates": [
                [
                    [76.5, -21.5],
                    [76.5, -21.0],
                    [77.0, -21.0],
                    [77.0, -21.5],
                    [76.5, -21.5],
                ]
            ],
        }
        is_point, coords = is_geometry_a_point(geojson_polygon)
        assert is_point is False
        assert coords is None

    def test_create_geojson_feature_collection_point_detection(self):
        """Test that create_geojson_feature_collection creates Point geometries for point data"""
        # Degenerate envelope (all four corners coincide) — canonical input.
        from geoextent.lib.geospatial_extent import make_extent

        extent_output_bbox = make_extent(envelope=[76.5, -21.5, 76.5, -21.5])
        extent_output_bbox["format"] = "remote"

        with patch("geoextent.lib.helpfunctions.logger") as mock_logger:
            result = create_geojson_feature_collection(
                extent_output_bbox, extraction_metadata={}
            )

            mock_logger.warning.assert_called_once()
            warning_call = mock_logger.warning.call_args[0][0]
            assert "single point" in warning_call
            assert "bounding box" in warning_call

            assert result["type"] == "FeatureCollection"
            assert len(result["features"]) == 1

            feature = result["features"][0]
            assert feature["type"] == "Feature"
            assert feature["geometry"]["type"] == "Point"
            assert feature["geometry"]["coordinates"] == pytest.approx(
                [76.5, -21.5], abs=1e-6
            )
            assert result["geoextent_extraction"]["extent_type"] == "point"

    def test_create_geojson_feature_collection_convex_hull_point_detection(self):
        """Test that create_geojson_feature_collection creates Point geometries for convex hull point data"""
        from geoextent.lib.geospatial_extent import make_extent

        extent_output_convex = make_extent(
            geometry={
                "type": "Polygon",
                "coordinates": [
                    [[76.5, -21.5], [76.5, -21.5], [76.5, -21.5], [76.5, -21.5]]
                ],
            },
            convex_hull=True,
        )
        extent_output_convex["format"] = "remote"

        with patch("geoextent.lib.helpfunctions.logger") as mock_logger:
            result = create_geojson_feature_collection(
                extent_output_convex, extraction_metadata={}
            )

            mock_logger.warning.assert_called_once()
            warning_call = mock_logger.warning.call_args[0][0]
            assert "single point" in warning_call
            assert "convex hull" in warning_call

            feature = result["features"][0]
            assert feature["geometry"]["type"] == "Point"
            assert feature["geometry"]["coordinates"] == pytest.approx(
                [76.5, -21.5], abs=1e-6
            )
            assert result["geoextent_extraction"]["extent_type"] == "point"


@pytest.mark.network
class TestPangaeaDataset918707:
    """Test PANGAEA dataset 918707 which contains point data.

    Needs network (doi.org and PANGAEA), hence marked network.
    """

    def test_pangaea_918707_bounding_box(self):
        """Test extraction of bounding box from PANGAEA dataset 918707 metadata"""
        # This dataset contains a single point location in metadata
        # Use metadata-only mode to avoid downloading actual data files
        result = from_remote(
            "https://doi.org/10.1594/PANGAEA.918707",
            bbox=True,
            tbox=False,
            convex_hull=False,
            download_data=False,
        )

        assert result is not None
        assert result.get("envelope") is not None

        # The dataset should contain coordinates around Northeast Greenland
        # Reference location extracted today: approximately -21.5°, 76.5°
        bbox = result["envelope"]
        assert isinstance(bbox, list)
        assert len(bbox) == 4

        # Verify the coordinates are in the expected Northeast Greenland region
        minx, miny, maxx, maxy = bbox
        assert abs(minx - 76.5) < 0.1  # Latitude around 76.5°
        assert abs(maxx - 76.5) < 0.1
        assert abs(miny - (-21.5)) < 0.1  # Longitude around -21.5°
        assert abs(maxy - (-21.5)) < 0.1

        # Verify it's actually a point (all coordinates should be nearly the same)
        assert abs(minx - maxx) < 1e-6
        assert abs(miny - maxy) < 1e-6

    def test_pangaea_918707_convex_hull(self):
        """Test extraction of convex hull from PANGAEA dataset 918707 metadata"""
        result = from_remote(
            "https://doi.org/10.1594/PANGAEA.918707",
            bbox=True,
            tbox=False,
            convex_hull=True,
            download_data=False,
        )

        assert result is not None
        assert result.get("convex_hull") is True

        # Even with convex hull, this should be detected as a point
        # The coordinates might have slight variations due to convex hull processing
        bbox = result.get("envelope")
        assert bbox is not None

        if isinstance(bbox, list) and len(bbox) == 4:
            minx, miny, maxx, maxy = bbox
            # Verify coordinates are in Northeast Greenland region
            assert abs(minx - 76.5) < 0.1
            assert abs(maxx - 76.5) < 0.1
            assert abs(miny - (-21.5)) < 0.1
            assert abs(maxy - (-21.5)) < 0.1

    def test_pangaea_918707_geojson_output_point_geometry(self):
        """Test that PANGAEA 918707 metadata outputs Point geometry in GeoJSON format"""
        result = from_remote(
            "https://doi.org/10.1594/PANGAEA.918707",
            bbox=True,
            tbox=False,
            convex_hull=False,
            download_data=False,
        )

        # Convert to GeoJSON format - result is in native [lat, lon] order from from_remote(),
        # so pass native_order=True to swap back to [lon, lat] for RFC 7946 compliance
        geojson_output = format_extent_output(
            result, "geojson", extraction_metadata={}, native_order=True
        )

        # Validate the GeoJSON structure using geojson-validator
        validation_errors = validate_structure(geojson_output)
        assert not validation_errors, f"Invalid GeoJSON structure: {validation_errors}"

        assert geojson_output["type"] == "FeatureCollection"
        assert len(geojson_output["features"]) == 1

        feature = geojson_output["features"][0]
        assert feature["type"] == "Feature"

        # This should be a Point geometry, not a degenerate Polygon
        geometry = feature["geometry"]
        assert geometry["type"] == "Point"

        # Verify coordinates are in Northeast Greenland
        # GeoJSON uses [lon, lat] per RFC 7946
        coords = geometry["coordinates"]
        assert len(coords) == 2
        assert abs(coords[0] - (-21.5)) < 0.1  # Longitude
        assert abs(coords[1] - 76.5) < 0.1  # Latitude

        # Verify extraction metadata indicates it's a point
        assert geojson_output["geoextent_extraction"]["extent_type"] == "point"

    def test_pangaea_918707_convex_hull_geojson_output_point_geometry(self):
        """Test that PANGAEA 918707 metadata with convex hull outputs Point geometry in GeoJSON format"""
        result = from_remote(
            "https://doi.org/10.1594/PANGAEA.918707",
            bbox=True,
            tbox=False,
            convex_hull=True,
            download_data=False,
        )

        # Convert to GeoJSON format - result is in native [lat, lon] order from from_remote(),
        # so pass native_order=True to swap back to [lon, lat] for RFC 7946 compliance
        geojson_output = format_extent_output(
            result, "geojson", extraction_metadata={}, native_order=True
        )

        # Validate the GeoJSON structure using geojson-validator
        validation_errors = validate_structure(geojson_output)
        assert not validation_errors, f"Invalid GeoJSON structure: {validation_errors}"

        assert geojson_output["type"] == "FeatureCollection"
        assert len(geojson_output["features"]) == 1

        feature = geojson_output["features"][0]
        assert feature["type"] == "Feature"

        # Even with convex_hull=True, this should be a Point geometry
        geometry = feature["geometry"]
        assert geometry["type"] == "Point"

        # Verify coordinates are in Northeast Greenland region
        # GeoJSON uses [lon, lat] per RFC 7946
        coords = geometry["coordinates"]
        assert len(coords) == 2
        assert abs(coords[0] - (-21.5)) < 0.1  # Longitude
        assert abs(coords[1] - 76.5) < 0.1  # Latitude

        # Extraction metadata should indicate it's a point despite convex hull request
        assert geojson_output["geoextent_extraction"]["extent_type"] == "point"

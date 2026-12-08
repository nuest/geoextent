"""
Tests to verify from_remote works correctly with single string inputs
"""

import unittest
from unittest.mock import patch, MagicMock
from geoextent.lib import extent
from geoextent.lib.geospatial_extent import make_extent


class TestFromRemoteWrapper(unittest.TestCase):
    """Test cases for from_remote with single string inputs"""

    @patch("geoextent.lib.extent._extract_from_remote")
    def test_from_remote_processes_single_identifier(self, mock_extract):
        """Test that from_remote handles single string identifier correctly"""
        # Mock _extract_from_remote to return extent data
        mock_extract.return_value = make_extent(
            envelope=[5.0, 50.0, 6.0, 51.0],
            tbox=["2020-01-01", "2020-12-31"],
        )

        # Call from_remote with a single identifier
        result = extent.from_remote("10.5281/zenodo.4593540", bbox=True, tbox=True)

        # Verify it returns the expected format
        self.assertIn("envelope", result)
        self.assertIn("tbox", result)
        self.assertEqual(result["format"], "remote")  # Should preserve 'remote' format
        # Internal [minlon, minlat, maxlon, maxlat] comes out in native
        # EPSG:4326 order [minlat, minlon, maxlat, maxlon]
        self.assertEqual(result["envelope"], [50.0, 5.0, 51.0, 6.0])

    @patch("geoextent.lib.extent._extract_from_remote")
    def test_from_remote_raises_exception_on_error(self, mock_extract):
        """Test that from_remote raises exceptions for single identifier errors"""
        # Mock _extract_from_remote to raise an error
        mock_extract.side_effect = Exception("Provider not found")

        # Verify exception is raised
        with self.assertRaises(Exception) as context:
            extent.from_remote("invalid-identifier", bbox=True)

        self.assertIn("Provider not found", str(context.exception))

    @patch("geoextent.lib.extent._extract_from_remote")
    def test_from_remote_passes_all_parameters(self, mock_extract):
        """Test that from_remote passes all parameters through correctly"""
        # Mock _extract_from_remote to return extent data
        mock_extract.return_value = make_extent(envelope=[1, 2, 3, 4])

        result = extent.from_remote(
            "10.5281/zenodo.123",
            bbox=True,
            tbox=True,
            convex_hull=True,
            details=True,
            max_download_size="50MB",
            max_download_method="smallest",
            download_skip_nogeo=True,
            max_download_workers=2,
        )

        # Verify the instance method was called with correct parameters
        call_kwargs = mock_extract.call_args[1]
        self.assertTrue(call_kwargs["bbox"])
        self.assertTrue(call_kwargs["tbox"])
        self.assertTrue(call_kwargs["convex_hull"])
        self.assertTrue(call_kwargs["details"])
        self.assertEqual(call_kwargs["max_download_size"], "50MB")
        self.assertEqual(call_kwargs["max_download_method"], "smallest")
        self.assertTrue(call_kwargs["download_skip_nogeo"])
        self.assertEqual(call_kwargs["max_download_workers"], 2)

    @patch("geoextent.lib.extent._extract_from_remote")
    def test_from_remote_backward_compatibility(self, mock_extract):
        """Test that from_remote maintains backward compatibility with existing code"""
        # Mock _extract_from_remote to return extent data
        mock_extract.return_value = make_extent(
            envelope=[7.6, 51.95, 7.65, 52.0],
            tbox=["2019-01-01", "2019-12-31"],
        )

        # This is how existing code would call from_remote
        result = extent.from_remote(
            "https://doi.org/10.5281/zenodo.4593540", bbox=True, tbox=True
        )

        # Verify the structure is backward compatible
        self.assertEqual(result["format"], "remote")
        self.assertIsInstance(result["envelope"], list)
        self.assertEqual(len(result["envelope"]), 4)
        self.assertIsInstance(result["tbox"], list)
        self.assertEqual(len(result["tbox"]), 2)

    @patch("geoextent.lib.gazetteer.get_placename_for_geometry")
    @patch("geoextent.lib.extent._extract_from_remote")
    def test_from_remote_unwraps_geojson_polygon_dict_for_placename(
        self, mock_extract, mock_gazetteer
    ):
        """Regression: ``--convex-hull --placename`` on a remote source must
        feed the convex-hull ring (not the rectangle envelope) to the
        gazetteer. Previously the GeoJSON Polygon dict went straight to
        ``extract_placename_from_bbox`` which rejected it as a "non-4-element
        bbox". Hits every ``--convex-hull --placename`` use on remote sources.
        """
        ring = [
            [8.818816, 54.260189],
            [8.818816, 54.268402],
            [8.860301, 54.268402],
            [8.860301, 54.260189],
            [8.818816, 54.260189],
        ]
        mock_extract.return_value = make_extent(
            geometry={"type": "Polygon", "coordinates": [ring]},
            convex_hull=True,
        )
        mock_gazetteer.return_value = "Schleswig-Holstein, Deutschland"

        result = extent.from_remote(
            "https://doi.org/10.48437/02.2023.K.0601.0001",
            bbox=True,
            convex_hull=True,
            placename="nominatim",
        )

        mock_gazetteer.assert_called_once()
        gaz_kwargs = mock_gazetteer.call_args.kwargs
        self.assertIsNone(gaz_kwargs["bbox"])
        self.assertEqual(gaz_kwargs["convex_hull_coords"], ring)
        self.assertEqual(result["placename"], "Schleswig-Holstein, Deutschland")

    @patch("geoextent.lib.gazetteer.get_placename_for_geometry")
    @patch("geoextent.lib.extent._extract_from_remote")
    def test_from_remote_runs_placename_on_merged_extent(
        self, mock_extract, mock_gazetteer
    ):
        """Regression: from_remote must run the gazetteer on its merged bbox.

        Per-resource extractions inside from_remote run with _internal=True,
        which suppresses the per-call gazetteer lookup. The top-level
        from_remote must do the lookup itself; previously it skipped this
        step, so --placename produced no ``placename`` field and the
        ``geojsonio_url`` had no placename property either.
        """
        mock_extract.return_value = make_extent(envelope=[13.45, 53.29, 13.88, 53.44])
        mock_gazetteer.return_value = "Deutschland, Uckermark, Brandenburg"

        result = extent.from_remote(
            "https://deims.org/dataset/5244d4e4-a206-11e2-b534-005056ab003f",
            bbox=True,
            placename="nominatim",
            include_geojsonio=True,
        )

        mock_gazetteer.assert_called_once()
        gaz_kwargs = mock_gazetteer.call_args.kwargs
        # The gazetteer gets the internal lon/lat order, before the output swap
        self.assertEqual(gaz_kwargs["bbox"], [13.45, 53.29, 13.88, 53.44])
        self.assertEqual(gaz_kwargs["service_name"], "nominatim")

        self.assertEqual(result["placename"], "Deutschland, Uckermark, Brandenburg")
        self.assertIn("geojsonio_url", result)
        self.assertIn("placename", result["geojsonio_url"])


if __name__ == "__main__":
    unittest.main()

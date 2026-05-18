"""Unit tests for the canonical GeospatialExtent type and conversion helpers."""

import pytest

from geoextent.lib.geospatial_extent import (
    envelope_from_ring,
    envelope_to_polygon,
    make_extent,
    to_canonical,
    to_legacy,
)


class TestEnvelopeAndPolygon:
    def test_envelope_to_polygon_round_trip(self):
        envelope = [5.0, 50.0, 6.0, 51.0]
        polygon = envelope_to_polygon(envelope)
        assert polygon["type"] == "Polygon"
        ring = polygon["coordinates"][0]
        assert ring[0] == ring[-1]
        assert envelope_from_ring(ring) == envelope

    def test_envelope_from_ring_handles_unclosed_ring(self):
        ring = [[5.0, 50.0], [6.0, 50.0], [6.0, 51.0], [5.0, 51.0]]
        assert envelope_from_ring(ring) == [5.0, 50.0, 6.0, 51.0]


class TestMakeExtent:
    def test_from_envelope_only(self):
        ext = make_extent(envelope=[5.0, 50.0, 6.0, 51.0])
        assert ext["envelope"] == [5.0, 50.0, 6.0, 51.0]
        assert ext["geometry"]["type"] == "Polygon"
        assert ext["convex_hull"] is False

    def test_from_geometry_only(self):
        polygon = {
            "type": "Polygon",
            "coordinates": [
                [[5.0, 50.0], [6.0, 50.0], [6.0, 51.0], [5.0, 51.0], [5.0, 50.0]]
            ],
        }
        ext = make_extent(geometry=polygon, convex_hull=True)
        assert ext["envelope"] == [5.0, 50.0, 6.0, 51.0]
        assert ext["geometry"] == polygon
        assert ext["convex_hull"] is True

    def test_requires_envelope_or_geometry_or_tbox(self):
        with pytest.raises(ValueError):
            make_extent()

    def test_temporal_only_extent(self):
        ext = make_extent(tbox=["2020-01-01", "2020-12-31"])
        assert ext["tbox"] == ["2020-01-01", "2020-12-31"]
        assert "envelope" not in ext
        assert "geometry" not in ext

    def test_spatio_temporal_extent(self):
        ext = make_extent(
            envelope=[5.0, 50.0, 6.0, 51.0],
            tbox=["2020-01-01", "2020-12-31"],
        )
        assert ext["envelope"] == [5.0, 50.0, 6.0, 51.0]
        assert ext["tbox"] == ["2020-01-01", "2020-12-31"]
        assert ext["geometry"]["type"] == "Polygon"


class TestToCanonical:
    def test_shape_1_plain_4_tuple_bbox(self):
        ext = to_canonical({"bbox": [5.0, 50.0, 6.0, 51.0], "crs": "4326"})
        assert ext["envelope"] == [5.0, 50.0, 6.0, 51.0]
        assert ext["geometry"]["type"] == "Polygon"
        assert ext["convex_hull"] is False

    def test_shape_2_list_of_pairs_convex_hull(self):
        ring = [[5.0, 50.0], [6.0, 50.0], [6.0, 51.0], [5.0, 51.0]]
        ext = to_canonical({"bbox": ring, "convex_hull": True, "crs": "4326"})
        assert ext["envelope"] == [5.0, 50.0, 6.0, 51.0]
        assert ext["convex_hull"] is True
        # ring should be closed in the geometry
        assert (
            ext["geometry"]["coordinates"][0][0]
            == ext["geometry"]["coordinates"][0][-1]
        )

    def test_shape_3_geojson_polygon_dict(self):
        ring = [
            [8.818816, 54.260189],
            [8.818816, 54.268402],
            [8.860301, 54.268402],
            [8.860301, 54.260189],
            [8.818816, 54.260189],
        ]
        legacy = {
            "bbox": {"type": "Polygon", "coordinates": [ring]},
            "convex_hull": True,
            "crs": "4326",
        }
        ext = to_canonical(legacy)
        assert ext["envelope"] == [8.818816, 54.260189, 8.860301, 54.268402]
        assert ext["geometry"]["coordinates"][0] == ring
        assert ext["convex_hull"] is True

    def test_shape_4_bbox_plus_convex_hull_coords(self):
        envelope = [5.0, 50.0, 6.0, 51.0]
        hull = [[5.1, 50.1], [5.9, 50.1], [5.9, 50.9], [5.1, 50.9]]
        ext = to_canonical(
            {
                "bbox": envelope,
                "convex_hull_coords": hull,
                "convex_hull": True,
                "crs": "4326",
            }
        )
        assert ext["envelope"] == envelope
        assert ext["geometry"]["coordinates"][0][0] == [5.1, 50.1]
        assert ext["geometry"]["coordinates"][0][-1] == [5.1, 50.1]
        assert ext["convex_hull"] is True

    def test_already_canonical_passes_through(self):
        envelope = [5.0, 50.0, 6.0, 51.0]
        polygon = envelope_to_polygon(envelope)
        canonical = {
            "envelope": envelope,
            "geometry": polygon,
            "convex_hull": False,
        }
        ext = to_canonical(canonical)
        assert ext["envelope"] == envelope
        assert ext["geometry"] == polygon

    def test_returns_none_for_missing_extent(self):
        assert to_canonical({"crs": "4326"}) is None
        assert to_canonical({}) is None
        assert to_canonical(None) is None

    def test_preserves_legacy_crs_for_handler_boundary(self):
        """Handlers reading non-WGS84 data must communicate the source CRS
        to compute_bbox_wgs84 for transformation. ``crs`` survives
        ``to_canonical`` and is only stripped at the output boundary."""
        ext = to_canonical({"bbox": [5.0, 50.0, 6.0, 51.0], "crs": "31466"})
        assert ext["crs"] == "31466"

    def test_preserves_crs_wkt(self):
        ext = to_canonical({"bbox": [5.0, 50.0, 6.0, 51.0], "crs_wkt": "PROJCS[...]"})
        assert ext["crs_wkt"] == "PROJCS[...]"

    def test_preserves_tbox_alongside_spatial(self):
        ext = to_canonical(
            {
                "bbox": [5.0, 50.0, 6.0, 51.0],
                "crs": "4326",
                "tbox": ["2020-01-01", "2020-12-31"],
            }
        )
        assert ext["tbox"] == ["2020-01-01", "2020-12-31"]
        assert ext["envelope"] == [5.0, 50.0, 6.0, 51.0]

    def test_temporal_only_legacy(self):
        ext = to_canonical({"tbox": ["2020-01-01", "2020-12-31"]})
        assert ext["tbox"] == ["2020-01-01", "2020-12-31"]
        assert "envelope" not in ext


class TestToLegacy:
    def test_plain_bbox_round_trip(self):
        ext = make_extent(envelope=[5.0, 50.0, 6.0, 51.0])
        legacy = to_legacy(ext)
        assert legacy == {"bbox": [5.0, 50.0, 6.0, 51.0], "crs": "4326"}

    def test_convex_hull_emits_polygon_dict(self):
        ring = [[5.0, 50.0], [6.0, 50.0], [6.0, 51.0], [5.0, 51.0], [5.0, 50.0]]
        ext = make_extent(
            geometry={"type": "Polygon", "coordinates": [ring]},
            convex_hull=True,
        )
        legacy = to_legacy(ext)
        assert legacy["bbox"]["type"] == "Polygon"
        assert legacy["bbox"]["coordinates"] == [ring]
        assert legacy["convex_hull"] is True
        assert legacy["crs"] == "4326"

    def test_passes_through_tbox(self):
        ext = make_extent(
            envelope=[5.0, 50.0, 6.0, 51.0],
            tbox=["2020-01-01", "2020-12-31"],
        )
        legacy = to_legacy(ext)
        assert legacy["tbox"] == ["2020-01-01", "2020-12-31"]
        assert legacy["bbox"] == [5.0, 50.0, 6.0, 51.0]

    def test_temporal_only_legacy_emission(self):
        ext = make_extent(tbox=["2020-01-01", "2020-12-31"])
        legacy = to_legacy(ext)
        assert legacy == {"tbox": ["2020-01-01", "2020-12-31"]}

"""Unit tests for the canonical GeospatialExtent type and conversion helpers."""

import pytest

from geoextent.lib.geospatial_extent import (
    envelope_from_ring,
    envelope_to_polygon,
    make_extent,
    to_canonical,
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
    def test_canonical_round_trip_preserves_fields(self):
        """``to_canonical`` returns a new dict whose canonical fields equal
        the input. Guards against accidental drops (e.g. ``convex_hull``)
        or mutations to the geometry/envelope payload."""
        envelope = [5.0, 50.0, 6.0, 51.0]
        polygon = envelope_to_polygon(envelope)
        canonical = {
            "envelope": envelope,
            "geometry": polygon,
            "convex_hull": True,
            "tbox": ["2020-01-01", "2020-12-31"],
        }
        ext = to_canonical(canonical)
        assert ext is not canonical  # new dict, not aliased
        assert ext["envelope"] == envelope
        assert ext["geometry"] == polygon
        assert ext["convex_hull"] is True
        assert ext["tbox"] == ["2020-01-01", "2020-12-31"]

    def test_derives_geometry_from_envelope(self):
        ext = to_canonical({"envelope": [5.0, 50.0, 6.0, 51.0]})
        assert ext["envelope"] == [5.0, 50.0, 6.0, 51.0]
        assert ext["geometry"]["type"] == "Polygon"
        assert ext["convex_hull"] is False

    def test_derives_envelope_from_geometry(self):
        ring = [[5.0, 50.0], [6.0, 50.0], [6.0, 51.0], [5.0, 51.0], [5.0, 50.0]]
        ext = to_canonical(
            {
                "geometry": {"type": "Polygon", "coordinates": [ring]},
                "convex_hull": True,
            }
        )
        assert ext["envelope"] == [5.0, 50.0, 6.0, 51.0]
        assert ext["convex_hull"] is True

    def test_returns_none_for_missing_extent(self):
        assert to_canonical({"crs": "4326"}) is None
        assert to_canonical({}) is None
        assert to_canonical(None) is None

    def test_preserves_crs_and_crs_wkt_for_handler_boundary(self):
        """Handlers reading non-WGS84 data must communicate the source CRS
        to compute_bbox_wgs84 for transformation. ``crs`` survives
        ``to_canonical`` and is only stripped at the output boundary."""
        ext = to_canonical({"envelope": [5.0, 50.0, 6.0, 51.0], "crs": "31466"})
        assert ext["crs"] == "31466"
        ext = to_canonical(
            {"envelope": [5.0, 50.0, 6.0, 51.0], "crs_wkt": "PROJCS[...]"}
        )
        assert ext["crs_wkt"] == "PROJCS[...]"

    def test_preserves_tbox_alongside_spatial(self):
        ext = to_canonical(
            {
                "envelope": [5.0, 50.0, 6.0, 51.0],
                "tbox": ["2020-01-01", "2020-12-31"],
            }
        )
        assert ext["tbox"] == ["2020-01-01", "2020-12-31"]
        assert ext["envelope"] == [5.0, 50.0, 6.0, 51.0]

    def test_temporal_only(self):
        ext = to_canonical({"tbox": ["2020-01-01", "2020-12-31"]})
        assert ext["tbox"] == ["2020-01-01", "2020-12-31"]
        assert "envelope" not in ext

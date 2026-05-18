import csv
import datetime
import itertools
import json
import logging
import os
import patoolib
import random
import re
import uuid
import warnings
import pandas as pd
from osgeo import ogr
from osgeo import osr
from pathlib import Path

import geojsonio
import humanfriendly
import filesizelib

# Default seed for reproducible random sampling
DEFAULT_DOWNLOAD_SAMPLE_SEED = 42

# to suppress warning "FutureWarning: Neither gdal.UseExceptions() nor gdal.DontUseExceptions() has been explicitly called. In GDAL 4.0, exceptions will be enabled by default."
ogr.UseExceptions()
osr.UseExceptions()


#: Default strftime format for temporal extent output.
#:
#: Used when no ``time_format`` parameter is provided (i.e. ``time_format=None``).
#: Produces date-only strings like ``"2019-03-21"``.
#:
#: Users can override this per-call via the ``time_format`` parameter on
#: ``fromFile()``, ``fromDirectory()``, ``fromRemote()``, or the ``--time-format``
#: CLI flag.  Accepted values: a preset name (``"date"``, ``"iso8601"``), or any
#: Python strftime format string containing ``%`` (e.g. ``"%Y-%m-%dT%H:%M:%SZ"``).
#:
#: See also: :data:`TIME_FORMAT_PRESETS`, :func:`resolve_time_format`.
DEFAULT_TIME_FORMAT = "%Y-%m-%d"

# Backward-compatible alias — older internal code references ``output_time_format``.
output_time_format = DEFAULT_TIME_FORMAT

#: Named presets recognised by :func:`resolve_time_format` and the ``--time-format``
#: CLI flag.  Keys are short human-friendly names; values are strftime format strings.
TIME_FORMAT_PRESETS = {
    "date": "%Y-%m-%d",
    "iso8601": "%Y-%m-%dT%H:%M:%SZ",
}


# ---------------------------------------------------------------------------
# Signed ISO 8601 date helpers (for deep-time / pre-CE temporal extraction)
# ---------------------------------------------------------------------------
#
# Python's stdlib ``datetime`` cannot represent year 0 or negative years, so
# the text/NER pipeline (issue #112) emits geological and pre-CE dates as
# signed ISO 8601 extended date strings: ``-YYYY-MM-DD`` for years before
# 1 BCE and ``YYYY-MM-DD`` for years from 1 CE onward. Year width is at least
# four digits; longer years (e.g. ``-540998050-01-01`` for the base of the
# Cambrian) are rendered unpadded. Lexicographic compare is NOT a substitute
# for numeric compare on these strings — use ``signed_iso_min``/``max`` or
# parse via :func:`parse_signed_iso`.

_SIGNED_ISO_RE = re.compile(
    r"^(?P<sign>-?)(?P<year>\d+)-(?P<month>\d{2})-(?P<day>\d{2})"
    r"(?:T\d{2}:\d{2}:\d{2}Z?)?$"
)


def signed_iso_format(year: int, month: int = 1, day: int = 1) -> str:
    """Format a signed integer year as an ISO 8601 extended date string.

    Negative years are prefixed with ``-`` and zero-padded to at least four
    digits (e.g. ``-0042-01-01``); CE years follow the standard
    ``YYYY-MM-DD`` convention. Years with five or more digits are rendered
    without further padding.
    """
    yr = int(year)
    if yr < 0:
        return f"-{abs(yr):04d}-{month:02d}-{day:02d}"
    return f"{yr:04d}-{month:02d}-{day:02d}"


def parse_signed_iso(value: str):
    """Parse a signed ISO date string into ``(year, month, day)``.

    Accepts ``YYYY-MM-DD``, ``-YYYY-MM-DD`` (with arbitrary year length), and
    optional ``THH:MM:SSZ`` suffix. Returns ``None`` on parse failure.
    """
    if not isinstance(value, str):
        return None
    m = _SIGNED_ISO_RE.match(value)
    if not m:
        return None
    year = int(m.group("year"))
    if m.group("sign") == "-":
        year = -year
    return year, int(m.group("month")), int(m.group("day"))


def signed_iso_min(values):
    """Return the chronologically earliest signed ISO date string."""
    parsed = [(parse_signed_iso(v), v) for v in values if v is not None]
    parsed = [p for p in parsed if p[0] is not None]
    if not parsed:
        return None
    return min(parsed, key=lambda p: p[0])[1]


def signed_iso_max(values):
    """Return the chronologically latest signed ISO date string."""
    parsed = [(parse_signed_iso(v), v) for v in values if v is not None]
    parsed = [p for p in parsed if p[0] is not None]
    if not parsed:
        return None
    return max(parsed, key=lambda p: p[0])[1]


def resolve_time_format(time_format):
    """Resolve a time format specification to a strftime format string.

    Args:
        time_format: None (use default), a preset name ("date", "iso8601"),
                     or a strftime format string containing '%'.

    Returns:
        A valid strftime format string.

    Raises:
        ValueError: If time_format is not a recognized preset or valid strftime string.
    """
    if time_format is None:
        return DEFAULT_TIME_FORMAT

    if time_format in TIME_FORMAT_PRESETS:
        return TIME_FORMAT_PRESETS[time_format]

    if "%" in time_format:
        # Validate by attempting to format a test date
        try:
            datetime.datetime(2000, 1, 1).strftime(time_format)
        except (ValueError, TypeError) as e:
            raise ValueError("Invalid strftime format '{}': {}".format(time_format, e))
        return time_format

    raise ValueError(
        "Unknown time format '{}'. Use a preset ({}) or a strftime string containing '%'.".format(
            time_format, ", ".join(sorted(TIME_FORMAT_PRESETS.keys()))
        )
    )


PREFERRED_SAMPLE_SIZE = 30
WGS84_EPSG_ID = 4326
logger = logging.getLogger("geoextent")

https_regexp = re.compile("https?://(.*)")  # Match both HTTP and HTTPS

# doi_regexp, is_doi, and normalize_doi are from idutils (https://github.com/inveniosoftware/idutils)
# Copyright (C) 2015-2018 CERN.
# Copyright (C) 2018 Alan Rubin.
# Licensed under BSD-3-Clause license
doi_regexp = re.compile(
    r"(doi:\s*|(?:https?://)?(?:dx\.)?doi\.org/)?(10\.\d+(.\d+)*/.+)$", flags=re.I
)


def get_all_row_elements(row_name, elements, exp_data=None):
    """
    Function purpose: help-function to get all row elements for a specific string \n
    Input: row name, elements, exp_format \n
    Output: array values
    """
    values = []
    for idx, val in enumerate(elements[0]):
        if row_name in val:
            indexOf = idx
            for x in elements:
                try:
                    if x[indexOf] != row_name:
                        values.append(x[indexOf].replace(" ", ""))
                except IndexError as e:
                    logger.info(
                        "Row skipped,file might be corrupted. Error {}".format(e)
                    )
                    pass

    if exp_data == "time":
        if get_time_format(values, 30) is not None:
            return values

    elif exp_data == "numeric":
        try:
            values_num = list(map(float_convert, values))
            values_num_none = [i for i in values_num if i]
            if len(values_num_none) == 0:
                return None
            else:
                return values_num_none
        except Exception as e:
            logger.debug(e)
            return None
    else:
        return values


def float_convert(val):
    try:
        return float(val)
    except ValueError:
        pass


def search_for_parameters(elements, param_array, exp_data=None):
    """
    Function purpose: return all attributes of a elements in the first row of a file \n
    Function purpose: return all attributes of a elements in the first row of a file \n
    Input: paramArray, elements \n
    Output: get_all_row_elements(x,elements)
    """
    matching_elements = []
    for x in param_array:
        for row in elements[0]:
            p = re.compile(x, re.IGNORECASE)
            if p.search(row) is not None:
                row_to_extract = get_all_row_elements(row, elements, exp_data)
                if row_to_extract is not None:
                    matching_elements.append(row_to_extract)

    matching_elements = sum(matching_elements, [])
    if len(matching_elements) == 0:
        return None

    return matching_elements


def transform_to_wgs84(crs, coordinate):
    """
    Transform coordinates from any CRS to WGS84 (EPSG:4326).

    Uses traditional GIS axis order (longitude/easting, latitude/northing) for both
    source and target CRS, regardless of GDAL version, to ensure consistent [lon, lat]
    order per GeoJSON spec.

    Args:
        crs: Source EPSG code as string or int
        coordinate: [x, y] coordinate pair in source CRS (always in traditional GIS order: X/lon/easting first)

    Returns:
        [longitude, latitude] in WGS84 (EPSG:4326)
    """
    # TODO: check whether current src is 4326
    source = osr.SpatialReference()
    source.ImportFromEPSG(int(crs))
    # Set traditional GIS axis order for source CRS (x/lon/easting, y/lat/northing)
    source.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)

    target = osr.SpatialReference()
    target.ImportFromEPSG(WGS84_EPSG_ID)
    # GDAL 3+ honors official EPSG axis order (lat, lon for EPSG:4326)
    # Set to traditional GIS order (lon, lat) for consistency
    target.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)

    transform = osr.CoordinateTransformation(source, target)

    point = ogr.Geometry(ogr.wkbPoint)
    point.AddPoint(float(coordinate[0]), float(coordinate[1]))
    point = point.ExportToWkt()
    point = ogr.CreateGeometryFromWkt(point)

    point.Transform(transform)

    return [point.GetX(), point.GetY()]


def transform_array_to_wgs84(crs, point_array):
    """
    Function purpose: transforming SRS into WGS84 (EPSG 4326) from an array
    Input: crs, point_array \n
    Output: array array
    """
    # print("----<>", point_array)#
    array = []
    # vector_rep
    if type(point_array[0]) == list:
        for x in point_array:
            array.append(transform_to_wgs84(crs, x))
        return array
    # bbox
    elif len(point_array) == 4:
        bbox = [[point_array[0], point_array[1]], [point_array[2], point_array[3]]]
        transf_bbox = transform_array_to_wgs84(crs, bbox)
        return [
            transf_bbox[0][0],
            transf_bbox[0][1],
            transf_bbox[1][0],
            transf_bbox[1][1],
        ]


def transform_to_wgs84_from_wkt(crs_wkt, coordinate):
    """
    Transform coordinates from a WKT-defined CRS to WGS84 (EPSG:4326).

    Used when AutoIdentifyEPSG() fails but a WKT definition is available
    (e.g. from a PRJ sidecar file).

    Args:
        crs_wkt: Source CRS as OGC WKT string
        coordinate: [x, y] coordinate pair in source CRS

    Returns:
        [longitude, latitude] in WGS84 (EPSG:4326)
    """
    source = osr.SpatialReference()
    source.ImportFromWkt(crs_wkt)
    source.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)

    target = osr.SpatialReference()
    target.ImportFromEPSG(WGS84_EPSG_ID)
    target.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)

    transform = osr.CoordinateTransformation(source, target)

    point = ogr.Geometry(ogr.wkbPoint)
    point.AddPoint(float(coordinate[0]), float(coordinate[1]))
    point = point.ExportToWkt()
    point = ogr.CreateGeometryFromWkt(point)

    point.Transform(transform)

    return [point.GetX(), point.GetY()]


def transform_array_to_wgs84_from_wkt(crs_wkt, point_array):
    """
    Transform an array of coordinates from a WKT-defined CRS to WGS84 (EPSG:4326).

    Args:
        crs_wkt: Source CRS as OGC WKT string
        point_array: Array of coordinate pairs or bbox [minx, miny, maxx, maxy]

    Returns:
        Transformed array in WGS84
    """
    array = []
    # vector_rep
    if type(point_array[0]) == list:
        for x in point_array:
            array.append(transform_to_wgs84_from_wkt(crs_wkt, x))
        return array
    # bbox
    elif len(point_array) == 4:
        bbox = [[point_array[0], point_array[1]], [point_array[2], point_array[3]]]
        transf_bbox = transform_array_to_wgs84_from_wkt(crs_wkt, bbox)
        return [
            transf_bbox[0][0],
            transf_bbox[0][1],
            transf_bbox[1][0],
            transf_bbox[1][1],
        ]


def validate_bbox_wgs84(bbox):
    """
    Function purpose: Validate if bbox is correct for WGS84
    bbox: bounding box (list)
    Output: True if bbox is correct for WGS84
    """
    valid = True
    lon_values = bbox[0:3:2]
    lat_values = bbox[1:4:2]

    if (
        sum(list(map(lambda x: x < -90 or x > 90, lat_values)))
        + sum(list(map(lambda x: x < -180 or x > 180, lon_values)))
        > 0
    ):
        valid = False

    return valid


def validate(date_text):
    try:
        if datetime.datetime.strptime(date_text, output_time_format):
            return True
    except:
        return False


def get_delimiter(csv_file):
    dialect = csv.Sniffer().sniff(csv_file.readline(1024))
    # To reset back position to beginning of the file
    csv_file.seek(0)
    return dialect.delimiter


def get_time_format(time_list, num_sample):
    """
    Function purpose: 'Guess' time format of a list of 'strings' by taking a representative sample
    time_list:  list of strings \n
    num_sample: size of the sample to determine time format \n
    Output: time format in string format (e.g '%Y.%M.d')
    """

    date_time_format = None

    if num_sample is None:
        num_sample = PREFERRED_SAMPLE_SIZE
        logger.info(
            "num_sample not provided, num_sample modified to SAMPLE_SIZE {}".format(
                PREFERRED_SAMPLE_SIZE
            )
        )
    elif type(num_sample) is not int:
        raise Exception("num_sample parameter  must be an integer")
    elif num_sample <= 0:
        raise Exception(
            "num_sample parameter: {} must be greater than 0".format(num_sample)
        )

    if len(time_list) < num_sample:
        time_sample = time_list
        logger.info(
            "num_sample is greater than the length of the list. num_sample modified to length of list {}".format(
                len(time_list)
            )
        )
    else:
        # Selects first and last element
        time_sample = [
            [time_list[1], time_list[-1]],
            random.sample(time_list[1:-1], num_sample - 2),
        ]
        # Selects num_sample-2 elements
        time_sample = sum(time_sample, [])

    # Primary method: pandas format detection (fallback approach without numpy)
    format_list = []
    for i in range(0, len(time_sample)):
        try:
            # Try to use pandas to infer format directly instead of _guess_datetime_format_for_array
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                sample_series = pd.to_datetime([time_sample[i]])
            if not sample_series.isna().all():
                # If pandas can parse it, we'll use 'flexible' as indicator
                format_list.append("flexible")
            else:
                format_list.append(None)
        except Exception:
            format_list.append(None)
    unique_formats = list(set([f for f in format_list if f is not None]))

    logger.info("UNIQUE_FORMATS {}".format(unique_formats))
    if unique_formats is not None:
        for tf in unique_formats:
            try:
                pd.to_datetime(time_sample, format=tf)
                date_time_format = tf
                break
            except:
                pass

    # Fallback 1: Try pandas flexible parsing without explicit format
    if date_time_format is None:
        logger.debug("Primary format detection failed, trying flexible parsing")
        try:
            # Test if pandas can parse the sample without explicit format
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                parsed_sample = pd.to_datetime(time_sample, errors="coerce")
            if not parsed_sample.isna().all():
                # If parsing succeeds, return a special indicator for flexible parsing
                date_time_format = "flexible"
                logger.debug("Flexible parsing successful")
        except Exception:
            pass

    # Fallback 2: Try common datetime format patterns
    if date_time_format is None:
        logger.debug("Flexible parsing failed, trying common format patterns")
        common_formats = [
            "%Y/%m/%d %H:%M:%S",  # 2023/03/23 23:23:23
            "%Y-%m-%d %H:%M:%S",  # 2023-03-23 23:23:23
            "%Y/%m/%d",  # 2023/03/23
            "%Y-%m-%d",  # 2023-03-23
            "%d/%m/%Y",  # 23/03/2023
            "%d-%m-%Y",  # 23-03-2023
            "%m/%d/%Y",  # 03/23/2023
            "%m-%d-%Y",  # 03-23-2023
            "%Y%m%d",  # 20230323
            "%d.%m.%Y",  # 23.03.2023
            "%Y.%m.%d",  # 2023.03.23
            "%Y-%m-%dT%H:%M:%S",  # 2023-03-23T23:23:23 (ISO 8601)
            "%Y-%m-%dT%H:%M:%S.%f",  # 2023-03-23T23:23:23.123456 (ISO with fractional)
            "%Y-%m-%dT%H:%M:%S%z",  # 2023-03-23T23:23:23+0200 (ISO with timezone offset)
            "%Y-%m-%d %H:%M:%S.%f",  # 2023-03-23 23:23:23.123456 (space sep with fractional)
            "%d %B %Y",  # 23 March 2023 (verbose month)
            "%d %b %Y",  # 23 Mar 2023 (abbrev month)
            "%a, %d %b %Y %H:%M:%S %z",  # Thu, 23 Mar 2023 23:23:23 +0200 (RFC 2822/email)
            "%H:%M:%S",  # 23:23:23 (time only)
            "%H:%M:%S.%f",  # 23:23:23.123 (time with fractional seconds)
            "%Y-%m",  # 2023-03 (year-month)
            "%Y",  # 2023 (year only)
            "%Y-%j",  # 2023-082 (ordinal day of year)
            "%d/%m/%y",  # 23/03/23 (two-digit year)
            "%m/%d/%y",  # 03/23/23 (US two-digit year)
            "%Y.%m.%d %H:%M:%S",  # 2023.03.23 23:23:23 (dotted date with time)
        ]

        for fmt in common_formats:
            try:
                pd.to_datetime(time_sample, format=fmt, errors="raise")
                date_time_format = fmt
                logger.debug("Found matching format: {}".format(fmt))
                break
            except Exception:
                continue

    return date_time_format


def date_parser(datetime_list, num_sample=None):
    """
    Function purpose: transform list of strings into date-time format
    datetime_list: list of date-times (strings) \n
    Output: list of DatetimeIndex
    """

    datetime_format = get_time_format(datetime_list, num_sample)

    if datetime_format is not None:
        if datetime_format == "flexible":
            # Use pandas flexible parsing without explicit format
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                parse_time_input_format = pd.to_datetime(datetime_list, errors="coerce")
        else:
            # Use explicit format
            parse_time_input_format = pd.to_datetime(
                datetime_list, format=datetime_format, errors="coerce"
            )

        parse_time = pd.to_datetime(
            parse_time_input_format, format=output_time_format, errors="coerce"
        )
    else:
        parse_time = None

    return parse_time


def extract_archive(filepath) -> Path:
    """
    Function purpose: extract archive (always inside a new folder)
    filepath: filepath to archive
    """

    filepath = Path(filepath)

    while True:
        folder_to_extract = Path.joinpath(
            filepath.parent, f"{filepath.name}_{uuid.uuid4()}"
        )
        if not folder_to_extract.exists():
            break

    try:
        patoolib.extract_archive(
            archive=filepath, outdir=folder_to_extract, verbosity=-1
        )
    except patoolib.util.PatoolError:
        pass
    except TypeError:
        # exception to prevent this error:
        # TypeError: Path.replace() takes 2 positional arguments but 3 were given
        pass
    except Exception:
        pass
    finally:
        folder_to_extract.mkdir(parents=True, exist_ok=True)
        # to prevent this error:
        # [Errno 2] No such file or directory:

    return folder_to_extract


def _adapt_entry_for_merge(entry):
    """Adapter: expose ``bbox`` and ``crs`` on an entry that may be canonical.

    During the migration from the legacy bbox/crs dict shape to the
    canonical ``GeospatialExtent`` (see ``geoextent.lib.geospatial_extent``),
    merge inputs can be a mix of both shapes. Both merge functions iterate
    over ``metadata.items()`` and reach into ``y["bbox"]``/``y["crs"]``;
    canonical entries (with ``envelope``/``geometry``, no ``crs``) would
    crash those reads. This adapter returns a view that always exposes the
    legacy fields, leaving other entry keys (``tbox``, ``details``, ...)
    intact.
    """
    if not isinstance(entry, dict):
        return entry
    if "envelope" not in entry and "geometry" not in entry:
        return entry  # already legacy

    from .geospatial_extent import to_canonical, to_legacy

    canonical = to_canonical(entry)
    if canonical is None:
        return entry
    legacy = to_legacy(canonical)
    view = dict(entry)
    view.update(legacy)
    return view


def bbox_merge(metadata, origin):
    """
    Function purpose: merge bounding boxes

    Args:
        metadata: metadata with geoextent extraction from multiple files (dict)
                 Each file should have a "bbox" field with [minx, miny, maxx, maxy] format
                 and a "crs" field with CRS identifier
        origin: folder path or filepath (str)

    Returns:
        Canonical ``GeospatialExtent`` (``envelope`` + ``geometry`` +
        ``convex_hull=False``) in EPSG:4326 lon/lat, or ``None`` when no
        entry has an identifiable geographic extent. Callers that still
        need the legacy ``{bbox, crs}`` shape should wrap the result with
        ``geoextent.lib.geospatial_extent.to_legacy``.

    Note: All coordinates are expected to be in [longitude, latitude] order (GeoJSON standard)
    """
    logger.debug("metadata {}".format(metadata))
    boxes_extent = []
    num_files = len(metadata.items())
    for x, raw_y in metadata.items():
        y = _adapt_entry_for_merge(raw_y)
        if isinstance(y, dict):
            try:
                # Check if we have EPSG code or WKT definition
                if "crs" in y:
                    bbox_extent = [y["bbox"], y["crs"], "epsg"]
                    boxes_extent.append(bbox_extent)
                elif "crs_wkt" in y:
                    bbox_extent = [y["bbox"], y["crs_wkt"], "wkt"]
                    boxes_extent.append(bbox_extent)
                else:
                    logger.debug(
                        "{} does not have CRS information (neither EPSG nor WKT)".format(
                            x
                        )
                    )
            except Exception as e:
                logger.debug(
                    "{} does not have identifiable geographical extent (CRS+bbox): {}".format(
                        x, e
                    )
                )
                pass
    if len(boxes_extent) == 0:
        logger.debug(
            " ** {} does not have geometries with identifiable geographical extent (CRS+bbox)".format(
                origin
            )
        )
        return None
    elif len(boxes_extent) > 0:

        multipolygon = ogr.Geometry(ogr.wkbMultiPolygon)
        des_crs = ogr.osr.SpatialReference()
        des_crs.ImportFromEPSG(WGS84_EPSG_ID)
        # Set traditional GIS axis order (lon, lat) for consistency with GeoJSON
        des_crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        multipolygon.AssignSpatialReference(des_crs)

        for bbox in boxes_extent:

            try:
                box = ogr.Geometry(ogr.wkbLinearRing)
                box.AddPoint(bbox[0][0], bbox[0][1])
                box.AddPoint(bbox[0][2], bbox[0][1])
                box.AddPoint(bbox[0][2], bbox[0][3])
                box.AddPoint(bbox[0][0], bbox[0][3])
                box.AddPoint(bbox[0][0], bbox[0][1])

                # Check if transformation is needed
                crs_type = bbox[2]  # "epsg" or "wkt"
                crs_value = bbox[1]

                needs_transform = False
                if crs_type == "epsg" and crs_value != str(WGS84_EPSG_ID):
                    needs_transform = True
                elif crs_type == "wkt":
                    needs_transform = True

                if needs_transform:
                    source = osr.SpatialReference()

                    if crs_type == "epsg":
                        source.ImportFromEPSG(int(crs_value))
                    elif crs_type == "wkt":
                        source.ImportFromWkt(crs_value)

                    # Set traditional GIS axis order for source CRS (x/lon/easting, y/lat/northing)
                    source.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                    transform = osr.CoordinateTransformation(source, des_crs)
                    box.Transform(transform)

                polygon = ogr.Geometry(ogr.wkbPolygon)
                polygon.AddGeometry(box)
                multipolygon.AddGeometry(polygon)

            except Exception as e:
                logger.debug(
                    "Error extracting geographic extent. CRS {} ({}) may be invalid. Error: {}".format(
                        bbox[1], crs_type, e
                    )
                )
                continue

        num_geo_files = multipolygon.GetGeometryCount() / 4
        if num_geo_files > 0:
            logger.debug(
                "{} contains {} geometries out of {} with identifiable geographic extent".format(
                    origin, int(num_geo_files), num_files
                )
            )
            env = multipolygon.GetEnvelope()
            from .geospatial_extent import make_extent

            return make_extent(
                envelope=[env[0], env[2], env[1], env[3]],
                convex_hull=False,
            )
        logger.debug(
            " {} does not have geometries with identifiable geographical extent (CRS+bbox)".format(
                origin
            )
        )
    return None


def convex_hull_merge(metadata, origin):
    """
    Function purpose: merge convex hulls by creating a convex hull from all individual geometries

    Args:
        metadata: metadata with geoextent extraction from multiple files (dict)
                 Each file should have:
                 - "bbox" field: either [minx, miny, maxx, maxy] or coordinate array
                 - "crs" field: CRS identifier
                 - "convex_hull" field: True if convex hull data is available
        origin: folder path or filepath (str)

    Returns:
        Canonical ``GeospatialExtent`` (``envelope`` + ``geometry`` Polygon +
        ``convex_hull=True``) in EPSG:4326 lon/lat. Falls back to
        ``bbox_merge`` (still returning canonical, with
        ``convex_hull=False``) when the convex hull cannot be calculated.
        ``None`` when no entry has an identifiable geographic extent.
        Callers that need the legacy ``{bbox, crs}`` shape should wrap the
        result with ``geoextent.lib.geospatial_extent.to_legacy``.

    Note: All coordinates are expected to be in [longitude, latitude] order (GeoJSON standard)
    """
    logger.debug("convex hull metadata {}".format(metadata))
    geometries = []
    num_files = len(metadata.items())

    for x, raw_y in metadata.items():
        y = _adapt_entry_for_merge(raw_y)
        if isinstance(y, dict):
            try:
                if "convex_hull" in y and "bbox" in y and "crs" in y:
                    # If we have an existing convex hull geometry from the vector handler, use it
                    bbox = y["bbox"]
                    crs = y["crs"]

                    # Check if bbox contains actual convex hull coordinates
                    if (
                        isinstance(bbox, dict)
                        and bbox.get("type") == "Polygon"
                        and "coordinates" in bbox
                    ):
                        # This is GeoJSON polygon format with actual convex hull geometry data
                        coords = bbox["coordinates"][0]  # Get the outer ring

                        # Create a polygon from the convex hull coordinates
                        ring = ogr.Geometry(ogr.wkbLinearRing)
                        for coord in coords:
                            ring.AddPoint(coord[0], coord[1])

                        polygon = ogr.Geometry(ogr.wkbPolygon)
                        polygon.AddGeometry(ring)
                    elif (
                        isinstance(bbox, list)
                        and len(bbox) >= 2
                        and isinstance(bbox[0], list)
                    ):
                        # Vertex-list convex hull (typically from handle_text /
                        # NER, where 2 places ⇒ 2-vertex line, 3+ places ⇒
                        # polygon ring). The original code only handled
                        # ``len(bbox) > 4``; 2- and 3- and 4-vertex hulls fell
                        # through to the catch-all ``continue`` and silently
                        # dropped the geometry, so a merge of
                        # ``--text "Denmark to Belgium"`` + a 2-place text
                        # file produced no merged bbox at all. Promote
                        # degenerate hulls (point/line) to thin rectangles so
                        # they survive the union with peer geometries.
                        epsilon = 1e-10
                        box = ogr.Geometry(ogr.wkbLinearRing)
                        if len(bbox) == 2:
                            (x1, y1), (x2, y2) = bbox[0], bbox[1]
                            if x1 == x2 and y1 == y2:
                                # Two identical points — treat as a single
                                # point hull.
                                box.AddPoint(x1 - epsilon, y1 - epsilon)
                                box.AddPoint(x1 + epsilon, y1 - epsilon)
                                box.AddPoint(x1 + epsilon, y1 + epsilon)
                                box.AddPoint(x1 - epsilon, y1 + epsilon)
                                box.AddPoint(x1 - epsilon, y1 - epsilon)
                            else:
                                # Line segment hull — thin rectangle around it
                                # so OGR's union has a valid 2D geometry.
                                # Offset perpendicular to the segment.
                                dx, dy = x2 - x1, y2 - y1
                                length = (dx * dx + dy * dy) ** 0.5 or 1.0
                                nx, ny = -dy / length * epsilon, dx / length * epsilon
                                box.AddPoint(x1 + nx, y1 + ny)
                                box.AddPoint(x2 + nx, y2 + ny)
                                box.AddPoint(x2 - nx, y2 - ny)
                                box.AddPoint(x1 - nx, y1 - ny)
                                box.AddPoint(x1 + nx, y1 + ny)  # close ring
                        else:
                            # 3+ vertices — proper polygon ring. The last
                            # vertex may or may not equal the first (closed
                            # ring); AddPoint handles either.
                            for coord in bbox:
                                box.AddPoint(coord[0], coord[1])
                            # Ensure the ring closes.
                            if bbox[0] != bbox[-1]:
                                box.AddPoint(bbox[0][0], bbox[0][1])
                        polygon = ogr.Geometry(ogr.wkbPolygon)
                        polygon.AddGeometry(box)
                    elif (
                        isinstance(bbox, list)
                        and len(bbox) == 1
                        and isinstance(bbox[0], list)
                        and len(bbox[0]) == 2
                    ):
                        # This is a single point coordinate [[x, y]]
                        x, y = bbox[0]
                        epsilon = 1e-10  # Small value to avoid degenerate polygon
                        box = ogr.Geometry(ogr.wkbLinearRing)
                        box.AddPoint(x - epsilon, y - epsilon)
                        box.AddPoint(x + epsilon, y - epsilon)
                        box.AddPoint(x + epsilon, y + epsilon)
                        box.AddPoint(x - epsilon, y + epsilon)
                        box.AddPoint(x - epsilon, y - epsilon)  # close ring

                        polygon = ogr.Geometry(ogr.wkbPolygon)
                        polygon.AddGeometry(box)
                    elif isinstance(bbox, list) and len(bbox) == 4:
                        # This is a regular bounding box [minx, miny, maxx, maxy] - create rectangle
                        min_x, min_y, max_x, max_y = bbox

                        # Check for degenerate cases
                        if min_x == max_x and min_y == max_y:
                            # Point data - create a very small rectangle around the point
                            epsilon = 1e-10  # Small value to avoid degenerate polygon
                            box = ogr.Geometry(ogr.wkbLinearRing)
                            box.AddPoint(min_x - epsilon, min_y - epsilon)
                            box.AddPoint(min_x + epsilon, min_y - epsilon)
                            box.AddPoint(min_x + epsilon, min_y + epsilon)
                            box.AddPoint(min_x - epsilon, min_y + epsilon)
                            box.AddPoint(min_x - epsilon, min_y - epsilon)  # close ring
                        elif min_x == max_x or min_y == max_y:
                            # Line data - create a thin rectangle
                            epsilon = 1e-10
                            if min_x == max_x:
                                # vertical line
                                box = ogr.Geometry(ogr.wkbLinearRing)
                                box.AddPoint(min_x - epsilon, min_y)
                                box.AddPoint(min_x + epsilon, min_y)
                                box.AddPoint(min_x + epsilon, max_y)
                                box.AddPoint(min_x - epsilon, max_y)
                                box.AddPoint(min_x - epsilon, min_y)  # close ring
                            else:
                                # horizontal line
                                box = ogr.Geometry(ogr.wkbLinearRing)
                                box.AddPoint(min_x, min_y - epsilon)
                                box.AddPoint(max_x, min_y - epsilon)
                                box.AddPoint(max_x, min_y + epsilon)
                                box.AddPoint(min_x, min_y + epsilon)
                                box.AddPoint(min_x, min_y - epsilon)  # close ring
                        else:
                            # Normal rectangle
                            box = ogr.Geometry(ogr.wkbLinearRing)
                            box.AddPoint(min_x, min_y)  # min_x, min_y
                            box.AddPoint(max_x, min_y)  # max_x, min_y
                            box.AddPoint(max_x, max_y)  # max_x, max_y
                            box.AddPoint(min_x, max_y)  # min_x, max_y
                            box.AddPoint(min_x, min_y)  # close ring

                        polygon = ogr.Geometry(ogr.wkbPolygon)
                        polygon.AddGeometry(box)
                    else:
                        # Skip invalid bbox formats (empty lists, etc.)
                        continue

                    # Transform to WGS84 if necessary
                    if crs != str(WGS84_EPSG_ID):
                        source = osr.SpatialReference()
                        source.ImportFromEPSG(int(crs))
                        # Set traditional GIS axis order for source CRS (x/lon/easting, y/lat/northing)
                        source.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                        des_crs = osr.SpatialReference()
                        des_crs.ImportFromEPSG(WGS84_EPSG_ID)
                        # Set traditional GIS axis order (lon, lat) for consistency with GeoJSON
                        des_crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                        transform = osr.CoordinateTransformation(source, des_crs)
                        polygon.Transform(transform)

                    geometries.append(polygon)
                elif "bbox" in y and "crs" in y:
                    # Fallback to bbox if no convex hull flag
                    bbox = y["bbox"]
                    crs = y["crs"]

                    # Create a polygon from the bounding box
                    box = ogr.Geometry(ogr.wkbLinearRing)
                    box.AddPoint(bbox[0], bbox[1])
                    box.AddPoint(bbox[2], bbox[1])
                    box.AddPoint(bbox[2], bbox[3])
                    box.AddPoint(bbox[0], bbox[3])
                    box.AddPoint(bbox[0], bbox[1])

                    polygon = ogr.Geometry(ogr.wkbPolygon)
                    polygon.AddGeometry(box)

                    # Transform to WGS84 if necessary
                    if crs != str(WGS84_EPSG_ID):
                        source = osr.SpatialReference()
                        source.ImportFromEPSG(int(crs))
                        # Set traditional GIS axis order for source CRS (x/lon/easting, y/lat/northing)
                        source.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                        des_crs = osr.SpatialReference()
                        des_crs.ImportFromEPSG(WGS84_EPSG_ID)
                        # Set traditional GIS axis order (lon, lat) for consistency with GeoJSON
                        des_crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
                        transform = osr.CoordinateTransformation(source, des_crs)
                        polygon.Transform(transform)

                    geometries.append(polygon)
            except Exception as e:
                logger.debug(
                    "{} does not have identifiable geographical extent for convex hull: {}".format(
                        x, e
                    )
                )
                pass

    if len(geometries) == 0:
        logger.debug(
            " ** {} does not have geometries with identifiable geographical extent for convex hull".format(
                origin
            )
        )
        return None
    elif len(geometries) > 0:
        try:
            # Create a geometry collection from all geometries
            geom_collection = ogr.Geometry(ogr.wkbGeometryCollection)
            for geom in geometries:
                geom_collection.AddGeometry(geom)

            # Calculate convex hull of all geometries together
            convex_hull = geom_collection.ConvexHull()

            if convex_hull is None:
                logger.warning(
                    "Could not calculate convex hull for merged geometries from {} - "
                    "insufficient data points or collinear coordinates. Falling back to bounding box.".format(
                        origin
                    )
                )
                # Fall back to regular bounding box merge
                return bbox_merge(metadata, origin)

            # Extract the actual convex hull coordinates for the merged result
            convex_hull_coords = []

            # Handle all polygon variants (2D, 3D, measured, etc.)
            geometry_type = convex_hull.GetGeometryType()

            # Check if it's a polygon (including 2.5D, 3D variants)
            if geometry_type in [
                ogr.wkbPolygon,
                ogr.wkbPolygon25D,
                ogr.wkbPolygonM,
                ogr.wkbPolygonZM,
            ]:
                # Get the exterior ring
                ring = convex_hull.GetGeometryRef(0)
                if ring is not None:
                    point_count = ring.GetPointCount()
                    for i in range(point_count):
                        x, y, z = ring.GetPoint(i)
                        convex_hull_coords.append([x, y])
            else:
                # Flatten the geometry type to handle 2.5D variants
                base_geometry_type = ogr.Geometry.wkbFlatten(geometry_type)

                if base_geometry_type == ogr.wkbPolygon:
                    # Get the exterior ring
                    ring = convex_hull.GetGeometryRef(0)
                    if ring is not None:
                        point_count = ring.GetPointCount()
                        for i in range(point_count):
                            x, y, z = ring.GetPoint(i)
                            convex_hull_coords.append([x, y])

            from .geospatial_extent import _close_ring, make_extent

            logger.debug(
                "{} contains {} geometries with convex hull merged".format(
                    origin, len(geometries)
                )
            )
            return make_extent(
                geometry={
                    "type": "Polygon",
                    "coordinates": [_close_ring(convex_hull_coords)],
                },
                convex_hull=True,
            )

        except Exception as e:
            logger.warning(
                "Error calculating merged convex hull for {}: {}. Falling back to bounding box.".format(
                    origin, e
                )
            )
            # Fall back to regular bounding box merge
            return bbox_merge(metadata, origin)

    return None


def tbox_merge(metadata, path, time_format=None):
    """
    Function purpose: Merge time boxes
    metadata: metadata with geoextent extraction from multiple files (dict)
    path: path of directory being merged
    time_format: output time format (None for default, preset name, or strftime string)
    Output: Merged tbox
    """
    boxes = []
    num_files = len(metadata.items())
    for x, y in metadata.items():
        if isinstance(y, dict):
            try:
                boxes.append(y["tbox"][0])
                boxes.append(y["tbox"][1])
            except:
                pass

    num_time_files = len(boxes)
    if num_time_files == 0:
        logger.debug(
            " ** Directory {} does not have files with identifiable temporal extent".format(
                path
            )
        )
        return None

    else:
        # Parse date strings flexibly (they may be in different formats)
        # Two paths:
        # 1) Standard stdlib parses (CE-only, supports time-of-day formats).
        # 2) Signed ISO fallback for negative years / deep-time mentions
        #    emitted by the text/NER pipeline (issue #112), which Python's
        #    datetime cannot represent.
        _parse_formats = [
            "%Y-%m-%dT%H:%M:%SZ",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%d",
        ]
        parsed_boxes = []  # CE-range mentions, parsed to datetime
        signed_boxes = []  # signed-ISO strings (year tuple, original string)
        for date_str in boxes:
            parsed = None
            for fmt in _parse_formats:
                try:
                    parsed = datetime.datetime.strptime(date_str, fmt)
                    break
                except ValueError:
                    continue
            if parsed is not None:
                parsed_boxes.append(parsed)
                continue
            signed = parse_signed_iso(date_str)
            if signed is not None:
                signed_boxes.append((signed, date_str))
                continue
            logger.warning(
                "Cannot parse date '{}' in tbox_merge, skipping".format(date_str)
            )

        if not parsed_boxes and not signed_boxes:
            return None

        # If only CE dates are present, preserve the original behaviour
        # (honour --time-format, including iso8601 with time-of-day).
        if not signed_boxes:
            out_fmt = resolve_time_format(time_format)
            min_date = min(parsed_boxes).strftime(out_fmt)
            max_date = max(parsed_boxes).strftime(out_fmt)
            time_ext = [min_date, max_date]
        else:
            # Mixed (or deep-time) — fall back to signed ISO compare. Lift
            # CE datetimes into signed-ISO tuples to compare uniformly.
            tuples = list(signed_boxes)
            for dt in parsed_boxes:
                key = (dt.year, dt.month, dt.day)
                tuples.append((key, signed_iso_format(dt.year, dt.month, dt.day)))
            tuples.sort(key=lambda t: t[0])
            time_ext = [tuples[0][1], tuples[-1][1]]
            if time_format is not None:
                logger.debug(
                    "tbox_merge: --time-format is not applied when deep-time "
                    "(pre-CE) mentions are present; signed ISO year format is used."
                )

        logger.debug(
            "Folder {} contains {} files out of {} with identifiable temporal extent".format(
                path, int(num_time_files), num_files
            )
        )

    return time_ext


def transform_bbox(x):
    """
    Function purpose: Transform bounding box (str) into geometry
    x: bounding box (str)
    """

    try:
        ring = ogr.Geometry(ogr.wkbLinearRing)
        ring.AddPoint(x[0], x[1])
        ring.AddPoint(x[2], x[1])
        ring.AddPoint(x[2], x[3])
        ring.AddPoint(x[0], x[3])
        ring.CloseRings()
        # Create polygon
        poly = ogr.Geometry(ogr.wkbPolygon)
        poly.AddGeometry(ring)
        poly.FlattenTo2D()
        bbox = poly.ExportToWkt()

    except:

        bbox = None

    return bbox


def transform_tbox(x):
    """
    Function purpose: Transform time box (list) into int
    x: time box (list)
    """

    if x is None:
        return None
    elif isinstance(x, list):
        return str(x[0]) + "/" + str(x[1])


def extract_details(details):
    """
    Function purpose: Extracts details from geoextent extraction
    details: dictionary with geoextent extraction
    Output: dataframe organized by filename, file format, handler, bbox, tbox and crs by file.
    """

    filename = []
    file_format = []
    handler = []
    bbox = []
    tbox = []
    crs = []

    for i in details:

        file = details[i]

        if file is None:
            filename.append([i])
            file_format_v = os.path.splitext(i)[1][1:]
            if file_format_v == "":
                file_format_v = "undetected"
            file_format.append([file_format_v])
            handler.append([None])
            bbox.append([None])
            tbox.append([None])
            crs.append([None])
        else:
            filename.append([i])
            file_format.append([file.get("format")])
            handler_v = file.get("geoextent_handler")
            bbox_v = file.get("bbox")
            tbox_v = file.get("tbox")
            crs_v = file.get("crs")
            handler.append([handler_v])
            bbox.append([bbox_v])
            tbox.append([tbox_v])
            crs.append([crs_v])

            if file.get("format") == "folder":
                details_folder = extract_details(file["details"])
                filename.append(details_folder["filename"])
                file_format.append(details_folder["format"])
                handler.append(details_folder["handler"])
                bbox.append(details_folder["bbox"])
                tbox.append(details_folder["tbox"])
                crs.append(details_folder["crs"])

    if any(isinstance(i, list) for i in filename):
        filename = list(itertools.chain.from_iterable(filename))
        file_format = list(itertools.chain.from_iterable(file_format))
        handler = list(itertools.chain.from_iterable(handler))
        bbox = list(itertools.chain.from_iterable(bbox))
        tbox = list(itertools.chain.from_iterable(tbox))
        crs = list(itertools.chain.from_iterable(crs))

    d = {
        "filename": filename,
        "format": file_format,
        "handler": handler,
        "bbox": bbox,
        "tbox": tbox,
        "crs": crs,
    }
    files = pd.DataFrame(d)
    return files


def extract_output(result, files, current_version):
    """
    Function purpose: Extracts final output from geoextent including all files and containing folder
    result: geoextent output from extraction
    files: user input for initial extraction (e.g name of the main folder)
    current_version: Current geoextent version
    Output: Dataframe with geoextent of all files AND final output (merge) of user request
    """
    filename = files
    file_format = result.get("format")
    handler = "geoextent:" + current_version
    bbox = result.get("bbox")
    tbox = result.get("tbox")
    crs = result.get("crs")

    new_row = {
        "filename": filename,
        "format": file_format,
        "handler": handler,
        "bbox": bbox,
        "tbox": tbox,
        "crs": crs,
    }

    df = extract_details(result["details"])
    df = pd.concat([df, pd.DataFrame([new_row])], ignore_index=True)
    df["bbox"] = df["bbox"].apply(transform_bbox)
    df["tbox"] = df["tbox"].apply(transform_tbox)
    return df


def is_doi(val):
    """
    Function purpose: Returns None if val doesn't match pattern of a DOI.
    http://en.wikipedia.org/wiki/Digital_object_identifier.
    """
    return doi_regexp.match(val)


def normalize_doi(val):
    """
    Function purpose: Return just the DOI (e.g. 10.1234/jshd123)
    from a val that could include a url or doi
    (e.g. https://doi.org/10.1234/jshd123)
    val: DOI or URL (str)
    """
    m = doi_regexp.match(val)
    return m.group(2)


def create_geopackage(df, filename):
    """
    Function purpose: Creates a geopackage file
    df: dataframe from extract_output result
    filename: Name for the Geopackage file
    """
    sr4326 = osr.SpatialReference()
    sr4326.ImportFromEPSG(WGS84_EPSG_ID)

    if os.path.exists(filename):
        os.remove(filename)
        logger.warning("Overwriting {} ".format(filename))

    ds = ogr.GetDriverByName("GPKG").CreateDataSource(filename)
    lyr = ds.CreateLayer("files", geom_type=ogr.wkbPolygon, srs=sr4326)
    lyr.CreateField(ogr.FieldDefn("filename", ogr.OFTString))
    lyr.CreateField(ogr.FieldDefn("handler", ogr.OFTString))
    lyr.CreateField(ogr.FieldDefn("format", ogr.OFTString))
    lyr.CreateField(ogr.FieldDefn("tbox", ogr.OFTString))
    lyr.CreateField(ogr.FieldDefn("crs", ogr.OFTString))

    for i in range(len(df)):
        feat = ogr.Feature(lyr.GetLayerDefn())
        feat["filename"] = df.loc[i, "filename"]
        feat["format"] = df.loc[i, "format"]
        feat["tbox"] = df.loc[i, "tbox"]
        feat["handler"] = df.loc[i, "handler"]
        feat["crs"] = df.loc[i, "crs"]
        if df.loc[i, "bbox"] is not None:
            feat.SetGeometry(ogr.CreateGeometryFromWkt(df.loc[i, "bbox"]))
        lyr.CreateFeature(feat)

    ds = None


def path_output(path):

    if os.path.isdir(path):
        logger.error("Output must be a file, not a directory ")
        raise ValueError("Output must be a file, not a directory: {}".format(path))

    folder_path = os.path.split(path)[0]
    user_path = Path(folder_path)
    if user_path.exists():
        absolute_file_path = user_path.as_posix() + "/" + os.path.split(path)[1]
    else:
        logger.error("Output target directory does not exist: {}".format(path))
        raise ValueError("Output target directory does not exist: {}".format(path))
    return absolute_file_path


def _swap_to_geojson_order(bbox):
    """Swap coordinates from EPSG:4326 native [lat, lon] back to GeoJSON [lon, lat] (RFC 7946).

    Handles all bbox formats: simple list, coordinate pair list, GeoJSON Polygon dict.
    """
    if isinstance(bbox, dict) and bbox.get("type") == "Polygon":
        new_coords = []
        for ring in bbox.get("coordinates", []):
            new_coords.append([[coord[1], coord[0]] for coord in ring])
        return {"type": "Polygon", "coordinates": new_coords}
    elif isinstance(bbox, list) and len(bbox) > 0:
        if isinstance(bbox[0], list):
            return [[coord[1], coord[0]] for coord in bbox]
        elif len(bbox) == 4:
            return [bbox[1], bbox[0], bbox[3], bbox[2]]
        elif len(bbox) == 2:
            return [bbox[1], bbox[0]]
    return bbox


def is_geometry_a_point(bbox, is_convex_hull=False, tolerance=1e-6):
    """
    Determine if a geometry is actually a point (all coordinates are the same within tolerance)

    Args:
        bbox: Bounding box or coordinates in various formats
        is_convex_hull: Whether this is a convex hull geometry
        tolerance: Tolerance for coordinate comparison (default 1e-6)

    Returns:
        tuple: (is_point, point_coords) where is_point is bool and point_coords is [x, y] or None
    """
    if isinstance(bbox, dict) and bbox.get("type") == "Polygon":
        # GeoJSON polygon format - check if all coordinates are the same
        try:
            coords = bbox["coordinates"][0]  # Get outer ring
            if len(coords) < 2:
                return False, None

            # Check if all coordinates are the same within tolerance
            first_coord = coords[0]
            for coord in coords[1:]:
                if (
                    abs(coord[0] - first_coord[0]) > tolerance
                    or abs(coord[1] - first_coord[1]) > tolerance
                ):
                    return False, None

            return True, first_coord[:2]  # Return just [x, y]
        except (KeyError, IndexError, TypeError):
            return False, None

    elif (
        is_convex_hull
        and isinstance(bbox, list)
        and len(bbox) > 0
        and isinstance(bbox[0], list)
    ):
        # Convex hull coordinates format - check if all points are the same
        try:
            if len(bbox) < 2:
                return False, None

            first_coord = bbox[0]
            for coord in bbox[1:]:
                if (
                    abs(coord[0] - first_coord[0]) > tolerance
                    or abs(coord[1] - first_coord[1]) > tolerance
                ):
                    return False, None

            return True, first_coord[:2]  # Return just [x, y]
        except (IndexError, TypeError):
            return False, None

    elif isinstance(bbox, list) and len(bbox) == 4:
        # Regular bounding box [minx, miny, maxx, maxy]
        try:
            minx, miny, maxx, maxy = bbox
            if abs(minx - maxx) <= tolerance and abs(miny - maxy) <= tolerance:
                # All coordinates are the same within tolerance - it's a point
                return True, [minx, miny]
            return False, None
        except (ValueError, TypeError):
            return False, None

    return False, None


def create_extraction_metadata(inputs, version, output_data=None):
    """
    Create extraction metadata for geoextent output

    Args:
        inputs: List of input paths/URLs/identifiers
        version: Geoextent version string
        output_data: Optional dict containing extraction statistics

    Returns:
        Dict containing extraction metadata
    """
    metadata = {
        "version": version,
        "inputs": inputs if isinstance(inputs, list) else [inputs],
    }

    # Add statistics if output data is provided
    if output_data:
        stats = {}
        total_size_bytes = 0

        # Count files processed from details
        if "details" in output_data and isinstance(output_data["details"], dict):
            # Count all files in details (could be nested from directories)
            details_dict = output_data["details"]
            total_files = 0
            files_with_extent = 0

            for key, detail in details_dict.items():
                if isinstance(detail, dict):
                    # Check if this is a nested structure (from directory processing)
                    if "details" in detail and isinstance(detail["details"], dict):
                        # This is a directory result with nested files
                        total_files += len(detail["details"])
                        files_with_extent += sum(
                            1
                            for subdetail in detail["details"].values()
                            if isinstance(subdetail, dict)
                            and subdetail.get("bbox") is not None
                        )
                        # Use tracked file_size_bytes from nested files
                        for subdetail in detail["details"].values():
                            if (
                                isinstance(subdetail, dict)
                                and "file_size_bytes" in subdetail
                            ):
                                total_size_bytes += subdetail["file_size_bytes"]
                    else:
                        # This is a single file result
                        total_files += 1
                        if detail.get("bbox") is not None:
                            files_with_extent += 1
                        # Use tracked file_size_bytes
                        if "file_size_bytes" in detail:
                            total_size_bytes += detail["file_size_bytes"]

            stats["files_processed"] = total_files
            stats["files_with_extent"] = files_with_extent
        else:
            # Single file case
            stats["files_processed"] = 1
            stats["files_with_extent"] = 1 if output_data.get("bbox") is not None else 0
            # Use tracked file_size_bytes from output_data
            if "file_size_bytes" in output_data:
                total_size_bytes = output_data["file_size_bytes"]

        # Convert bytes to human-readable format using humanfriendly
        stats["total_size"] = humanfriendly.format_size(total_size_bytes, binary=True)

        metadata["statistics"] = stats

    # Surface follow chain info if present
    if output_data and isinstance(output_data, dict) and "followed" in output_data:
        metadata["followed"] = output_data["followed"]

    return metadata


def create_geojson_feature_collection(
    extent_output, extraction_metadata=None, native_order=False
):
    """
    Convert geoextent output to a valid GeoJSON FeatureCollection

    GeoJSON coordinates always use [longitude, latitude] order per RFC 7946,
    regardless of the --legacy flag or axis order setting.

    Args:
        extent_output: Dict containing the geoextent output
        extraction_metadata: Optional dict with extraction metadata (inputs, version, statistics)
        native_order: If True, input bbox is in EPSG:4326 native [lat, lon] order and
                      coordinates will be swapped back to [lon, lat] for RFC 7946 compliance

    Returns:
        Dict containing a GeoJSON FeatureCollection with a single Feature
    """
    if not extent_output or not extent_output.get("bbox"):
        return extent_output

    bbox = extent_output.get("bbox")
    is_convex_hull = extent_output.get("convex_hull", False)

    # If input is in native EPSG:4326 order [lat, lon], swap back to [lon, lat] for GeoJSON
    if native_order:
        bbox = _swap_to_geojson_order(bbox)

    # Check if the geometry is actually a point
    is_point, point_coords = is_geometry_a_point(bbox, is_convex_hull)

    if is_point and point_coords:
        # Log warning that we're creating a point geometry instead of requested polygon
        if is_convex_hull:
            logger.warning(
                f"Geometry at {point_coords} is a single point, creating Point geometry instead of convex hull"
            )
        else:
            logger.warning(
                f"Geometry at {point_coords} is a single point, creating Point geometry instead of bounding box"
            )

        # Create Point geometry
        geom = {"type": "Point", "coordinates": point_coords}
    else:
        # Convert bbox to GeoJSON geometry format (existing logic)
        if isinstance(bbox, dict) and bbox.get("type") == "Polygon":
            # Already in GeoJSON format
            geom = bbox
        elif (
            is_convex_hull
            and isinstance(bbox, list)
            and len(bbox) > 0
            and isinstance(bbox[0], list)
        ):
            # Handle convex hull coordinates (array of [x,y] points)
            geom = convex_hull_coords_to_geojson(bbox)
        elif isinstance(bbox, list) and len(bbox) == 4:
            # Handle regular bounding box [min_x, min_y, max_x, max_y]
            geom = bbox_to_geojson(bbox)
        else:
            # Fallback: return original output if bbox format is not recognized
            return extent_output

    # Properties that should go to geoextent_extraction instead of feature properties
    extraction_props = [
        "format",
        "geoextent_handler",
        "crs",
        "convex_hull",
        "file_size_bytes",
    ]

    # Create minimal feature properties (only keep placename and custom properties)
    properties = {}

    # Add placename if available
    if "placename" in extent_output:
        properties["placename"] = extent_output["placename"]

    # Add any other properties that are not extraction metadata
    for key, value in extent_output.items():
        if key not in ["bbox", "details"] + extraction_props and key != "placename":
            properties[key] = value

    # Create the Feature with minimal properties
    feature = {"type": "Feature", "geometry": geom, "properties": properties}

    # Create the FeatureCollection
    feature_collection = {"type": "FeatureCollection", "features": [feature]}

    # Add details as a separate property if present (for directory/multiple file processing)
    if "details" in extent_output:
        feature_collection["details"] = extent_output["details"]

    # Add or enhance extraction metadata if provided
    if extraction_metadata is not None:
        # Add extraction-specific properties to metadata
        if "format" in extent_output:
            extraction_metadata["format"] = extent_output["format"]
        if "geoextent_handler" in extent_output:
            extraction_metadata["geoextent_handler"] = extent_output[
                "geoextent_handler"
            ]
        if "crs" in extent_output:
            extraction_metadata["crs"] = extent_output["crs"]

        # Add extent_type
        if is_point:
            extraction_metadata["extent_type"] = "point"
        else:
            extraction_metadata["extent_type"] = (
                "convex_hull" if is_convex_hull else "bounding_box"
            )

        feature_collection["geoextent_extraction"] = extraction_metadata

    return feature_collection


def format_extent_output(
    extent_output, output_format="geojson", extraction_metadata=None, native_order=False
):
    """
    Convert geoextent output to different formats

    For GeoJSON format, coordinates always use [lon, lat] per RFC 7946.
    For WKT/WKB formats, coordinate order follows the axis order setting.

    Args:
        extent_output: Dict containing the geoextent output
        output_format: String specifying the output format ("geojson", "wkt", "wkb")
        extraction_metadata: Optional dict with extraction metadata (inputs, version, statistics)
        native_order: If True, input is in EPSG:4326 native [lat, lon] order (passed to GeoJSON construction)

    Returns:
        Dict with formatted output - for GeoJSON format, returns a FeatureCollection
    """
    if not extent_output:
        return extent_output

    # For GeoJSON format, create a proper FeatureCollection
    if output_format.lower() == "geojson" and extent_output.get("bbox"):
        return create_geojson_feature_collection(
            extent_output, extraction_metadata, native_order=native_order
        )

    # For other formats or when no bbox present, use the original logic
    if not extent_output.get("bbox"):
        return extent_output

    # Work with a copy to avoid modifying the original
    formatted_output = extent_output.copy()

    bbox = extent_output.get("bbox")
    is_convex_hull = extent_output.get("convex_hull", False)

    if bbox:
        if (
            is_convex_hull
            and isinstance(bbox, list)
            and len(bbox) > 0
            and isinstance(bbox[0], list)
        ):
            # Handle convex hull coordinates (array of [x,y] points)
            if output_format.lower() == "wkt":
                formatted_output["bbox"] = convex_hull_coords_to_wkt(bbox)
            elif output_format.lower() == "wkb":
                formatted_output["bbox"] = convex_hull_coords_to_wkb(bbox)
        elif isinstance(bbox, dict) and bbox.get("type") == "Polygon":
            # Handle GeoJSON polygon format (from convex hull)
            if output_format.lower() == "wkt":
                # Convert GeoJSON polygon coordinates to WKT
                coords = bbox["coordinates"][0]
                formatted_output["bbox"] = convex_hull_coords_to_wkt(coords)
            elif output_format.lower() == "wkb":
                # Convert GeoJSON polygon coordinates to WKB
                coords = bbox["coordinates"][0]
                formatted_output["bbox"] = convex_hull_coords_to_wkb(coords)
        elif isinstance(bbox, list) and len(bbox) == 4:
            # Handle regular bounding box [min_x, min_y, max_x, max_y]
            if output_format.lower() == "wkt":
                formatted_output["bbox"] = bbox_to_wkt(bbox)
            elif output_format.lower() == "wkb":
                formatted_output["bbox"] = bbox_to_wkb(bbox)

    # Handle details if present (for directories/multiple files)
    if "details" in formatted_output and isinstance(formatted_output["details"], dict):
        for key, detail in formatted_output["details"].items():
            if isinstance(detail, dict):
                formatted_output["details"][key] = format_extent_output(
                    detail, output_format
                )

    return formatted_output


def bbox_to_wkt(bbox):
    """
    Convert bounding box coordinates to WKT POLYGON format

    Coordinate order follows the axis order setting:
    - Default (native EPSG:4326): [minlat, minlon, maxlat, maxlon]
    - Legacy mode: [minlon, minlat, maxlon, maxlat]

    Args:
        bbox: List of 4 coordinates in the current axis order

    Returns:
        String containing WKT polygon representation
    """
    if not bbox or len(bbox) != 4:
        return None

    minx, miny, maxx, maxy = bbox
    wkt = f"POLYGON(({minx} {miny},{maxx} {miny},{maxx} {maxy},{minx} {maxy},{minx} {miny}))"
    return wkt


def bbox_to_wkb(bbox):
    """
    Convert bounding box coordinates to WKB (Well-Known Binary) format

    Coordinate order follows the axis order setting:
    - Default (native EPSG:4326): [minlat, minlon, maxlat, maxlon]
    - Legacy mode: [minlon, minlat, maxlon, maxlat]

    Args:
        bbox: List of 4 coordinates in the current axis order

    Returns:
        String containing hexadecimal WKB representation
    """
    if not bbox or len(bbox) != 4:
        return None

    # Create WKT first, then convert to WKB using OGR
    wkt = bbox_to_wkt(bbox)
    if wkt:
        geom = ogr.CreateGeometryFromWkt(wkt)
        if geom:
            return geom.ExportToWkb(ogr.wkbNDR).hex().upper()
    return None


def bbox_to_geojson(bbox):
    """
    Convert bounding box coordinates to GeoJSON Polygon format

    Caller must ensure bbox is in [minlon, minlat, maxlon, maxlat] order
    so that GeoJSON coordinates follow RFC 7946 [longitude, latitude] convention.

    Args:
        bbox: List of 4 coordinates [minlon, minlat, maxlon, maxlat] (WGS84)

    Returns:
        Dict containing GeoJSON Polygon with [lon, lat] coordinates per RFC 7946
    """
    if not bbox or len(bbox) != 4:
        return None

    minx, miny, maxx, maxy = bbox

    # Create a polygon from the bounding box (GeoJSON format: [longitude, latitude])
    coordinates = [
        [[minx, miny], [maxx, miny], [maxx, maxy], [minx, maxy], [minx, miny]]
    ]

    return {"type": "Polygon", "coordinates": coordinates}


def geojson_to_bbox(geojson_geom):
    """
    Extract bounding box from GeoJSON geometry

    Args:
        geojson_geom: GeoJSON geometry object

    Returns:
        List of [minx, miny, maxx, maxy] or None
    """
    if not geojson_geom or "coordinates" not in geojson_geom:
        return None

    coords = geojson_geom["coordinates"]

    # Flatten all coordinates to find bounds
    all_coords = []

    def flatten_coords(coord_array):
        if isinstance(coord_array, list):
            if len(coord_array) == 2 and isinstance(coord_array[0], (int, float)):
                # This is a coordinate pair [x, y]
                all_coords.append(coord_array)
            else:
                # This is a nested array, recurse
                for item in coord_array:
                    flatten_coords(item)

    flatten_coords(coords)

    if not all_coords:
        return None

    # Extract x and y coordinates
    x_coords = [coord[0] for coord in all_coords]
    y_coords = [coord[1] for coord in all_coords]

    return [min(x_coords), min(y_coords), max(x_coords), max(y_coords)]


def create_spatial_extent(geometry, crs="4326", extent_type="bounding_box"):
    """
    Create a standardized spatial extent structure

    Args:
        geometry: GeoJSON geometry object
        crs: Coordinate reference system (default "4326")
        extent_type: Type of extent ("bounding_box" or "convex_hull")

    Returns:
        Standardized spatial extent dictionary
    """
    bbox = geojson_to_bbox(geometry)

    return {"geometry": geometry, "bbox": bbox, "crs": crs, "extent_type": extent_type}


def coords_to_geojson_polygon(coords):
    """
    Convert coordinate array to GeoJSON Polygon

    Args:
        coords: Array of [x, y] coordinate pairs

    Returns:
        GeoJSON Polygon geometry
    """
    if not coords or len(coords) < 3:
        return None

    # Ensure the polygon is closed
    if coords[0] != coords[-1]:
        coords = coords + [coords[0]]

    return {"type": "Polygon", "coordinates": [coords]}


def convex_hull_coords_to_wkt(coords):
    """
    Convert convex hull coordinates to WKT POLYGON format

    Args:
        coords: List of [x,y] coordinate pairs representing convex hull vertices

    Returns:
        String containing WKT polygon representation
    """
    if not coords or len(coords) < 3:
        return None

    # Ensure the polygon is closed (first and last points should be the same)
    if coords[0] != coords[-1]:
        coords = coords + [coords[0]]

    # Format coordinates as "x y" pairs
    coord_strs = [f"{x} {y}" for x, y in coords]
    wkt = f"POLYGON(({','.join(coord_strs)}))"
    return wkt


def convex_hull_coords_to_wkb(coords):
    """
    Convert convex hull coordinates to WKB (Well-Known Binary) format

    Coordinate order follows the axis order setting:
    - Default (native EPSG:4326): [lat, lon] pairs
    - Legacy mode: [lon, lat] pairs

    Args:
        coords: List of coordinate pairs representing convex hull vertices

    Returns:
        String containing hexadecimal WKB representation
    """
    if not coords or len(coords) < 3:
        return None

    try:
        # Create a geometry from the convex hull coordinates
        ring = ogr.Geometry(ogr.wkbLinearRing)

        # Ensure the polygon is closed
        if coords[0] != coords[-1]:
            coords = coords + [coords[0]]

        for x, y in coords:
            ring.AddPoint(x, y)

        # Create polygon
        polygon = ogr.Geometry(ogr.wkbPolygon)
        polygon.AddGeometry(ring)

        # Convert to WKB (little-endian) and then to hex string
        wkb_bytes = polygon.ExportToWkb(ogr.wkbNDR)
        return wkb_bytes.hex().upper()

    except Exception as e:
        logger.debug(f"Error converting convex hull coords to WKB: {e}")
        return None


def convex_hull_coords_to_geojson(coords):
    """
    Convert convex hull coordinates to GeoJSON Polygon format

    Args:
        coords: List of [x,y] coordinate pairs representing convex hull vertices

    Returns:
        Dict containing GeoJSON polygon representation
    """
    if not coords or len(coords) < 3:
        return None

    # Ensure the polygon is closed (first and last points should be the same)
    coordinates = coords[:]
    if coordinates[0] != coordinates[-1]:
        coordinates.append(coordinates[0])

    return {"type": "Polygon", "coordinates": [coordinates]}


def parse_download_size(size_string):
    """
    Parse a download size string using filesizelib

    Args:
        size_string: Size string like '100MB', '2GB', etc.

    Returns:
        int: Size in bytes, or None if parsing fails
    """
    if size_string is None:
        return None

    try:
        storage = filesizelib.Storage.parse(size_string)
        bytes_value = int(storage.convert_to_bytes())
        human_size = humanfriendly.format_size(bytes_value, binary=True)
        logger.debug(f"Successfully parsed '{size_string}' as {human_size}")
        return bytes_value
    except (ValueError, AttributeError) as e:
        logger.warning(
            f"Invalid size format '{size_string}': {e}. Expected format like '100MB', '2.5GB', etc."
        )
        return None
    except Exception as e:
        logger.warning(f"Unexpected error parsing download size '{size_string}': {e}")
        return None


def _group_shapefile_components(files_info):
    """
    Group shapefile components together so they stay together during selection.

    Args:
        files_info: List of file dicts with 'name' and 'size' keys

    Returns:
        tuple: (shapefile_groups, standalone_files)
            - shapefile_groups: List of lists, each inner list contains related shapefile components
            - standalone_files: List of individual files that are not part of shapefiles
    """
    import os

    # Common shapefile extensions
    shapefile_extensions = {
        ".shp",
        ".shx",
        ".dbf",
        ".prj",
        ".sbn",
        ".sbx",
        ".cpg",
        ".shp.xml",
    }

    # Group files by base name (without extension)
    groups = {}
    standalone_files = []

    for file_info in files_info:
        filename = file_info.get("name", "")

        # Handle .shp.xml extension specially
        if filename.endswith(".shp.xml"):
            base_name = filename[:-8]  # Remove .shp.xml
            extension = ".shp.xml"
        else:
            base_name, extension = os.path.splitext(filename)

        if extension.lower() in shapefile_extensions:
            # This is a shapefile component
            if base_name not in groups:
                groups[base_name] = []
            groups[base_name].append(file_info)
        else:
            # Standalone file
            standalone_files.append(file_info)

    # Convert groups to list of lists, only include groups with multiple components
    shapefile_groups = []
    for base_name, components in groups.items():
        if len(components) > 1:
            # Sort components by extension to have consistent ordering
            components.sort(key=lambda f: f.get("name", ""))
            shapefile_groups.append(components)
        else:
            # Single component, treat as standalone
            standalone_files.extend(components)

    return shapefile_groups, standalone_files


def filter_files_by_size(
    files_info: list,
    max_download_size: int,
    method: str = "ordered",
    seed: int = DEFAULT_DOWNLOAD_SAMPLE_SEED,
    provider_name: str = None,
):
    """
    Filter files based on cumulative download size limit and selection method.

    The max_download_size applies to the total of all files combined, not individual files.
    Files are selected until the cumulative total would exceed the limit.

    Args:
        files_info: List of dicts with 'name' and 'size' keys (size in bytes)
        max_download_size: Maximum cumulative download size in bytes for all files combined
        method: Selection method - 'ordered' (as returned by provider), 'random', 'smallest' (smallest files first), or 'largest' (largest files first)
        seed: Random seed for reproducible random selection
        provider_name: If set, raise DownloadSizeExceeded instead of silently
            truncating when files are skipped. When None (default), behavior is
            unchanged (silent truncation for backward compatibility).

    Returns:
        tuple: (selected_files, total_size, skipped_files)

    Raises:
        DownloadSizeExceeded: When provider_name is set and files would be skipped
    """
    if not files_info or max_download_size is None:
        return files_info, sum(f.get("size", 0) for f in files_info), []

    # Filter out files without size information
    files_with_size = [
        f for f in files_info if f.get("size") is not None and f.get("size") > 0
    ]
    files_without_size = [
        f for f in files_info if f.get("size") is None or f.get("size") <= 0
    ]

    # Group shapefile components together to ensure they stay together
    shapefile_groups, standalone_files = _group_shapefile_components(files_with_size)

    # Apply selection method to groups and standalone files
    all_items = shapefile_groups + standalone_files

    def get_item_size(item):
        """Get total size of an item (file or shapefile group)"""
        if isinstance(item, list):
            # Shapefile group - sum all components
            return sum(f.get("size", 0) for f in item)
        else:
            # Individual file
            return item.get("size", 0)

    if method == "random":
        # Set seed for reproducible results
        random.seed(seed)
        random.shuffle(all_items)
    elif method == "smallest":
        # Sort by size - smallest first
        all_items.sort(key=get_item_size)
    elif method == "largest":
        # Sort by size - largest first
        all_items.sort(key=get_item_size, reverse=True)
    # For "ordered" method, items are processed in original order (as returned by provider)

    selected_files = []
    total_size = 0
    skipped_items = []

    # Select items that fit within the cumulative size limit
    # Stop as soon as adding the next item would exceed the limit
    for item in all_items:
        if isinstance(item, list):
            # Shapefile group - all components stay together
            group_size = sum(f.get("size", 0) for f in item)
            if total_size + group_size <= max_download_size:
                selected_files.extend(item)
                total_size += group_size
                group_names = [f.get("name", "unknown") for f in item]
                logger.debug(
                    f"Selected shapefile group ({', '.join(group_names)}): {group_size:,} bytes"
                )
            else:
                # This group would exceed the cumulative limit, skip it and all remaining items
                skipped_items.extend(item)
                for remaining_item in all_items[all_items.index(item) + 1 :]:
                    if isinstance(remaining_item, list):
                        skipped_items.extend(remaining_item)
                    else:
                        skipped_items.append(remaining_item)
                logger.debug(
                    f"Cumulative limit reached. Skipping shapefile group and remaining files."
                )
                break
        else:
            # Individual file
            file_size = item.get("size", 0)
            if total_size + file_size <= max_download_size:
                selected_files.append(item)
                total_size += file_size
                logger.debug(
                    f"Selected file {item.get('name', 'unknown')}: {file_size:,} bytes"
                )
            else:
                # This file would exceed the cumulative limit, skip it and all remaining items
                skipped_items.append(item)
                for remaining_item in all_items[all_items.index(item) + 1 :]:
                    if isinstance(remaining_item, list):
                        skipped_items.extend(remaining_item)
                    else:
                        skipped_items.append(remaining_item)
                logger.debug(
                    f"Cumulative limit reached. Skipping file and remaining files."
                )
                break

    # Add files without size info (these will be handled by individual providers)
    # Note: These are added to selected files but not counted toward the size limit
    selected_files.extend(files_without_size)

    if skipped_items:
        logger.info(
            f"Cumulative download size limit reached ({humanfriendly.format_size(max_download_size, binary=True)})."
        )
        logger.info(
            f"Selected {len(selected_files)} files totaling {humanfriendly.format_size(total_size, binary=True)}"
        )
        logger.info(f"Skipped {len(skipped_items)} files due to cumulative size limit.")

        if provider_name is not None:
            from .exceptions import DownloadSizeExceeded

            total_available = sum(f.get("size", 0) for f in files_info)
            raise DownloadSizeExceeded(
                total_available, max_download_size, provider_name
            )

    return selected_files, total_size, skipped_items


class GeojsonioUrlError(Exception):
    """Raised by :func:`generate_geojsonio_url` when URL generation fails
    *and* the caller asked to surface the underlying reason via
    ``raise_on_error=True``. The default mode keeps the legacy return-None
    behaviour so existing internal callers don't need to change."""


# Threshold above which the ``geojsonio`` library switches from URL-fragment
# encoding to anonymous-gist upload. Mirrors ``geojsonio.MAX_URL_LEN`` (150e3
# bytes of GeoJSON content). geojson.io itself doesn't publish a maximum
# payload size — this is purely the wrapper library's choice. Read from the
# library at import time so the threshold stays in sync if it's ever bumped.
try:
    from geojsonio.geojsonio import MAX_URL_LEN as _GEOJSONIO_URL_FRAGMENT_LIMIT

    _GEOJSONIO_URL_FRAGMENT_LIMIT = int(_GEOJSONIO_URL_FRAGMENT_LIMIT)
except Exception:  # pragma: no cover - library API hasn't changed in years
    _GEOJSONIO_URL_FRAGMENT_LIMIT = 150_000


def generate_geojsonio_url(
    extent_output, native_order=False, inputs=None, raise_on_error=False
):
    """
    Generate a geojson.io URL for the spatial extent
    Always uses GeoJSON format with [lon, lat] coordinates per RFC 7946

    Args:
        extent_output: Dict containing the geoextent output with bbox data
        native_order: If True, input is in EPSG:4326 native [lat, lon] order
        inputs: Optional list of original input identifiers (files, URLs, DOIs)
        raise_on_error: If True, raise :class:`GeojsonioUrlError` when the
            ``geojsonio.make_url`` call fails (e.g. GitHub Gist API rejecting
            anonymous gist creation for large payloads). The "no bbox" case
            still returns ``None`` — only network/service errors raise.

    Returns:
        String containing the geojson.io URL, or None if no spatial extent
        available (or if the URL service call failed and
        ``raise_on_error=False``).
    """

    if not extent_output or not extent_output.get("bbox"):
        return None

    # Force conversion to GeoJSON format for geojsonio URL generation
    # This ensures that regardless of the requested output format (WKT, WKB, etc.),
    # the geojsonio URL will always display proper GeoJSON geometry
    geojson_output = format_extent_output(
        extent_output, "geojson", native_order=native_order
    )

    # The format_extent_output function will return a FeatureCollection for GeoJSON format
    if geojson_output and geojson_output.get("type") == "FeatureCollection":
        payload_size = 0
        try:
            # Inject original input identifiers into Feature properties
            if inputs and geojson_output.get("features"):
                feature = geojson_output["features"][0]
                feature["properties"]["inputs"] = inputs

            # Generate URL using geojsonio. The library encodes payloads
            # below ~150 KB into the URL fragment (geojsonio's
            # ``MAX_URL_LEN = 150e3``); larger payloads are routed to an
            # anonymous GitHub Gist upload, which now returns 401 because
            # anonymous gist creation requires auth — the exception below
            # surfaces that to the caller. geojson.io itself does not
            # document a maximum payload size in its API docs
            # (https://github.com/mapbox/geojson.io/blob/main/API.md);
            # 150 KB is purely the library's choice.
            geojson_string = json.dumps(geojson_output)
            payload_size = len(geojson_string)
            url = geojsonio.make_url(geojson_string)
            return url
        except Exception as e:
            logger = logging.getLogger("geoextent")
            too_big = payload_size > _GEOJSONIO_URL_FRAGMENT_LIMIT
            endpoint = (
                "geojsonio.make_url → GitHub Gist API "
                "(anonymous gist fallback for GeoJSON > ~150 KB)"
                if too_big
                else "geojsonio.make_url"
            )
            hint = (
                " — try --convex-hull to reduce geometry complexity, or "
                "drop optional fields that bloat properties"
                if too_big
                else ""
            )
            logger.warning(
                "Error from %s: %s (payload size %d bytes)%s",
                endpoint,
                e,
                payload_size,
                hint,
            )
            if raise_on_error:
                raise GeojsonioUrlError(
                    f"{endpoint}: {e} (payload size {payload_size} bytes){hint}"
                ) from e
            return None

    # Fallback to original logic for cases where format_extent_output doesn't return FeatureCollection
    bbox = extent_output.get("bbox")
    is_convex_hull = extent_output.get("convex_hull", False)

    # Swap back to [lon, lat] for GeoJSON if input is in native [lat, lon] order
    if native_order:
        bbox = _swap_to_geojson_order(bbox)

    # Convert bbox to GeoJSON format
    if (
        is_convex_hull
        and isinstance(bbox, list)
        and len(bbox) > 0
        and isinstance(bbox[0], list)
    ):
        # Handle convex hull coordinates
        geojson_geom = convex_hull_coords_to_geojson(bbox)
    elif isinstance(bbox, list) and len(bbox) == 4:
        # Handle regular bounding box
        geojson_geom = bbox_to_geojson(bbox)
    else:
        return None

    if not geojson_geom:
        return None

    payload_size = 0
    try:
        # Create a feature with the geometry
        properties = {
            "name": "Geoextent Spatial Extent",
            "description": f"{'Convex Hull' if is_convex_hull else 'Bounding Box'} extracted by geoextent",
        }
        if inputs:
            properties["inputs"] = inputs

        feature = {
            "type": "Feature",
            "geometry": geojson_geom,
            "properties": properties,
        }

        # Create a feature collection
        feature_collection = {"type": "FeatureCollection", "features": [feature]}

        # Generate URL using geojsonio (see note in main branch above re:
        # gist fallback for large payloads).
        geojson_string = json.dumps(feature_collection)
        payload_size = len(geojson_string)
        url = geojsonio.make_url(geojson_string)

        return url
    except Exception as e:
        logger = logging.getLogger("geoextent")
        endpoint = (
            "geojsonio.make_url → GitHub Gist API "
            "(anonymous gist fallback for GeoJSON > ~27 KB)"
            if payload_size > 27000
            else "geojsonio.make_url"
        )
        logger.warning(
            "Error from %s: %s (payload size %d bytes)",
            endpoint,
            e,
            payload_size,
        )
        if raise_on_error:
            raise GeojsonioUrlError(
                f"{endpoint}: {e} (payload size {payload_size} bytes)"
            ) from e
        return None

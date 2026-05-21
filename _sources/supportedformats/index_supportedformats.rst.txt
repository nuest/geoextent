======================
Supported file formats
======================

The library supports the following file formats.
Please see the `project issues <https://github.com/o2r-project/geoextent/issues>`_ for upcoming formats and feature requests.

.. jupyter-execute::
   :hide-code:

   import geoextent.__main__ as geoextent
   geoextent.print_supported_formats()

.. jupyter-execute::
   :hide-code:

   import logging
   logging.getLogger("geoextent").setLevel(logging.ERROR)

   def get_showcase_file(folder_name, url, unzip_file = None):
      import subprocess

      # Download showcase file and extract geoextent data
      subprocess.run('mkdir -p showcase_folder', shell=True)
      subprocess.run('wget -q -P showcase_folder '+ url, shell=True)

      if unzip_file:
         subprocess.run('cd showcase_folder; unzip '+ unzip_file, shell=True)

------

Examples
--------

GeoJSON
^^^^^^^

The file used in the example can be in the code repository: `muenster_ring_zeit.geojson <https://raw.githubusercontent.com/nuest/geoextent/maintests/testdata/geojson/muenster_ring_zeit.geojson>`_.

::

   geoextent -b -t muenster_ring_zeit.geojson

.. jupyter-execute::
   :hide-code:

   import geoextent.lib.extent as geoextent

   dir_name = 'showcase_geojson'
   file_url = 'https://raw.githubusercontent.com/nuest/geoextent/maintests/testdata/geojson/muenster_ring_zeit.geojson'
   get_showcase_file(dir_name, file_url)

   geoextent.from_file('showcase_folder/muenster_ring_zeit.geojson', True, True, show_progress=False)

CSV
^^^

Different CSV delimiters (``;``, ``,``) are automatically detected.

**GDAL-based column detection** (preferred): geoextent first tries to open CSV files using the `GDAL CSV driver <https://gdal.org/drivers/vector/csv.html>`_ with open options for automatic coordinate column detection. The following column names are recognised:

- Longitude/X: ``Longitude``, ``Long``, ``Lon``, ``Lng``, ``X``, ``Easting``, ``CoordX``
- Latitude/Y: ``Latitude``, ``Lat``, ``Y``, ``Northing``, ``CoordY``
- Geometry (WKT/WKB): ``geometry``, ``geom``, ``the_geom``, ``wkt``, ``WKT``, ``wkb``, ``WKB``, ``coordinates``, ``coords``

**CSVT sidecar files**: If a ``.csvt`` file is present alongside the CSV, GDAL uses it to determine column types. Supported geometric type declarations include ``CoordX``, ``CoordY``, ``Point(X)``, ``Point(Y)``, and ``WKT``. See the `GDAL CSV driver documentation <https://gdal.org/drivers/vector/csv.html>`_ for details.

**PRJ sidecar files**: A ``.prj`` file alongside the CSV provides CRS information in OGC WKT format. When absent, WGS84 (EPSG:4326) is assumed.

**GeoCSV support**: geoextent recognises two GeoCSV dialects:

- `giswiki.ch/OST GeoCSV <https://www.giswiki.ch/GeoCSV>`_: Semicolon-delimited CSV with ``CoordX``/``CoordY`` coordinate columns, optional ``.csvt`` and ``.prj`` sidecar files.
- `EarthScope GeoCSV <https://github.com/EarthScope/GeoCSV>`_: Uses ``#``-prefixed metadata header lines (e.g. ``# dataset: GeoCSV 2.0``, ``# delimiter: ,``). These comment lines are automatically stripped before parsing.

**WKT geometry columns**: CSV files with a column containing Well-Known Text geometry strings (e.g. ``POINT``, ``POLYGON``, ``MULTIPOLYGON``) are supported via both GDAL auto-detection and manual WKT parsing.

**Regex fallback**: If GDAL cannot detect coordinate columns, geoextent falls back to `Regular expressions <https://docs.python.org/3/library/re.html>`_-based column name matching:

- Latitude
  - ``(.)*latitude(.)*``
  - ``^lat``
  - ``lat$``
  - ``^y``
  - ``y$``

- Longitude
  - ``(.)*longitude"``
  - ``(.)*long(.)``
  - ``^lon``
  - ``lon$``
  - ``(.)*lng(.)*``
  - ``^x``
  - ``x$``
- Time
  - ``(.)*timestamp(.)*``
  - ``(.)*datetime(.)*``
  - ``(.)*time(.)*``
  - ``^date``
  - ``date$``


The file used in the example can be obtained from `Zenodo Sandbox record 256820 <https://sandbox.zenodo.org/record/256820#.XeGcJJko85k>`_.

::

   geoextent -b -t cities_NL.csv

.. jupyter-execute::
   :hide-code:

   import geoextent.lib.extent as geoextent

   dir_name = 'showcase_csv'
   file_url = 'https://sandbox.zenodo.org/record/256820/files/cities_NL.csv'
   get_showcase_file(dir_name, file_url)

   geoextent.from_file('showcase_folder/cities_NL.csv', True, True, show_progress=False)

GeoTIFF
^^^^^^^

The file used in the example is available online: `wf_100m_klas.tif <https://github.com/nuest/geoextent/blob/main/tests/testdata/tif/wf_100m_klas.tif>`_.

::

   geoextent -b wf_100m_klas.tif

.. jupyter-execute::
   :hide-code:

   import geoextent.lib.extent as geoextent

   dir_name = 'showcase_geotiff'
   file_url = 'https://github.com/nuest/geoextent/raw/main/tests/testdata/tif/wf_100m_klas.tif'
   get_showcase_file(dir_name, file_url)

   geoextent.from_file('showcase_folder/wf_100m_klas.tif', True, False, show_progress=False)

World Files
^^^^^^^^^^^

World files provide geospatial transformation information for raster images that don't have embedded georeferencing.
GDAL automatically detects and uses world files when they are present alongside the image file with the appropriate naming convention.

**Supported world file extensions:**

- ``.wld`` - Generic world file
- ``.jgw`` - JPEG world file
- ``.pgw`` - PNG world file
- ``.pngw`` - PNG world file (alternative)
- ``.tfw`` - TIFF world file
- ``.tifw`` - TIFF world file (alternative)
- ``.bpw`` - BMP world file
- ``.gfw`` - GIF world file

**Important notes:**

- World files contain only geospatial transformation parameters (position, scale, rotation), not coordinate system information
- When a world file is present but no CRS is specified, geoextent assumes WGS84 (EPSG:4326)
- For proper CRS support, use a ``.prj`` file alongside the world file

**Example:** PNG image with world file

Test data from: `Zenodo record 820562 <https://zenodo.org/record/820562>`_

::

   geoextent -b image_with_worldfile.png

The world file (``image_with_worldfile.pngw`` or ``image_with_worldfile.pgw``) must be in the same directory as the image.

**References:**

- `Wikipedia: World file <https://en.wikipedia.org/wiki/World_file>`_
- `GDAL World File documentation <https://gdal.org/en/stable/drivers/raster/wld.html>`_

Esri File Geodatabase
^^^^^^^^^^^^^^^^^^^^^

Esri File Geodatabases (``.gdb``) are directory-based containers that can hold multiple feature classes, tables, and raster datasets.
geoextent supports reading File Geodatabases via GDAL's `OpenFileGDB driver <https://gdal.org/en/stable/drivers/vector/openfilegdb.html>`_.

**Important notes:**

- A ``.gdb`` is a directory, not a single file, but geoextent treats it as a single dataset
- All layers in the geodatabase are processed and their extents merged
- Only the OpenFileGDB driver (read-only, included with GDAL) is needed; the proprietary FileGDB SDK is not required

::

   geoextent -b my_data.gdb

Shapefile
^^^^^^^^^

The file used in the example can be found at Geofabrik: `shapefiles_toulouse.zip <https://www.geofabrik.de/data/shapefiles_toulouse.zip>`_.

::

   geoextent -b gis_osm_buildings_a_07_1.shp

.. jupyter-execute::
   :hide-code:

   import geoextent.lib.extent as geoextent

   dir_name = 'showcase_shp'
   file_url = 'https://www.geofabrik.de/data/shapefiles_toulouse.zip'
   get_showcase_file(dir_name, file_url, 'shapefiles_toulouse.zip')

   geoextent.from_file('showcase_folder/gis_osm_buildings_a_07_1.shp', True, False, show_progress=False)

GeoPackage
^^^^^^^^^^

The file used in the example is available online: `sample1_2.gpkg <http://www.geopackage.org/guide/implementation_guide.html#_level_1_4>`_.

::

   geoextent -b sample1_2.gpkg

.. jupyter-execute::
   :hide-code:

   import geoextent.lib.extent as geoextent

   dir_name = 'showcase_geopackage'
   file_url = 'http://www.geopackage.org/data/sample1_2.gpkg'
   get_showcase_file(dir_name, file_url)
   geoextent.from_file('showcase_folder/sample1_2.gpkg', True, False, show_progress=False)

GPS Exchange Format
^^^^^^^^^^^^^^^^^^^

The file used in the example is available online: `run.gpx <https://docs.mapbox.com/help/data/run.gpx>`_.

::

   geoextent -b run.gpx

.. jupyter-execute::
   :hide-code:

   import geoextent.lib.extent as geoextent

   dir_name = 'showcase_gpx'
   file_url = 'https://docs.mapbox.com/help/data/run.gpx'
   get_showcase_file(dir_name, file_url)
   geoextent.from_file('showcase_folder/run.gpx', True, False, show_progress=False)

Geography Markup Language
^^^^^^^^^^^^^^^^^^^^^^^^^

The file used in the example is available online: `clc_1000_PT.gml <https://github.com/nuest/geoextent/blob/main/tests/testdata/gml/clc_1000_PT.gml>`_.

::

   geoextent -b clc_1000_PT.gml

.. jupyter-execute::
   :hide-code:

   import geoextent.lib.extent as geoextent

   dir_name = 'showcase_gml'
   file_url = 'https://raw.githubusercontent.com/nuest/geoextent/maintests/testdata/gml/clc_1000_PT.gml'
   get_showcase_file(dir_name, file_url)
   geoextent.from_file('showcase_folder/clc_1000_PT.gml', True, False, show_progress=False)

Keyhole Markup Language
^^^^^^^^^^^^^^^^^^^^^^^

The file used in the example is available online: `KML_Samples.kml <https://developers.google.com/kml/documentation/KML_Samples.kml>`_.

::

   geoextent -b KML_Samples.kml

.. jupyter-execute::
   :hide-code:

   import geoextent.lib.extent as geoextent

   dir_name = 'showcase_kml'
   file_url = 'https://developers.google.com/kml/documentation/KML_Samples.kml'
   get_showcase_file(dir_name, file_url)
   geoextent.from_file('showcase_folder/KML_Samples.kml', True, False, show_progress=False)


.. jupyter-execute::
   :hide-code:
   :hide-output:

   import subprocess
   # (2) Remove downloaded showcase files
   subprocess.run(["rm", "-rf", "showcase_folder"])

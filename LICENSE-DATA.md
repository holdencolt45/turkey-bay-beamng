# Data license

Code in this repository is under the MIT license in [LICENSE](LICENSE). The data files below are not covered by that MIT license. Details and download URLs are in [SOURCES.md](SOURCES.md).

## OpenStreetMap

OpenStreetMap-derived files are licensed under the Open Database License (ODbL) 1.0:

https://opendatacommons.org/licenses/odbl/1-0/

Attribution: (c) OpenStreetMap contributors

ODbL files:

- `data/processed/trails_osm.geojson` — OSM highways in the terrain square.
- `viewer/assets/paved.json` — paved roads taken from those OSM ways.

Mixed files. Each feature has a `source` field. OSM features are ODbL. Forest Service features are public domain, as below.

- `data/processed/trails_and_roads.geojson`
- `data/processed/trails_local.json`
- `data/processed/trails_local.csv`
- `data/processed/trails_local_v2.json`

`data/processed/trail_stats.json` is a summary of that mixed database.

Share-alike applies to a public database derived from OSM ways.

## Public domain

- **Kentucky Division of Geographic Information (KyFromAbove).** Phase 2 lidar, the bare-earth DEM, and products derived from them (heightmap, canopy, tree list). The program states this basemap data is in the public domain. Please attribute Kentucky DGI / KyFromAbove. Some catalog records also list CC-BY-4.0 or CC0; see [SOURCES.md](SOURCES.md).
- **USDA Farm Service Agency (NAIP).** 2022 National Agriculture Imagery Program aerial photo, and the land-cover mask made from it. U.S. government work, public domain.
- **U.S. Forest Service, Land Between The Lakes National Recreation Area.** OHV boundary, OHV trails, and Motor Vehicle Use Map roads. U.S. government work, public domain. Acknowledgement of the Forest Service is requested.
- **U.S. Army Corps of Engineers, Nashville District.** Kentucky Lake navigation chart 7, used in pass 4 for the lake-bed shape. U.S. government work, public domain.

BeamNG stock meshes, textures, and materials are referenced by path and are not included in this repository.

# Turkey Bay OHV, pass 1

The whole Turkey Bay OHV Area is in one 4096 m square at 1 m per pixel, NAD83 / UTM zone 16N. The official site is 3.55 km by 3.70 km (2,176 acres). A 2048 m square would have cut it in half. The 4096 m square leaves about 200 m past the north and south edges of the site and 273 m past the east and west edges, so Kentucky Lake, US 68 / KY 80, and Turkey Creek Road are inside the map. Southwest corner of the terrain is 400793 E, 4066575 N. Elevation runs from 107.7 m to 196.3 m. BeamNG import is meters-per-pixel 1 and max height 91. Details and the height formula are in TERRAIN.md. Licenses and URLs are in SOURCES.md.

## Files

- `data/processed/turkey_bay_ohv_boundary.geojson` — Forest Service OHV polygon and the campground.
- `data/processed/extent_square.geojson` — the 4096 m terrain square.
- `data/processed/trails_usfs_ohv.geojson` — 335 official OHV segments with trail number, name, surface, and class.
- `data/processed/trails_osm.geojson` — OpenStreetMap highways inside the square, with name, ref, and surface where OSM has them.
- `data/processed/trails_and_roads.geojson` — both of those, plus 6.9 km of Forest Service MVUM roads, in one file. `source` and `kind` separate them.
- `data/processed/dem_1m_utm16n.tif` — bare-earth elevation in meters on the terrain grid.
- `terrain/heightmap_u16.png` — 16-bit heightmap for the BeamNG import. `heightmap_u16.pgw` and `terrain/grid.json` georeference it.
- `terrain/hillshade_trails.png` — hillshade with official trails in orange, MVUM roads in yellow, OSM in blue, and the OHV boundary in white. North is up.
- `data/processed/naip_1m.tif` — June 2022 NAIP, four bands, resampled to the same 1 m grid. `terrain/naip_preview.jpg` is a smaller RGB look.
- `data/processed/landcover.tif` and `terrain/landcover.png` — mask for later texture painting. Class 1 forest, 2 open/grass, 3 bare dirt/gravel, 4 water.
- `data/processed/trails_local.json` and `trails_local.csv` — 1,822 line parts and 71,757 nodes in local meters (x east, y north, z up from terrain zero), plus NAVD88 height. Original corners are kept, and extra points are filled so the gap is at most 5 m. z is sampled from the 16-bit heightmap, so a DecalRoad built from these nodes sits on the imported mesh. No BeamNG level file was written.

Raw downloads are under `data/raw/`. Rebuild scripts are in `src/`. The Python environment is `.venv` (see `requirements.txt`). No system packages and no sudo were required.

## How the land-cover mask was made

NAIP red, green, blue, and near-infrared were resampled with bilinear interpolation onto the heightmap grid. NDVI separates vegetation from soil. Inside the vegetation, darker pixels are called forest and brighter pixels are called open or grass. The rest is bare dirt or gravel, which picks up the OHV trails, the beaches, and the paved roads. Kentucky Lake is forced to water where the lidar is flat at or below 108.6 m, because sun glint on the west side of the lake is too bright for a near-infrared test. Any other water has to be dark, blue, and high on the green/near-infrared index, so asphalt is not painted as a lake. The result is about 57% forest, 22% open/grass, 3% bare, and 19% water.

## Trails compared with the official map

The trail lines are the Forest Service OHV shapefile from the LBL maps page, which is the GIS behind the official Turkey Bay map. That map is the free USFS Avenza sheet linked from https://www.landbetweenthelakes.us/help-center/lbl-maps/ and the 2026 Motor Vehicle Use Map (Turkey Bay is the Map 5 insets). The shapefile holds 122 km of centerline, about 76 miles, in 333 trail numbers. Surface is native material on every segment, and the designed use is ATV. Named lines in the same file include Turkey Trot and several "main trail" segments. About 119 km lie inside the OHV polygon. The visitor writeups say about 100 miles. This file's centerline is shorter than that slogan. The shapefile dates inside the 2025 zip are 23 April 2019, so a reroute after that may be missing. Legal open or closed status is the MVUM, not this centerline.

OpenStreetMap, as of 1 June 2026, has the same network. OSM `highway=track` inside the square is 123 km. 323 of the 333 Forest Service trail numbers appear as OSM refs. Sampled every 50 m, the official lines sit on the OSM tracks (median distance 0 m, all of them within 6 m). About 99% of the OSM track samples sit within 5 m of an official trail. OSM does not reveal a second, hidden trail system. It adds the public roads: US 68 / KY 80, the Woodlands Trace, and Turkey Creek Road. Most OSM trail surfaces are `ground`.

## Disk

About 2.4 GB in this folder, including a 0.6 GB Python virtualenv. The data without the virtualenv is 1.9 GB. The three NAIP quarter-quads are 1.3 GB of that. Free space on the drive after the work was about 205 GB. The 30 GB cap was not close.

## Problems

The KyFromAbove license text is not consistent: the program page says public domain, the STAC records say CC-BY-4.0, and the ArcGIS DEM item says CC0. The elevation is attributed to Kentucky Division of Geographic Information, KyFromAbove, in SOURCES.md. The GeoTIFFs have no vertical CRS tag; meters are US survey feet converted, and the lake surface matches winter pool for the 2019–2020 flight. The west side of the NAIP photo has a hard brightness seam on the lake. The mask treats that flat water as water anyway. The forest/grass split is a brightness rule on summer imagery, so shaded grass can read as forest and a bright treetop as open. Small inland ponds are labeled water only when they are clearly dark and blue. The 4 m DecalRoad width stored in the trail JSON is a starting guess, not a measurement. BeamNG was not opened, so the north-up PNG convention is documented and still needs one in-game check.

## Pass 2, on the GPU

Import `terrain/heightmap_u16.png` into a new level with meters per pixel 1 and max height 91. Put the TerrainBlock at (0, 0, 0) so `trails_local.json` coordinates drop in directly. Confirm the north edge is the highway and the west edge is the lake before building anything else. Add a water surface near z = 0.75 m. Paint the terrain from `landcover.tif`, using `naip_1m.tif` as the color reference: forest floor, grass, dirt/gravel, and the lake. Build OHV DecalRoads or MeshRoads from the nodes whose `kind` is `ohv_trail`, on a dirt ground model, starting around 4 m wide. Build the highway, the Trace, and Turkey Creek Road from the `mvum_road` and OSM road nodes as asphalt, wider than the trails. The campground is the cleared cove on the south side of the boundary file. Then drive the main loops and check that the tires meet the decals and that the 4.1 km square feels the right size against a vehicle. This pass did not write a level, a `.ter`, or any BeamNG file.

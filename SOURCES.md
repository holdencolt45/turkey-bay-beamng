# Sources

Every dataset used for the Turkey Bay terrain prep. Dates below are the dates on the files or in the service metadata, checked on 21 November 2026.

## Turkey Bay OHV boundary and campground

- Source: USDA Forest Service, Land Between the Lakes National Recreation Area, recreation-sites shapefile in the 2025 LBL map package.
- URL: https://www.landbetweenthelakes.us/wp-content/uploads/2025/07/RecreationSites2025LandBetweenTheLakes.zip
- Map index: https://www.landbetweenthelakes.us/help-center/lbl-maps/
- License: US government work. The shapefile metadata says there are no restrictions on access. Acknowledgement of the Forest Service is requested. The feature used is `TURKEY BAY OFF HIGHWAY VEHICLE AREA` (label `Turkey Bay OHV Area`, 2,176.11 acres, revised 21 November 2011) and `OHV Camping` (17.92 acres).
- CRS of the shapefile: EPSG:26916, NAD83 / UTM zone 16N.

OpenStreetMap also has a polygon, relation 11896156, named "Turkey Bay Off Highway Vehicle Recreation Area" (`landuse=recreation_ground`). Its bounding box matches the Forest Service polygon. The Forest Service polygon is the one saved as the boundary.

## OHV trails

- Source: USDA Forest Service, Land Between the Lakes, OHV trails shapefile in the same 2025 map package.
- URL: https://www.landbetweenthelakes.us/wp-content/uploads/2025/07/OhvTrails2025LandBetweenTheLakes.zip
- License: US government work, same terms as the recreation-sites file. The included GIS note says legal open/closed status comes from the current Motor Vehicle Use Map, and that the Forest Service may correct the GIS without notice.
- File dates inside the zip: 23 April 2019 for the shapefile, 19 May 2025 for the GIS note. The zip is the copy published on the LBL site in 2025.
- Official maps this was compared with:
  - Turkey Bay OHV Trails, US Forest Service R8, georeferenced Avenza map linked from the LBL maps page: https://store.avenza.com/products/turkey-bay-land-between-the-lakes-us-forest-service-r8-map
  - 2026 Motor Vehicle Use Map (the legal road and trail status map; Turkey Bay is the Map 5 insets): https://www.landbetweenthelakes.us/wp-content/uploads/2026/03/LBL-MVUM-2026.pdf

## Forest Service roads inside the square

- Year-long roads: https://www.landbetweenthelakes.us/wp-content/uploads/2025/07/MvumYearlongRoads2025LandBetweenTheLakes.zip
- Year-long special-designation roads: https://www.landbetweenthelakes.us/wp-content/uploads/2025/07/MvumYearlongSpecialDesignationRoads2025LandBetweenTheLakes.zip
- Seasonal roads: https://www.landbetweenthelakes.us/wp-content/uploads/2025/07/MvumSeasonalRoads2025LandBetweenTheLakes.zip
- License: US government work, same LBL map package.

## OpenStreetMap roads and trails

- Source: OpenStreetMap, retrieved 21 November 2026.
- Overpass query for `highway` ways in the terrain square, via https://overpass.openstreetmap.fr/api/interpreter. The response timestamp is 1 June 2026. A second query recorded the Turkey Bay name features.
- Also saved: the OSM map API extract for the same box, https://api.openstreetmap.org/api/0.6/map?bbox=-88.1125,36.7390,-88.0645,36.7780
- License: Open Database License 1.0. https://www.openstreetmap.org/copyright
- OSM must be credited. Share-alike applies to a public database derived from these ways. The GeoJSON in this folder mixes OSM with Forest Service lines; the `source` field on each feature says which is which.

## Elevation

- Source: KyFromAbove Phase 2 bare-earth DEM, USGS Quality Level 2 lidar, 2-foot grid, Kentucky Single Zone (EPSG:3089, US survey feet). Flight window on the tiles is 5 December 2019 through 6 March 2020.
- Catalog: https://kyfromabove.ky.gov/
- STAC API: https://spved5ihrl.execute-api.us-west-2.amazonaws.com/
- Collection: `dem-phase2`
- Tiles (public S3, 16 files that meet the square): `s3://kyfromabove/elevation/DEM/Phase2/N182E090` through `N185E093`, year 2020, names like `N184E091_2020_DEM_Phase2_cog.tif`. HTTPS form: `https://kyfromabove.s3.us-west-2.amazonaws.com/elevation/DEM/Phase2/`
- AWS registry: https://registry.opendata.aws/kyfromabove/
- License statements disagree, so this project attributes the Commonwealth either way:
  - Program page: "All basemap data acquired through this effort is freely distributed in the public domain." https://kyfromabove.ky.gov/
  - Each STAC item's `license` field: CC-BY-4.0.
  - The Kentucky DEM download item on ArcGIS lists CC0: https://creativecommons.org/publicdomain/zero/1.0/
- Attribute: Kentucky Division of Geographic Information, KyFromAbove.
- The GeoTIFFs do not carry a vertical CRS tag. Values are US survey feet of orthometric height. Phase 2 is published as USGS QL2 lidar, which is NAVD88. After conversion to meters the flat water on the west side sits at 107.75 m (353.5 ft), in line with Kentucky Lake winter pool during that winter flight. Horizontal and vertical feet were converted with the US survey foot, 0.304800609601219 m.

USGS 3DEP 1 m was not downloaded. The Kentucky 2-foot lidar DEM already covers the whole square at a finer spacing.

## Canopy (Phase 2 lidar point cloud)

- Source: KyFromAbove Phase 2 lidar, USGS Quality Level 2, cloud-optimized point cloud (COPC / LAZ). The same 5,000 ft Kentucky Single Zone tiles as the bare-earth DEM.
- STAC collection: `laz-phase2` at https://spved5ihrl.execute-api.us-west-2.amazonaws.com/
- Tiles: `s3://kyfromabove/elevation/PointCloud/Phase2/N182E090_LAS_Phase2.copc.laz` through `N185E093` (the 16 tiles that meet the terrain square). HTTPS form: `https://kyfromabove.s3.us-west-2.amazonaws.com/elevation/PointCloud/Phase2/`
- AWS registry: https://registry.opendata.aws/kyfromabove/
- License: same disagreement as the DEM. The program page says public domain, the STAC license field on sibling elevation items is CC-BY-4.0, and the Kentucky elevation download item lists CC0. Attribute: Kentucky Division of Geographic Information, KyFromAbove.
- Horizontal CRS in the file: NAD83 / Kentucky Single Zone (ftUS), EPSG:3089. Vertical: NAVD88 height (ftUS), Geoid12B, EPSG:6360. Both axes were converted with the US survey foot, 0.304800609601219 m, and the horizontal coordinates were reprojected to EPSG:26916.
- The COPC header was written by PDAL 2.5.2 with file creation day 59 of 2024. That is the packaging date. The Phase 2 DEM tiles for this square were flown 5 December 2019 through 6 March 2020, and ground-class points in these clouds sit on that DEM (median difference about 1 mm), so the clouds are that leaf-off flight.
- Classes present here are unclassified (1), ground (2), noise (7 and 18), water (9) on the lake, bridge deck (17, about 4,000 points), and class 20 (about 44,000 points). Vegetation was not broken out into classes 3–5. The canopy grid uses first returns of classes 1 and 2 only.
- The statewide first-return DSM service was not used. Kentucky's own notes say that product has artifacts on the large lakes at Land Between the Lakes, which is this site. The point cloud is about 1.3 GB for these 16 tiles, small enough to stream one tile at a time.

## Aerial imagery

- Source: USDA National Agriculture Imagery Program (NAIP), 2022, 60 cm, 4-band (red, green, blue, near-infrared).
- Quarter quads, all flown 14 June 2022, already in EPSG:26916:
  - `m_3608824_nw_16_060_20220614.tif`
  - `m_3608824_ne_16_060_20220614.tif`
  - `m_3608816_sw_16_060_20220614.tif`
- Found through the Planetary Computer STAC collection `naip`: https://planetarycomputer.microsoft.com/dataset/naip
- Files downloaded from the public Azure mirror `https://naipeuwest.blob.core.windows.net/naip/v002/ky/2022/ky_060cm_2022/36088/`
- License: US government work, public domain. USDA Farm Service Agency / Farm Production and Conservation.

## What was not used

BeamNG, Steam, and Proton were not opened. No paid trail pack was purchased. The Avenza map was used as the official map link, not as a traced image.

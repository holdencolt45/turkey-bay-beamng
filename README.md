# Turkey Bay OHV for BeamNG.drive

A real-world map of the **Turkey Bay Off-Highway Vehicle Area** at Land Between the Lakes, Kentucky, built for [BeamNG.drive](https://www.beamng.com/). The ground comes from public lidar, the trail lines from official Forest Service and OpenStreetMap data, and the trail widths from lidar plus GPS from rides at the real park.

This repository holds the build scripts, processed data, and a 3D preview viewer. The playable BeamNG level is not stored here. A ready-to-play mod zip will be attached as a [GitHub Release](https://github.com/holdencolt45/turkey-bay-beamng/releases) when it is ready. Friends can download that zip and drop it into their BeamNG mods folder.

## Current state

The map is already drivable in BeamNG:

- Lidar terrain of the whole Turkey Bay area
- 339 official OHV trails
- About 70,000 trees
- Kentucky Lake along the west side

A follow-up update (in progress) adds land-cover ground colors, real gravel on the forest roads, and a dirt berm with an invisible wall at the map edge.

## Review spots

On this machine, `tb-review` starts BeamNG in Turkey Bay on a list of spots. Ctrl+Right moves to the next spot. Ctrl+Left moves to the previous one. The spot name shows on screen.

```bash
tb-review fords
tb-review ponds
tb-review bluffs
tb-review boulders
tb-review
```

The command with no list turns review mode off and does not launch the game. A normal start then uses the main trail spawn. The lists live in `review/`. Rebuild them after a later pass with `python3 src/15_review_spots.py`.

## 3D viewer

You can look at the terrain, aerial photo, trails, and trees in a browser without opening the game.

```bash
cd viewer
./serve.sh
```

The script prints a local URL, usually `http://127.0.0.1:18780/`. Open that in a browser. It only listens on your machine.

The viewer does not include personal ride GPS tracks.

## Build pipeline

Python scripts in `src/` run in numbered order. They expect the raw downloads described in [SOURCES.md](SOURCES.md) (those large files are not in this repo) and the packages in [requirements.txt](requirements.txt).

| Script | What it does |
|---|---|
| `01_vectors.py` | OHV boundary, terrain square, and trail/road lines from USFS and OSM |
| `02_dem.py` | Mosaic the lidar DEM and write the heightmap |
| `03_imagery.py` | Aerial imagery and land cover |
| `04_trail_nodes.py` | Trail nodes used later by the level |
| `05_preview.py` | Preview images |
| `06_canopy.py` | Canopy height and tree list from the lidar point cloud |
| `07_trail_attrs.py` | Trail width and grade from lidar |
| `08_rides.py` | Refine widths from ride GPS (raw GPX files are not in this repo) |
| `09_pass2a_level.py` | First drivable BeamNG level: terrain, trails, lake, spawn |
| `10_pass2b_level.py` | Trees, a clearer packed-dirt trail strip, and lake water |

The scripts write the playable level into the local BeamNG mods folder, not into this repository.

## License

The **code** in this repository is [MIT](LICENSE). **Data** licenses and attribution are in [LICENSE-DATA.md](LICENSE-DATA.md), summarized below and in [SOURCES.md](SOURCES.md).

Unofficial fan-made map, not affiliated with or endorsed by BeamNG GmbH. Requires a legal copy of BeamNG.drive; stock game assets are referenced by path and not redistributed.

## Data credits

- **Elevation and canopy:** [KyFromAbove](https://kyfromabove.ky.gov/) Phase 2 lidar and DEM (USGS Quality Level 2), from the Kentucky Division of Geographic Information. The program states this basemap data is in the public domain; some catalog records also list CC-BY-4.0. Please attribute Kentucky DGI / KyFromAbove.
- **OpenStreetMap** roads and trails: © OpenStreetMap contributors, [ODbL](https://www.openstreetmap.org/copyright). Attribution is required. Share-alike applies to a public database derived from OSM ways. Features in the mixed GeoJSON files have a `source` field that says which lines came from OSM.
- **USDA Forest Service** Land Between the Lakes recreation sites, OHV trails, and Motor Vehicle Use Map (MVUM) roads: U.S. government work, treated as public domain. Acknowledgement of the Forest Service is requested.
- **Aerial imagery:** USDA National Agriculture Imagery Program (NAIP), 2022. U.S. government work, public domain.
- **Kentucky Lake chart:** U.S. Army Corps of Engineers Nashville District, Kentucky Lake navigation chart 7, used for the pass 4 lake bed. U.S. government work, public domain.

BeamNG stock meshes, textures, and materials are **referenced, not redistributed**. You need your own copy of BeamNG.drive to play the map.

Personal ride GPX files are not included. Processed trail-width tables derived from those rides are.

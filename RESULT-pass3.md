# Pass 3 result

Ground colors, gravel roads, and the map-edge barrier are in the live level. The riding-area heights match the pass 2b backup. Headless tests at 1920x1080 exited 0. No BeamNG or gamescope process was left. `mainLevel.lua` was removed after each run. `settings/settings.json`, `settings/imgui.ini`, and `settings/cloud/gameplay_stat.json` were copied back from the snapshot taken before each launch and match that snapshot.

The first headless test waited until no other BeamNG process was running. The edge retest found the GPU free.

## Land cover and materials

Source is the existing NAIP 2022 classification in `data/processed/landcover.tif` (classes from `src/03_imagery.py`), plus `data/processed/canopy_height_1m.tif` and `data/processed/tree_density_16m.tif`. No NLCD download.

| Layer | Ground model | Where |
| --- | --- | --- |
| tb_forest_floor | DIRT | Canopy. Jungle dark base, East Coast USA `t_forest_ground_02` detail, macro strength 0.04 |
| tb_grass | GRASS | NAIP open ground with canopy under 3 m |
| tb_dirt | DIRT | NAIP bare, no tall canopy, tree density under 30/ha |
| tb_gravel | GRAVEL | Forest roads, lots, and bare ground within 12 m of those roads |
| tb_packed_trail | GRAVEL | OHV trail strip, kept |
| tb_sand | SAND | Below the pool line, within 14 m of dry ground, plus wet shore |
| tb_mud | MUD | Rest of the lake bed below the pool line |
| tb_rock | ROCK | Bare ground on a slope of 42° or more |
| tb_asphalt | ASPHALT | Woodlands Trace and US 68 / Canton Road |

Cell counts: forest floor 11,986,916; grass 834,939; dirt 131,236; gravel 87,036; packed trail 597,121; sand 154,592; mud 2,948,583; asphalt 36,750; rock 43.

The overview reads as dark green woods, with lighter clearings and tan trails. The spawn is grass and a dirt track under the trees. The lake shot shows a grass bank and a pale strip at the waterline.

## Gravel roads

Centerlines from `data/processed/trails_and_roads.geojson` (MVUM preferred, OSM where MVUM has no line). Width from the lidar bench, widened where the aerial class is bare. Each road has `tb_gravel` (ground model GRAVEL) under it and a `tb_gravel_road` DecalRoad (stock jungle gravel). 48 decal parts. 122 trees were removed within half the road width plus 1 m. Forest files now have 69,878 items (was 70,000).

| Road | km | Width m |
| --- | --- | --- |
| 167 Turkey Creek Road | 1.667 | 6 |
| 167-A OHV 24hr generator access | 0.159 | 14 |
| 167-B OHV Pt F trail access | 0.288 | 12 |
| 167-C OHV Pt F camping access | 0.171 | 12 |
| 167-D Mays Cemetery access | 0.057 | 14 |
| 167-D1 OHV overflow parking | 0.464 | 18 |
| 167-D2 OHV Mays camping | 0.326 | 12 |
| 167-E OHV Pt 1 trail access | 0.188 | 9 |
| 343 Boat Dock Road | 0.123 | 6 |
| 413 Turkey Creek Cemetery Road | 0.114 | 6 |
| 68/80-A Fenton Lake Access | 0.913 | 8 |
| 68/80-A1 recreation access | 0.196 | 14 |
| 68/80-A2 | 0.633 | 9 |
| 68/80-A3 boat ramp access | 0.303 | 14 |
| 68/80-A4 | 0.091 | 6 |
| 68/80-B English Hill trailhead | 0.065 | 6 |
| 68/80-B1 Turner Cemetery access | 0.054 | 6 |

Gravel total 5.812 km. Paved, with `tb_asphalt` and ground model ASPHALT under the existing decals: Woodlands Trace (FS 100) 1.830 km, width 8 m; Canton Road (US 68) 1.719 km, width 12 m.

On Fenton Lake Access at (566, 3908) the D-Series reported `GROUND 1=GRAVEL/RUBBER 2=GRAVEL/RUBBER 3=GRAVEL/RUBBER`. The gravel shot shows the truck on a tan gravel surface.

## Edge barrier

Terrain was raised only in the outer 20 m, and only on land edges. Peak about 2.55 m, measured max 2.80 m, mean add 1.54 m on the 211,963 changed cells. Trees on that band were lifted (825). Interior cells `[20:4076, 20:4076]` are byte-identical to `backups/level-pass2b`. No height change outside that band. The lake edge has no berm.

Four invisible collision meshes, `tb_wall_west/east/south/north`, sit on the square edge (`isRenderEnabled` false, collision type Collision Mesh). COLLADA imported all four. A ray with terrain excluded hit the south wall at y=0.65.

The first drive started at y=16 on the inland slope. The truck rolled north to y=88 and never touched the wall. A second headless run placed it at y=10 and pushed it south at 7 m/s. It stopped at min y=3.90 and was still at y=4.02 after the push, with the thrust still applied. It did not cross the wall.

```
EDGE start x=2503.88 y=9.99 z=32.82
RAY hit x=2504.00 y=0.65 z=34.00
EDGE push_end x=2503.45 y=3.97 z=32.50 min_y=3.90
EDGE end x=2503.44 y=4.02 z=32.46 min_y=3.90 start_y=9.99
EDGE stop ok
```

## Frame time

1080p. Medians are the 120 fps vsync floor and are under 12 ms.

| Place | Samples | Mean | Median | Max |
| --- | --- | --- | --- | --- |
| Spawn | 480 | 8.34 ms | 8.33 ms | 9.11 ms |
| Woods A (3013, 1704) | 480 | 8.33 ms | 8.35 ms | 8.89 ms |
| Gravel road (566, 3908) | 480 | 8.33 ms | 8.33 ms | 9.64 ms |

The D-Series sat 0.32 m above the ground at the spawn, 0.28 m in the woods, and 0.30 m on the gravel.

## Screenshots

`shots-pass3/`:

- `pass3_overview.jpg` — same camera as the pass 2b overview: eye (2500, 700, 526), look (1600, 2100, 20)
- `pass3_spawn.jpg` — driving height at the spawn
- `pass3_gravel.jpg` — driving height on the gravel road
- `pass3_shore.jpg` — lake shore
- `pass3_edge.jpg` — south berm with trees on it
- `pass3_edge_stop.jpg` — D-Series on the berm during the wall test

## Log

No `NO-MATERIAL` line. The four wall DAEs imported. The known missing Turkey Bay license-plate template is still the only material warning.

```
13.91384|I|collada| Importing COLLADA: tb_wall_west.dae ...
13.93644|I|collada| Importing COLLADA: tb_wall_east.dae ...
13.93911|I|collada| Importing COLLADA: tb_wall_south.dae ...
13.94180|I|collada| Importing COLLADA: tb_wall_north.dae ...
17.19060|I|GELua.pass3| WALLS armed=4
26.22223|I|GELua.pass3| FRAME place=spawn samples=480 mean_ms=8.34 median_ms=8.33 max_ms=9.11
38.43137|I|GELua.pass3| FRAME place=woods_a samples=480 mean_ms=8.33 median_ms=8.35 max_ms=8.89
44.44846|I|GELua.pass3| GROUND 1=GRAVEL/RUBBER 2=GRAVEL/RUBBER 3=GRAVEL/RUBBER
48.43207|I|GELua.pass3| FRAME place=gravel samples=480 mean_ms=8.33 median_ms=8.33 max_ms=9.64
63.24819|I|GELua.pass3| RAY hit x=2504.00 y=0.65 z=33.87
```

`art/forest/eca_common.materials.json`, `eca_trees_beech.materials.json`, `eca_trees_douglasfir.materials.json`, and `eca_trees_oak.materials.json` match the pass 2b backup. `theTerrain.ter.depth.png` matches too.

## Problems

- 26 berm cells were shortened because a height near the 91 m terrain cap cannot take the full mound.
- Several OHV access roads and lots are wider than 7 m because contiguous bare land cover widened them. Turkey Creek Road itself is 6 m. Fenton Lake Access is 8 m.
- Rock is 43 cells. Bare lidar slopes top out near 22°, so almost nothing met the 42° cut.
- FS 343 and 68/80-B snapped 7 m and 9 m off their source lines. Fd-167-10 was left out because it sits within 10 m of a selected road.
- The first edge drive rolled inland. The 180° quaternion left the truck facing north, and throttle took it downhill. The retest used a southward velocity and the wall held.
- The four forest-material files and the lake depth image were not edited. Riding-area heights were not edited.

## Rollback

The pass 2b copy is `~/Projects/beamng-turkey-bay/backups/level-pass2b/` (the whole mod folder). To put it back:

```
MOD="$HOME/.local/share/Steam/steamapps/compatdata/284160/pfx/drive_c/users/steamuser/AppData/Local/BeamNG/BeamNG.drive/current/mods/unpacked/turkey_bay"
BAK="$HOME/Projects/beamng-turkey-bay/backups/level-pass2b"
rm -rf "$MOD" && cp -a "$BAK" "$MOD"
```

Do not run `src/11_pass3_level.py` again on a level that already has `pass3.applied`. That script refuses a second berm. `--repaint` only rewrites the layer map.

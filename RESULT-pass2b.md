# Pass 2b result

The level loads with the forest. Headless test at 21:19 CT, 1920x1080, exited 0. No BeamNG or gamescope process was left. `mainLevel.lua` was removed. `settings/settings.json`, `settings/imgui.ini`, and `settings/cloud/gameplay_stat.json` were copied back from the backup taken before launch and match that backup.

BeamNG was already closed, so it was not quit for this run.

## Trees

70,000 stock stems in 11 forest files. The game read all 70,000 (`forest_items=70000`, 11 types, one Forest object). About 82% broadleaf (57,352 oak and beech) and 18% pine (12,648 Douglas fir).

| Mesh | Count |
| --- | --- |
| tree_beech_forest_b | 12,864 |
| tree_beech_forest_a | 10,804 |
| tree_beech_large_c | 10,727 |
| tree_oak_forest_a | 10,715 |
| tree_oak_forest_b | 10,669 |
| tree_douglasfir_large_c | 6,121 |
| tree_douglasfir_large_b | 5,955 |
| tree_oak_large_a | 791 |
| tree_douglasfir_small_a | 572 |
| tree_oak_sml_b | 488 |
| tree_beech_small_b | 294 |

Material fix is confirmed. `art/forest/eca_common.materials.json`, `eca_trees_beech.materials.json`, `eca_trees_douglasfir.materials.json`, and `eca_trees_oak.materials.json` are in the level. `beamng.log` has no `NO-MATERIAL` line. The close-up shows gray-brown bark and green leaves.

## Trails

OHV lines are a `tb_packed_trail` terrain strip (gravel ground model) plus the stock dirt tire-track decal. In the woods the track reads as a dirt road with ruts. At the open spawn it is a lighter double-track on the ground paint.

## Lake

`theTerrain.ter.depth.png` is present (4096 grayscale). The old "depth image map not existing" line is gone. The water column is 0.67 m. That is too shallow to float the D-Series: dropped at the deep cell (857, 76) it settled at z=0.09 on terrain 0.08. The shore shot shows a shallow sheet with the bed visible through it, and a treed bank on the far side. The overview shows the west water.

## Frame time

1080p, vsync cap at 120 fps (8.33 ms). All three medians are under 12 ms, so the forest was not thinned.

| Place | Samples | Mean | Median | Max |
| --- | --- | --- | --- | --- |
| Spawn | 480 | 8.33 ms | 8.34 ms | 9.10 ms |
| Woods A (3013, 1704) | 480 | 8.33 ms | 8.33 ms | 8.88 ms |
| Woods B (2699, 3300) | 480 | 8.33 ms | 8.33 ms | 8.96 ms |

The D-Series (`pickup`, `d15_4wd_A.pc`) sat 0.32 m above the ground at the spawn, 0.27 m at woods A, and 0.26 m at woods B.

## Screenshots

`shots-pass2b/` (also under the user folder `screenshots/`):

- `pass2b_spawn.jpg` — driving height at the spawn, truck on the trail, trees ahead
- `pass2b_trees.jpg` — close-up of oak and beech, bark and leaves textured
- `pass2b_woods.jpg` — woods trail with the dirt track and the truck
- `pass2b_shore.jpg` — east bank looking along the lake; far shore is treed
- `pass2b_overview.jpg` — forested hills, trail lines, west water

## Log

```
11.38031|I|GELua.levelLoading| Level loading: 'levels/turkey_bay/'...
11.98309|D|forest| Read 70000 forest items split into 11 different types
15.18425|I|GELua.levelLoading| Level loaded in 3.804s: init 0.007s + datablocks 0.031s + materials 0.004s + objects 0.985s + ai.map 0.000s + decals 0.000s + physics 0.138s + cam 0.000s + player 1.953s + fade 0.684s
24.23263|I|GELua.pass2b| FRAME place=spawn samples=480 mean_ms=8.33 median_ms=8.34 max_ms=9.10
39.63469|I|GELua.pass2b| FRAME place=woods_a samples=480 mean_ms=8.33 median_ms=8.33 max_ms=8.88
51.84419|I|GELua.pass2b| FRAME place=woods_b samples=480 mean_ms=8.33 median_ms=8.33 max_ms=8.96
63.26062|I|GELua.pass2b| VEHICLE lake x=857.01 y=76.00 z=0.09 terrain=0.08 delta=0.01 jbeam=pickup
63.28762|I|GELua.pass2b| OBJECTS lake=true forest_objects=1 forest_items=70000 trail=true
63.28767|I|GELua.pass2b| RESULT ok
```

No Lua error came from the level. Non-fatal lines, same class as pass 2a: no `globalEnviromentMap` on LevelInfo (default sky cubemap), missing Turkey Bay license-plate template, DLSS NGX init failed (`0xbad00001`) in the headless run.

## Problems

The lake is 0.67 m deep. The D-Series sits on the bed. The terrain zero was not changed.

The round HUD minimap is still nearly black. `minimap.jpg` itself was not part of this pass.

The spawn trail is lighter than the woods track.

## Rollback

Pass 2a is `backups/level-pass2a/levels/turkey_bay/`. It has no `forest/`, no `art/forest/`, no `main/MissionGroup/vegetation/`, and no `theTerrain.ter.depth.png`. Copying the backup over the live level and removing those four leaves the 2a terrain, materials, and roads:

```
LIVE=~/.local/share/Steam/steamapps/compatdata/284160/pfx/drive_c/users/steamuser/AppData/Local/BeamNG/BeamNG.drive/current/mods/unpacked/turkey_bay/levels/turkey_bay
BAK=~/Projects/beamng-turkey-bay/backups/level-pass2a/levels/turkey_bay
rm -rf "$LIVE/forest" "$LIVE/art/forest" "$LIVE/main/MissionGroup/vegetation" "$LIVE/theTerrain.ter.depth.png"
cp -a "$BAK/." "$LIVE/"
```

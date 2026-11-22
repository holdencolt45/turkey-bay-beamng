# Pass 2a result

The level loads. Menu name is **Turkey Bay OHV**. Folder name is `turkey_bay`. In freeroam, pick that map. The default spawn is the start of MAIN TRAIL, PTS. 1-9 (YQMYM01), facing north along the trail.

## Where it is

`~/.local/share/Steam/steamapps/compatdata/284160/pfx/drive_c/users/steamuser/AppData/Local/BeamNG/BeamNG.drive/current/mods/unpacked/turkey_bay/levels/turkey_bay/`

Built by `src/09_pass2a_level.py`. Numbers are in `src/pass2a_build_stats.json`. No other mod, the game install, and the pass-1 files were left as they were. The test run rewrote `settings/settings.json`, `settings/imgui.ini`, and `settings/cloud/gameplay_stat.json`. Those three were copied back from a backup taken before launch.

## What was built

Terrain is 4096 by 4096, 1 m squares, max height 91 m, written as a version-9 `.ter` (`theTerrain.ter`, 50,331,708 bytes). Height zero is **107.0 m NAVD88**, which is the zero used by `terrain/heightmap_u16.png` and by the trail node z values. The work-order line that says 107.7 would have lifted every trail off the grid. Water at 107.75 m NAVD88 is therefore 0.75 m above this zero.

Readback of the `.ter` matches the arrays that were written. Cells that were not edited match the PNG. Examples: world (4095, 4095) is u16 58700, 81.51 m, 188.51 m NAVD88; world (3000, 3000) is u16 55247, 76.71 m. The southwest lake bed is 0.08 m in the `.ter` and 0.75 m in the PNG, because the lake was lowered. Trail nodes sat on the uncut grid with a median error of 0.027 m. Stored heights run from 0.08 m to 89.30 m (107.08 to 196.30 m NAVD88).

Ground materials use Jungle Rock Island textures and core groundmodels only:

| Material | Groundmodel | Samples |
| --- | --- | --- |
| tb_forest_floor | DIRT | 11,812,684 |
| tb_grass | GRASS | 737,520 |
| tb_dirt | DIRT | 3,963,993 |
| tb_gravel | GRAVEL | 123,541 |
| tb_rock | ROCK | 139,478 |

Forest and grass-with-canopy at least 3 m are forest floor. Short grass stays grass. Bare ground is dirt, or gravel where the NAIP is bright (mean RGB at least 145). Slopes of 22 degrees or more turn grass into dirt. Slopes of 34 degrees or more, and bare slopes of 28 degrees or more, are rock. There is no forest-floor groundmodel in the 0.40 core list, so that texture uses DIRT.

The west water (land-cover water below 1.6 m, 3,106,124 cells) was dropped to a bed near 0.08 m, feathered over 8 m. A WaterPlane named `lake` sits at z = 0.75, centered at (1199.5, 1908.5), 3984 m across. Terrain above the plane covers it. The height format cannot store a negative z, so the water is about 0.67 m deep in the middle.

OHV lines are DecalRoads, material `tb_ohv_tread` (stock gravel dirt road). 339 segments, 874 road objects. Widths from `trail_width_final.csv`: 52 lidar, 7 averaged, 38 rides, 239 left at the 4 m default. Trails 8357, 7211, and 3303 are 4 m even though the CSV had ride widths 9.5, 8.5, and 6.6. The tread is cut about 0.12 m, never more than 0.35 m, and cliffs steeper than 42 degrees were left alone. `ride_offtrail.geojson` was not used. 1,475 unpaved non-OHV lines were skipped.

Paved decals, material `tb_paved`: Canton Road (trunk, asphalt, 12 m, 5 parts), Woodlands Trace (secondary, 8 m), one asphalt path (7 m), one concrete track (7 m). 24 road objects. These are visual only. The ground under them stays whatever terrain material is painted there. Adding asphalt would have been a sixth material.

Spawn object `spawn_main_trail` is at (2246.679, 573.240, 4.426), 0.7 m above the cut tread, facing +Y. `info.json` title is `Turkey Bay OHV`, size `[4096, 4096]`, description cites USGS and KyFromAbove lidar, NAIP 2022, and USFS trails. The menu preview is the in-game overview shot. `minimap.jpg` is a north-up NAIP.

## Test

Steam was already running, so `steam -applaunch` would have opened the game on the main display. The same Proton was used instead, inside gamescope, off that display:

`gamescope -W 1920 -H 1080 --backend headless` wrapping Proton-GE Latest (`compatdata/284160`) on `BeamNG.drive.exe -gfx d3d12 -nogfxgpudriven -level turkey_bay -vehicleConfig pickup/d15_4wd_A.pc`.

The game exited 0. No BeamNG or gamescope process was left. The temporary `mainLevel.lua` was removed.

Level load, from `beamng.log`:

```
15.00446|I|GELua.levelLoading| Level loading: 'levels/turkey_bay/'...
19.10003|I|GELua.levelLoading| Level loaded: /levels/turkey_bay/main.level.json
22.58185|I|GELua.levelLoading| Level loaded in 7.577s: init 0.003s + datablocks 0.040s + materials 0.002s + objects 4.051s + ai.map 0.000s + decals 0.000s + physics 0.030s + cam 0.000s + player 2.578s + fade 0.872s
34.61731|I|GELua.pass2a| FRAME samples=482 mean_ms=8.30 median_ms=8.27 max_ms=9.13
34.61798|I|GELua.pass2a| VEHICLE x=2246.64 y=573.23 z=4.05 terrain=3.73 delta=0.32 jbeam=pickup dx=-0.04 dy=-0.01
34.61801|I|GELua.pass2a| OBJECTS lake=true trail=true
46.33631|I|GELua.pass2a| RESULT ok
```

The Gavril D-Series (`pickup`, `d15_4wd_A.pc`) settled 0.32 m above the terrain, 4 cm from the spawn point. Frame time at the spawn was about 8.3 ms (about 120 fps) at 1920x1080. The measured max in that window was 9.1 ms.

Screenshots, also under the user folder `screenshots/` from the run:

- `shots-pass2a/pass2a_vehicle.jpg` — truck on the ground, lake on the horizon
- `shots-pass2a/pass2a_trail.jpg` — same spawn from the side
- `shots-pass2a/pass2a_lake.jpg` — west water and the far shore
- `shots-pass2a/pass2a_overview.jpg` — the OHV lines as light tracks across the hills

No Lua error came from the level. The log does have these non-fatal lines: missing `theTerrain.ter.depth.png` (fluids disabled as a ground type), no `globalEnviromentMap` on LevelInfo (the truck used the default sky cubemap), a missing Turkey Bay license-plate template, DLSS init failed in the headless run, and D3D12MA "unfreed empty allocation" lines during shutdown.

## Problems

The water surface draws, and the lake shot shows it. There is no `.ter.depth.png`, so the engine will not treat the lake as a fluid ground type. A truck driven into the water will not get water drag until that depth map exists.

Paved roads do not change the physics material.

Up close at the spawn the gravel decal is faint against the dirt paint. From the overview the same decals read as tracks.

The round HUD minimap was nearly black in the shots. `minimap.jpg` itself is a normal north-up NAIP.

There are no trees. That is pass 2b.

## Pass 2b

Plant from `data/processed/trees_local.csv` (`x_m`, `y_m`, `z_m` above this same terrain zero, `height_m`). The file has on the order of 227,000 stems. That is too many to drop in raw. Thin with `tree_density_16m.tif`, or keep the taller stems (around 7 m and 9 m cuts land near 113,000 and 70,000). Do not plant on the water or on bare dirt. Canopy that was classed as grass is already painted forest floor, so the ground under the trees is ready. BeamNG forests in 0.40 are Forest items (`.forest4.json` style), which this pass did not build. Keep the trees out of the lake bed and off the paved ribbons.

# Pass 5 result

The main gravel road follows the lidar bench, and the three hilltop ponds hold water. Code is `src/13_pass5_level.py`. The pass 4 copy is `backups/level-pass4/` (no `pass5.applied`). Headless 1920x1080, D-Series, d3d12, gamescope headless, Proton-GE Latest. Game exit 0. `mainLevel.lua` removed. `settings/settings.json`, `settings/imgui.ini`, and `settings/cloud/gameplay_stat.json` match the pre-launch snapshot. No BeamNG or gamescope process left. BeamNG was already open, so a 60-second notice went up and that process was closed before the test.

## What changed

Land height matches pass 4 except the main-trail corridor and the three pond beds. The lake plane is still at world z 1.052. Shore band, lake bed, edge berm, invisible walls, and the fall materials are unchanged. Other trails keep their packed paint and decals except where the new corridor crosses them.

YQMYM01 (8.72 km) was resampled at 2 m and snapped to the lidar bench with the version-5 detector, then median- and box-filtered. Weak runs longer than 30 m stay on the USFS line. Junctions blend back over 20 m. The new tread is flat for 2.75 m each side of that line, with a 2 m blend, and is painted `tb_gravel` (GRAVEL). The old packed paint outside the new corridor, and not within 3 m of another trail, went back to forest floor or grass. The old OHV decals on that line are now `tb_gravel_road` chunks (`tb_main_00001` …, 93 of them, width 5.5 m). Roads 167, 167-B, and 167-E were re-snapped and repainted the same way, without a new cut. The lots were left alone.

## Main-trail offset

Distance from the USFS line to the lidar bench, before this pass: median 0.94 m, p90 4.27 m, max 13.78 m. After the snap, the remaining gap to that bench is median 0.0 m, p90 2.67 m, max 10.48 m. The built line itself sits a median 0.17 m off the USFS line (p90 2.27 m, max 13.78 m).

Stretches moved more than 4 m include the spawn (s 66–144 m, 13.8 m, grid 2237, 683), s 1608–1620, 1816–1842, 5514–5530, 5728–5780, 5902–6038, 6100–6130, 6282–6314, and 8670–8704. QA: 4,363 nodes, 9 jumps over 1 m (0.21%), none left the square.

## Height cells

| Reason | Cells | Notes |
| --- | ---: | --- |
| Old tread restored to lidar | 1,367 | Outside the new corridor, where the live height was below lidar |
| New tread and blend | 79,948 | Median abs change 0.091 m. 18,056 cells hit the −0.40 m cut cap |
| Pond beds | 5,135 | P1 1,214, P2 2,652, P3 1,269 |

Nothing else moved. Max abs change is 2.299 m, on the P1 bed. Overlap between the road mask and the ponds was 0.

## Layers

| Layer | Before | After |
| --- | ---: | ---: |
| tb_forest_floor | 12,015,684 | 12,005,821 |
| tb_grass | 824,456 | 823,750 |
| tb_dirt | 31,467 | 30,910 |
| tb_gravel | 44,105 | 89,862 |
| tb_rock | 16 | 16 |
| tb_packed_trail | 597,121 | 556,746 |
| tb_sand | 60,026 | 60,026 |
| tb_mud | 3,021,073 | 3,026,817 |
| tb_asphalt | 36,750 | 36,750 |
| tb_shore_gravel | 113,328 | 113,328 |
| tb_clay | 33,190 | 33,190 |

Packed recode off the old main line: 1,686 cells. Sand, asphalt, shore gravel, rock, and clay are unchanged.

## Ponds

| Pond | Area | Water z | NAVD88 | Depth | Blocks | Cover | Spill |
| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: |
| P1 south | 1,311 m² | 86.79 | 193.79 m | 0.36–2.00 m | 3 | 1,198 / 1,307 | 4 |
| P2 east | 2,802 m² | 86.58 | 193.58 m | 0.36–2.00 m | 3 | 2,657 / 2,799 | 3 |
| P3 west | 1,365 m² | 86.00 | 193.00 m | 0.37–1.20 m | 4 | 1,242 / 1,363 | 5 |

Ten WaterBlocks, plus the lake plane. Each block is at least 20 m on both sides, with a 0.5 m surface cell so the mesh reaches the edge. Spill is cells of a block more than 1.5 m outside the outline. Leak cells (that far out and below the water) are 0. P2 keeps its island (147 cells). Mud covers the shore ring. 218 trees removed, 69,639 kept.

## Test

| Place | Samples | Mean | Median | Max |
| --- | ---: | ---: | ---: | ---: |
| Spawn | 480 | 8.33 ms | 8.33 ms | 9.25 ms |
| Woods | 481 | 8.33 ms | 8.34 ms | 9.78 ms |
| Ponds | 480 | 8.33 ms | 8.33 ms | 8.86 ms |

Pass 4 median was 8.33 ms. On the spawn stretch the wheels reported `GROUND road 1=GRAVEL/RUBBER` (all three). The truck started at (2231.72, 650.26), drove 76.8 m along the snapped line, and ended at (2232.41, 727.04) with lateral error 0.47 m, still on GRAVEL. `ROAD drive ok`. At P2 a ray hit the water at world z 86.58 and the bed at 84.58 (depth 2.00 m). The south wall still stops the truck: start y 9.99, min y 3.89, `EDGE stop ok`. Log has no NO-MATERIAL line and no water or terrain error. `WATERBLOCKS 10`. `RESULT ok`.

Screenshots: `shots-pass5/pass5_main_road_spawn.jpg`, `pass5_main_road_2.jpg`, `pass5_main_road_top.jpg`, `pass5_ponds.jpg`, `pass5_ponds_top.jpg`, `pass5_minimap.jpg`, `pass5_overview.jpg`. The ponds read as three continuous pools. The east pool has a dry island. Grass berms stay between them.

## Known issues

Weak bench scores longer than 30 m stay on the USFS line, so the residual still reaches 10.48 m. The stretch near s 8140–8196 (grid 3574, 1407) is in that set. s 460–550 is only partly moved (s 488–500 is past 4 m). Junction blends pull the offset back to the meeting point over 20 m. 18,056 tread cells wanted a deeper cut than 0.40 m and were capped. Pond corners follow the rectangles, and a handful of cells sit just past the mud ring. The tips of each outline are the cells the blocks do not cover.

## Rollback

```
rsync -a --delete ~/Projects/beamng-turkey-bay/backups/level-pass4/ \
  ~/.local/share/Steam/steamapps/compatdata/284160/pfx/drive_c/users/steamuser/AppData/Local/BeamNG/BeamNG.drive/current/mods/unpacked/turkey_bay/
```

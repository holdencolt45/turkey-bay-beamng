# Turkey Bay pass 7

Stage A and Stage B are on the live level. No BeamNG process was running at apply (15:50 CT), so none was closed. Lake WaterPlane is still world z 1.052. Bluffs, boulders, and the traffic scripts were not touched.

## Stage A: 10 creek fords

The filter was exactly X096, X138, X192, X214, X275, X321, X345, X421, X549, X591. Each ford cuts the live height toward that cell's lidar bed, never above the live height, cap 0.60 m, and the cut itself is slope-limited. Five fords were already near the lidar bed, so the cut is about one height step. X549's depth reading goes from 0.13 m to 1.10 m because the profile now finds the real bank; the deepest cut there is 0.20 m, not a 1 m trench. X591's CSV road is not a DecalRoad; the ford is on `tb_main_00010`. DecalRoad node z was updated (15 roads, 30 nodes moved, 22 added). Six trees removed. QA plots are in `qa-pass7/fords/`.

| id | grid x | grid y | road | depth before | depth after | max cut | cells |
| --- | --- | --- | --- | --- | --- | --- | --- |
| X096 | 1469.4 | 2745.0 | tb_ohv_00526 | 0.20 | 0.20 | 0.00 | 4 |
| X138 | 1696.7 | 2025.3 | tb_ohv_00747 | 0.07 | 0.07 | 0.00 | 4 |
| X192 | 1883.8 | 2210.2 | tb_ohv_00119 | 0.28 | 0.48 | 0.20 | 76 |
| X214 | 1985.5 | 3085.9 | tb_main_00043 | 0.22 | 0.36 | 0.20 | 72 |
| X275 | 2239.3 | 1077.0 | tb_main_00006 | 0.25 | 0.34 | 0.20 | 124 |
| X321 | 2388.9 | 1712.9 | tb_ohv_00686 | 0.03 | 0.03 | 0.00 | 5 |
| X345 | 2461.3 | 3554.2 | tb_ohv_00462 | 0.33 | 0.33 | 0.00 | 3 |
| X421 | 2806.5 | 2035.6 | tb_ohv_00799 | 0.24 | 0.24 | 0.00 | 8 |
| X549 | 3437.5 | 3458.8 | tb_main_00063 | 0.13 | 1.10 | 0.20 | 123 |
| X591 | 2310.8 | 1462.7 | tb_main_00010 | 0.19 | 0.39 | 0.20 | 113 |

## Stage B: ponds

Beds were not recarved. A bank about 3 m outside each NHD outline was raised so the ground just outside the shore sits above that pond's water (a few cm to about 0.5 m). Water is non-overlapping rectangles inside a 2.2 m buffer, cloned from the pass-5 block fields (murky green-brown, P3 darker, fullReflect false, reflectTexSize 32). The lake plane was kept. Blocks went from 10 to 34 (P1 3→9, P2 3→12, P3 4→13). Dry carved cells outside the water: P1 103→0, P2 136→0, P3 112→0. Flood check (terrain below water inside a block and outside the outline): 6, 6, and 26 before, all 0 after. Every below-water cell inside the outline is covered. Islands kept: P1 93, P2 147, P3 94, heights unchanged.

## Cells, paint, trees

Height changes are only the ford cuts and the pond banks. Ford cuts: 532 cells, max drop 0.202 m. Pond banks: 819 cells, max raise 0.528 m. Other height codes match the pre-stage terrain. Paint inside the fords: gravel 89862→90355, mud 3026817→3027038, packed trail 556746→556344, forest floor 12005821→12005523, grass 823750→823736. Rock, asphalt, shore, sand, dirt, and clay counts are unchanged. Trees removed: 6.

## Test

Headless gamescope, 1920×1080, Proton-GE Latest, D-Series `pickup/d15_4wd_A.pc`. Settings files were restored and matched; `mainLevel.lua` was removed; no BeamNG or gamescope process was left. A stock D-Series crossed X549 on `tb_main_00063`: start (3440.14, 3485.37), end (3440.40, 3443.36), min speed 0.42 m/s, exit speed about 6 m/s, not stuck. It wandered up to 5.3 m off the centerline and was back in the crossing at the exit. Tread contacts were GRAVEL. Bed contacts were MUD (two wheels) and GRAVEL (one). Map loaded with 16161 nodes. `setupTraffic(3)` spawned 6 other vehicles on the road east of the ponds; the log shows no ford, navgraph, water, or terrain error. Final-run frame medians: spawn 8.33 ms, ford 8.32 ms, pond 8.33 ms (pass 5 was 8.33). Pond rays: P1 water 86.79 bed 84.79 depth 2.00; P2 86.58 / 84.58 / 2.00; P3 86.00 / 84.80 / 1.20. Memory stayed near 5 Gi used and 10 Gi available on the 16 Gi machine; swap about 4 Gi of 24. Other apps were left open.

## Screenshots

- `shots-pass7/pass7_ford_drive.jpg` — D-Series at 44 mph in X549, in the creek, climbing the far bank.
- `shots-pass7/pass7_ford_X549.jpg` — driving view north of X549, looking through the ford.
- `shots-pass7/pass7_ford_X214.jpg` — driving view at the X214 gravel ford.
- `shots-pass7/pass7_ford_X192.jpg` — driving view at X192.
- `shots-pass7/pass7_ford_X321.jpg` — driving view at X321.
- `shots-pass7/pass7_ford_X549_top.jpg` — top-down of the main road crossing the creek at X549.
- `shots-pass7/pass7_ford_X214_top.jpg` — top-down of X214.
- `shots-pass7/pass7_pond_P1.jpg` — shore view of P1, murky green water.
- `shots-pass7/pass7_pond_P2.jpg` — shore view of P2 with the island.
- `shots-pass7/pass7_pond_P3.jpg` — shore view of darker P3.
- `shots-pass7/pass7_ponds_top.jpg` — all three ponds, same framing as the pass 5 top shot.
- `shots-pass7/pass7_minimap.jpg` — rebuilt minimap with the fords and the new pond shapes.

## Known issues

X549's footprint still has a 46° cell on the lidar bank beside the tread. The truck crossed it. The pond water follows the wet cells (dry 0, flood 0) but the surface is 34 rectangles, including strips about 2 m wide, so the edge still reads as straight cuts in the shore shots. Blocks do not overlap. An earlier traffic spawn of a stock runner logged `[NO-MATERIAL] trunnr_interior`; the final run did not spawn that vehicle and has no NO-MATERIAL line. The level is missing a global environment cubemap, which BeamNG already replaces with its default.

## Rollback

Stage B only: `rsync -a --delete ~/Projects/beamng-turkey-bay/backups/level-pass7a/` onto `mods/unpacked/turkey_bay/`. Both stages: the same from `backups/level-pass6/`. Do not overwrite those backup folders.

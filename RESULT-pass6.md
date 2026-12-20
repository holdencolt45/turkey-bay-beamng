# Pass 6 analysis (WO-0232) — test maps only

Nothing was written into the live level. Lidar elevation stays the reference.

## Counts

Boulders published: 22 local mounds, all from class-2 relief. Confidence bands: 0.80–1.00: 2, 0.60–0.79: 1, 0.40–0.59: 1, 0.00–0.39: 18. Geometric candidates before the mound test: 861. Class-1 blobs that survived the shape tests: 34, and none of them passed the mound test.

Ledges: 470 segments, 8.73 km. Median of mean step height 1.74 m. 90th percentile of max step 2.7 m. 213 of them sit on a creek bank (within 12 m). Bluffs (max step over 3 m): 54 segments, 0.89 km, median mean height 2.78 m, 90th percentile of max step 3.85 m, 20 on a creek bank. Shoreline banks (median elevation below 359 ft / 109.42 m): 1 segment, 10 m. The lake edge itself is a gentle shelf (median slope about 7 degrees). Steeper ground starts inland and is in the ledge/bluff list.

Creeks: 870 segments, 90.37 km, after dropping pieces under 20 m. Strahler order 1: 68.63 km (618). Order 2: 19.30 km (227). Order 3: 2.45 km (25). No order 4. Incised (mean depth at least 0.5 m): 74.41 km. Backwater (bed below 359 ft): 0.41 km. Thresholds used: accumulation at least 5,000 m² for a channel and 20,000 m² for a main creek. A 2,000 m² cut produced about 128 km of hairball, so the minor cut was raised to 5,000 m².

NHD HR: 118 network flowlines cached. 31.6% of lidar channel cells are within 10 m of an NHD line (27.26 km of segments match). 49.2% of NHD cells have no lidar channel within 10 m. Excluding artificial paths (lake centerlines and similar), that unmatched share is 40.4%.

Trail and decal-road crossings: 604. Live terrain already has a dip at 454 of them (live cross-section depth at least 0.25 m and at least half the lidar depth). 150 do not. Only 10 of those 150 are at least 0.4 m deep in the lidar. The crossings map numbers those 10. Every crossing is still a dot. The CSV is the full list. Live minus lidar median on the check profiles is 0.00 m.

## Method

Boulders. Class-2 points binned at 0.5 m, minus a 2 m morphological opening, so a rock the ground filter kept still shows as relief. Class-1 points 0.4–4 m above the 1 m DEM were clustered the same way. A blob had to be at least 0.5 m of relief, about 1.8–60 m², elongation at most 2.6, and clear of trails (3 m, or 8 m on the pass-5 corridor), the campground, water, and land below 359 ft. Leaf-on NDVI was not used as a reject. The opening also lights up slope noses, so a published mound must be higher than the ground in all 8 directions at 2 m (by at least 0.25 m), at least 0.55 m above the 2 m ring, still 0.40 m above the 8 m ring, with no more than 0.25 m of extra fall between 2 m and 8 m, and clear in at least 6 directions at 4 m.

Ledges. On the 1 m DEM a 0.5 m step is only about 27 degrees, so the face test is a step of at least 0.5 m over 4 m, face slope at least 28 degrees, and both benches (2 m uphill and downhill) at most 22 degrees and at least 8 degrees flatter than the face. Minimum length 8 m. Lines with 40% or more of their pixels inside a road buffer (half width plus 4 m), a pond berm (8 m), or the campground were dropped. Max step over 3 m is a bluff.

Creeks. Where an NHD line crosses a 4 m trail buffer, a 3×3 notch was lowered so the fill does not dam the culvert. Depressions were filled, flats were routed to a spill or the map border, then D8 accumulation. Depth and width come from a cross-section every 10 m. Channels stop at the lake draw (108.2 m).

## What the hand checks showed

Fifteen published mounds were plotted (cross-section plus a point-cloud side view). `boulder_checks/index.csv` is that set.

B001 (grid 920, 4087, about 2.8×2.2×0.9 m, open ground) and B002 (grid 3668, 1210, about 3.2×2.4×0.9 m, open ground) are real compact piles. The points sit in the ground class. There is no separate single-return cap, so they may be rock, gravel, or soil. B003 (grid 3673, 2378) is a peak in the 0.5 m mean and a flat-looking cloud. Uncertain. The other 19 are under canopy. The checks of those (B004 onward) are slope noise or root mounds. Their reasons include `woods_mound_probable_root_or_stump`. An earlier, looser pass published 234 "boulders" that the same plots showed were hillsides and leaf-off trunks (single returns up through the canopy). Those figures are still in `boulder_checks/` beside the current index. This square does not have a set of free-standing boulders worth placing. Outcrops here are the ledge and bluff lines, not isolated rocks.

Ledge false positives to expect: short steps just outside the road buffer, including cuts along the highway in zoom 1, and woods terrace edges. The creek-bank lines in zooms 2 and 4 follow real valley walls.

## Maps (look here first)

1. `reference/diag-pass6/zoom_2_hillshade_naip.png` — ledges and a bluff along a hollow, grid x 3170–3870, y 2530–3230.
2. `reference/diag-pass6/zoom_3_hillshade_naip.png` — the creek network, grid x 1890–2590, y 1762–2462.
3. `reference/diag-pass6/zoom_4_hillshade_naip.png` — bluffs on the north rim, grid x 2274–2974, y 3396–4096.

Also: `map_overview_hillshade.png`, `map_overview_naip.png` (4096 px wide), `map_crossings.png`, `zoom_1_hillshade_naip.png` (open mounds and the highway). `stats.json` holds the counts.

Other outputs: `boulders.geojson`, `boulders.csv`, `ledges.geojson`, `ledges.csv`, `creeks.geojson`, `creek_crossings.geojson`, `creek_crossings.csv`, `navgraph_candidates.csv`, code in `reference/diag-pass6/`.

## AI crash (not fixed)

At sim time 693 s the log reports `ai.lua:3095` `planAhead`: attempt to perform arithmetic on a nil value. The stack has `n = 0` and `route.pathLength = {}` while the plan still has 19 segments (`planCount = 19`, `planLen` about 105 m). Stock `ai.lua` does `distance(...) + route.pathLength[n]` with `n = #route.pathLength`. On an empty table `#` is 0, and `pathLength[0]` is nil. The path-trim around line 5696 writes nil into `pathLength` once an index is missing, and the length then collapses to 0. `lastLaneChangeIdx` was -8 at the crash, which fits that trim having run past the start of the path. This is a stock bug. No road was edited.

The waypoint names in the stack are node names, not DecalRoad names. `tb_ohv_005763` and `tb_ohv_005764` are nodes 3 and 4 of `tb_ohv_00576` (grid 841.8, 1438.6 to 841.5, 1438.3, spacing 0.41 m). The player nodes `tb_ohv_002794` and `tb_ohv_002795` are nodes 4 and 5 of `tb_ohv_00279` (grid 784.3, 1606.0 to 783.6, 1607.5, spacing 1.63 m). Neither pair is a zero-length segment. `tb_ohv_00279` does have a duplicate node elsewhere (index 26, grid 752.9, 1666.3, 0.014 m).

Scan of 1,004 drivable DecalRoads: 197 duplicate consecutive nodes under 0.05 m, 7 zero-length segments, 6 one-node spurs, 4 turns of at least 150 degrees, 670 endpoint gaps of 0.05–1.5 m, no overlapping duplicate roads, no width at or below 0, no road with fewer than 2 nodes. The 670 gaps are mostly junctions that were not snapped. They are candidates, not the cause of this nil. Rows are in `navgraph_candidates.csv`, including the two crash roads.

Traffic around the crash: two unmarked Roamers spawned near grid (2304, 593) and (2417, 634). The exception disabled a Roamer (`Error 0 spawning vehicle "roamer"`). The repeated "respawned with big damage" lines are two pickups, ids 21128 (`d10_4wd_zeta_A.pc`) and 21614, from about 197 s through the crash and after. The log has 128 of those lines.

## Later, if approved

Do the creek fords first. Only the crossings where the live terrain has no dip and the lidar notch is at least 0.4 m (10 of them, listed on `map_crossings.png`). Cut the live height toward the lidar bed, cap the extra cut near 0.6 m, and keep the ford about as wide as the trail plus 2 m. Material `tb_mud` in the bed and `tb_gravel` on the trail. No new WaterBlocks. These creeks are dry in the leaf-off lidar, and the lake and ponds already have water.

Second, paint `tb_rock` on the bluff faces (54 segments, 0.89 km) and sharpen only where the 1 m DEM smeared a step, with a small cap so the edit stays close to the lidar.

Third, meshes only if a photo check agrees that B001 and B002 are rock. Use stock shapes already in the game: `eca_rock_medium_1`, `eca_rock_medium_2`, `eca_rock_big_narrow`, `eca_rock_big_wide` (east_coast_usa) or `GC_rock_boulder_01` (small_island). Scale to the measured length, width, and height. Collision on. Two objects, not a forest of them. Do not place the other 20.

Risks: any terrain edit moves the heights the AI navgraph was built from, so fords want a navgraph rebuild. A large set of colliding rocks costs frame time. Inventing rocks the lidar does not show would fight the heightmap.

## Runtime

Boulder stream (final run): 1 min 35 s, peak RSS 4.13 GB. Creek extraction: 33 s, 1.52 GB. Ledges: 9 s, 1.09 GB. Maps: 34 s, 2.22 GB. Navgraph scan: under 1 s. The mound rule was tightened and the boulder script was run more than once; each pass was about 4 GB and 1.5 min. Download: NHDPlus HR flowlines, 118 features, `reference/diag-pass6/cache/nhd_hr_flowlines.json` (about 105 KB). scikit-image 0.26.0 was installed into the project venv for the fill and the skeleton. No game process was started. No level file was written.

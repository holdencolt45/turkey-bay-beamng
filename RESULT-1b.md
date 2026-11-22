# Turkey Bay OHV, pass 1b

Trees and trail width come from the same 4096 m square as pass 1 (NAD83 / UTM zone 16N, southwest corner 400793 E, 4066575 N). The canopy is the KyFromAbove Phase 2 lidar point cloud. The statewide first-return DSM was set aside because Kentucky's notes say it breaks up on the Land Between the Lakes water, and the 16 point-cloud tiles for this square are only 1.27 GB, so they were streamed one tile at a time. They are the same leaf-off flight as the pass-1 DEM (5 December 2019 through 6 March 2020). Ground points sit on that DEM with a median difference of about 1 mm. Pass-1 files were left as they are. AllTrails rides were not read. BeamNG was not opened.

## Files

- `data/raw/lidar/` — the 16 COPC tiles and `tiles.json`. URLs and the license note are in SOURCES.md.
- `data/processed/canopy_height_1m.tif` — canopy height in meters on the terrain grid. First return minus the bare-earth DEM. Water is 0. Empty cells are -9999.
- `data/processed/tree_density_16m.tif` — detected trees per hectare in each 16 m cell, aligned to the same square.
- `data/processed/trees_local.csv` — one row per tree candidate. `x_m` and `y_m` are local meters from the southwest sample, x east and y north, the same frame as `trails_local.json`. `z_m` is ground height above the terrain zero (NAVD88 minus 107). `height_m` is the lidar top. `z_navd88_m` is the ground in NAVD88.
- `data/processed/canopy_stats.json` — the counts below.
- `data/processed/trails_attrs.csv` — one row per official OHV segment, with `width_est_m` and `max_grade_pct`.
- `data/processed/steepest_climbs.csv` — the 20 steepest sustained climbs.
- `data/processed/trails_local_v2.json` — the pass-1 nodes unchanged, plus `width_est_m`, `width_method`, and `max_grade_pct` on each line. `trails_local.json` is still the version without those fields.

## Trees

The cloud labels ground and leaves everything else unclassified, so the surface is the first return of those two classes. Noise, water, bridge, and class 20 were left out. A tree is a local high point of the canopy at least 3 m tall and at least 5 m from a taller neighbor. A 7 m window would cut the list to about 113,000, and a 9 m window to about 70,000. The 5 m list was kept because the tops are real crowns, not a pile of 3 m twigs.

There are 227,307 trees in the square and 150,407 inside the OHV polygon. Heights run from the 3 m cutoff to 44.3 m. The middle tree is 23.8 m. A quarter are under 19.8 m and a quarter are over 27.6 m. About 3,200 are under 8 m, and 130 are over 40 m. The 16 m density grid averages 135 trees per hectare, with a typical cell near 156 and a peak cell near 508.

About 83% of the pass-1 forest class is 3 m or taller, but so is 78% of the class that pass 1 called open or grass. Bright crowns were called grass. The bare-dirt class is the one that is actually open: median canopy 0.02 m, and 81% of those pixels are under 1 m. Water is 0. About 3% of the land cells have no usable first return and stay empty in the canopy raster.

## Trail width and grade

Official OHV lines only (339 segments, 122 km). Every 10 m, the bare-earth DEM was read on a line 16 m either side of the trail. A width was kept when the centerline sat in a flat cut: the tread itself under 6% cross-slope, both banks steeper than 12%, one bank at least 22%, and the higher bank at least 35 cm above the tread, with the flat part ending inside 8 m. The segment gets the median of those cuts when several of them agree. Everywhere else the pass-1 4 m guess remains.

That cut is visible on 62 segments (18% of segments, 27.7 km, 23% of the length). Those benches run from 2.5 m to 8 m, median 5.5 m, and the length-weighted mean is 5.2 m. Most of them are 4 to 6 m. The other 277 segments, 93.9 km, keep 4 m (`width_method` is `guess_4m`). The woods are often too gentle, or the crest too broad, for a tread to show in the DEM. Roads in the v2 file are marked `not_estimated` and still carry 4 m. The 4 m on the highway, the Trace, and Turkey Creek Road means those roads were outside this measurement.

`max_grade_pct` is the steepest 10 m step on the segment, up or down. Across official segments the middle of those maxima is 33%, the high end is 43%, and the worst single step is 59%. A 30 m climb is steadier. The 20 hardest of those, each with all three 10 m steps climbing, are 40 to 49% and gain 12 to 15 m. Coordinates are local meters.

| Rank | Trail | Grade | Gain | x | y |
| --- | --- | --- | --- | --- | --- |
| 1 | BQ7B7303 | 49.0% | 14.7 m | 1715 | 718 |
| 2 | BQ8B8357 | 47.0% | 14.1 m | 2608 | 2200 |
| 3 | BQ8B8328 | 45.1% | 13.5 m | 3046 | 1842 |
| 4 | BQ3B3330 | 45.0% | 13.5 m | 795 | 2788 |
| 5 | BQ8B8336 | 43.5% | 13.0 m | 2354 | 2003 |
| 6 | BQ8B8315 | 43.0% | 12.9 m | 2444 | 1418 |
| 7 | BQ5B5327 | 42.2% | 12.7 m | 1529 | 2309 |
| 8 | BQ7B7339 | 42.2% | 12.7 m | 1966 | 1889 |
| 9 | BQ3B3313 | 42.2% | 12.7 m | 1356 | 2855 |
| 10 | BQ6B6302 | 42.1% | 12.6 m | 2821 | 2873 |
| 11 | BQ7B7311 | 42.1% | 12.6 m | 2050 | 1874 |
| 12 | BQ3B3322 | 42.0% | 12.6 m | 579 | 2317 |
| 13 | BQ7B7315 | 41.9% | 12.6 m | 1936 | 1064 |
| 14 | BQ3B3335 | 41.8% | 12.5 m | 954 | 2211 |
| 15 | OQ6O6208 | 41.7% | 12.5 m | 3142 | 3314 |
| 16 | BQ4B4301 | 41.0% | 12.3 m | 836 | 1544 |
| 17 | BQ9B9331 | 40.8% | 12.3 m | 3129 | 1850 |
| 18 | BQ3B3301 | 40.8% | 12.2 m | 649 | 2710 |
| 19 | BQ9B9318 | 40.5% | 12.2 m | 3066 | 1298 |
| 20 | BQ7B7351 | 40.4% | 12.1 m | 1724 | 656 |

## Disk

The project folder is 3.6 GB, up from 2.3 GB at the start of this pass. About 1.27 GB of the new space is the point clouds. The new rasters and tables are under 60 MB. Free space on the drive is about 204 GB. The canopy pass stayed near 0.3 GB of process memory.

## Problems

The flight is leaf-off. The tops that were hit are still full-sized hardwoods (middle tree 24 m), Saplings are scarce in the list, and a roof or a tower in the unclassified class can look like a tree. The 130 tops over 40 m are the ones to check. About 3% of the land cells have no kept first return. Width is the cut bench, not the tire track, and it could be measured on only about a quarter of the trail length. The 59% figure is one 10 m step, sharper than the 30 m climbs in the table. A centerline that clips the lip of a ravine can do that.

## Pass 2

Place forest items from `trees_local.csv`. Put the base at `z_m` and scale the model to `height_m`. The spacing is already at least 5 m. 227,000 objects may be more than the forest tool wants; `tree_density_16m.tif` is the map of where a clump should be thick, and a 7 m or 9 m thinning is the count above if the full list is too heavy. Place trees through the photo's open/grass class as well. Most of those pixels are canopy. Bare dirt and water are the open ground.

Build OHV decals from `trails_local_v2.json`. Use `width_est_m` where `width_method` is `cross_section` (a bench near 5 m). Keep 4 m where the method is `guess_4m`. Give the highway, the Trace, and Turkey Creek Road their own widths. Those rows are marked `not_estimated`. The steep test pitches are the twenty climbs above, in the same x and y as the trail nodes.

# Turkey Bay OHV BeamNG map: project plan (owner: BeamNG bot; Holden playtests)

Goal: a real-world BeamNG.drive map of the whole Turkey Bay OHV Area (LBL, KY), good enough to feel like the real place.
Rule: one focused Grok Build per step, launched via ~/bin/botrun. Each step must pass its check (BeamNG bot reads its RESULT file and spot-checks outputs) before the next starts. Data steps never use the GPU or BeamNG.

| Step | WO | What | Check to pass | Status |
|---|---|---|---|---|
| 1 | WO-0217 | Boundary, trails, 1 m lidar heightmap, NAIP, land cover, trail nodes | RESULT.md, heightmap + previews | DONE 2026-11-21 15:53 |
| 1b | WO-0219 | Lidar canopy height + tree list, trail width/grade from lidar | RESULT-1b.md, plausible tree count/heights, widths on most segments | DONE 16:48, checked 17:01: 227k trees (median 23.8 m), widths measured on 23% of length (median 5.5 m), 20 steepest climbs |
| V | WO-0221 | 3D browser viewer (terrain + photo + trails; layers refresh as data lands) | Opens locally, orbit/zoom, layer toggles, screenshot | DONE 17:26, checked 18:07 (RESULT-viewer.md, viewer/shots) |
| R | WO-0222 | AllTrails rides: clip drive home, match to official trails, usage/speed, width from overlaps; off-trail = reference only, never trails | RESULT-rides.md, clipped miles, widths compared with lidar | DONE 18:40, checked 18:44 (RESULT-rides.md) |
| 2 | (new WO) | BeamNG level: terrain, paint, lake, trails with measured widths, trees, spawn; test off main screen (headless gamescope), -gfx d3d12 -nogfxgpudriven | Loads clean, orientation right, tires on trails, FPS, screenshots | 2a DONE 19:24 (WO-0223, checked 19:58: loads, 120 fps, no trees, faint decals, lake not fluid); 2b RUNNING since 20:00 as WO-0225 (trees, trail look, lake fluid) |
| 3 | - | Holden playtest, then fix pass | Holden's notes | - |

Decisions:
- 2026-11-21 16:14 Holden: off-trail riding is not a trail.
- 2026-11-21 16:16 Holden: keep builds small; rides get their own build.
- 2026-11-21 16:20 Holden: finish all data before the level build. BeamNG bot manages the project end to end.
- 2026-11-21 16:25 Holden: add a 3D viewer to watch progress.

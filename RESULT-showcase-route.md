# Turkey Bay showcase loop

One loop on the mapped trail graph, 9.97 km, from `spawn_main_trail` (local 2247, 573) back to the same point. Longest off-trail link on the path is 5.0 m (endpoint snap, limit 12 m). About 0.22 km (2%) retraces an earlier edge. Cut-throughs were not used. Lake level is 354.5 ft (108.05 m NAVD88, world z 1.05).

Drive the yellow line on `review/out/showcase_route.jpg`. In the GE console, run `review/out/showcase_route.lua`. Clear it with `core_groundMarkers.setPath(nil)` (`review/out/showcase_route_clear.lua`).

| # | km | Stop | What the camera should catch |
|---|----|------|-------------------------------|
| 1 | 0.00 | Trailhead, lake nearby | Spawn on Main Trail pts 1-9 (spawn_main_trail), 5.1 m wide, the highest pass count in the usage table (92). Ground is world z 3.8 m, a few meters above the lake plane (1.1 m). Aim along the white arrow as the loop leaves. The bay is about 79 m off the trail, ground at world z 3.8 m and the lake plane at 1.1 m. Canopy is low, so the water should sit in frame. Pan toward the shore. |
| 2 | 1.90 | Climb 8357 (47%) | Trail 8357, 47% over the steepest 30 m, 9.5 m measured width, world z 55 m. Short crawl, wide enough to place the vehicle in frame. |
| 3 | 2.69 | Climb 6302 (42%) | Trail 6302, 42% over the steepest 30 m, 4.3 m measured width, world z 53 m. The trail's own max grade is about 59%, so expect a sharp lip. Keep speed down. The canopy opens (about 4 m). |
| 4 | 3.60 | Ponds | Main trail around the ponds, 5.0 m wide, world z 87 m. P2 (east, with the island) is the near water; P1 and P3 sit in the same bowl. Frame the near shore. Water surface is about 86–87 m world z. |
| 5 | 3.85 | Ridge view | High point on the main trail, world z 86 m, 5.1 m wide, open ground. Turn the camera across the horizon before dropping off the ridge. |
| 6 | 6.31 | Climb 3301 (41%), lake | Trail 3301, 41% over the steepest 30 m, 4.5 m measured width, world z 8 m. The trail's max grade stays near 42%, the least abrupt of the three. The lake is about 89 m off the trail (ground world z 8 m, water at 1.1 m). This is the cove shot. Pan off the climb toward the water. |
| 7 | 7.86 | Woods | Under the trees, canopy about 21 m over this 286 m stretch (chainage 7713–7999 m). A darker, enclosed shot. |
| 8 | 9.47 | Fast stretch | About 669 m of gentler trail (mean grade 8%, mean width 8.2 m, fairly straight). This is the flowing shot. Let the vehicle run and hold a steady hood view. Chainage 9181–9850 m. |

## Shaky sections

- 5.34–5.38 km: narrow, about 2.8 m.
- 2.66–2.68 km: grade reaches 48%.
- 6.29–6.31 km: grade reaches 42%.

Climb grades are the 30 m windows in `steepest_climbs.csv`. 8357 is 47% but 9.5 m wide. 6302 is 42% on a 4.3 m trail whose recorded max is about 59%. 3301 is 41% and its trail max stays near 42%. Widths under 3 m and short grade spikes are listed above.

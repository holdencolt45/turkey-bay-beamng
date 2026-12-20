# Pass 4 result

Shoreline, lake bed, and the ground-color fixes are in the live level. Code is `src/12_pass4_level.py`. The pass 3 copy is `backups/level-pass3/` (no `pass4.applied`). Headless 1920x1080, D-Series, d3d12, gamescope headless, Proton-GE Latest. Game exit 0. `mainLevel.lua` removed. `settings/settings.json`, `settings/imgui.ini`, and `settings/cloud/gameplay_stat.json` match the pre-launch snapshot. No BeamNG or gamescope process left. BeamNG was not already open, so no kdialog.

## What changed

Water plane at world z 1.052 m (354.5 ft; NAVD88 = world z + 107). Terrain object moved to z = -20 with maxHeight 112 so the bed can sit below the old floor. Land world z matches the pass 3 surface within 0.82 mm, including trail benches and the edge berm. 159,824 bank cells that pass 2a had flattened, and whose lidar is between the waterline and 1.65 m, were put back to lidar so the beach exists.

Shore band from the waterline up to the summer-pool scar (359 ft, world z 2.42 m): `tb_shore_gravel` (GRAVEL), `tb_clay` (DIRT; stock has no CLAY model), `tb_mud` (MUD). No trees below about 357 ft. 21 trees removed, 69,857 kept. `tb_packed_trail` stays 597,121 cells. Dirt only within about 10 m of a trail or forest road, or on a large bare scar. Lot bare buffer is 5 m. Roads are not widened from bare cover.

Grass uses East Coast USA `t_grass_02` detail, a green 2048 color tile, and low macro strength. Forest floor is a brown-orange leaf tile. Base ao/normal/roughness/height stay on the 2048 jungle maps the texture set requires. `minimap.jpg` is rebuilt from the layers, water, and roads (2048, north-up).

## Layer cells

| Layer | Before | After |
| --- | ---: | ---: |
| tb_forest_floor | 11,986,916 | 12,015,684 |
| tb_grass | 834,939 | 824,456 |
| tb_dirt | 131,236 | 31,467 |
| tb_gravel | 87,036 | 44,105 |
| tb_rock | 43 | 16 |
| tb_packed_trail | 597,121 | 597,121 |
| tb_sand | 154,592 | 60,026 |
| tb_mud | 2,948,583 | 3,021,073 |
| tb_asphalt | 36,750 | 36,750 |
| tb_shore_gravel | 0 | 113,328 |
| tb_clay | 0 | 33,190 |

Shore cells 282,393, of which 194,648 are below 357 ft.

## Water and the chart

USACE Nashville small-craft chart 7 (`data/raw/charts/TN7.pdf`, from kentuckylake.com). Charts 4A and 5 do not cover this square. Georeferenced from the printed graticule; the lidar shore matches the chart shore. The only charted depth here is the 335 ft contour, about 27 m offshore, 5.94 m below the 354.5 ft plane. The bay has no printed soundings. Open-bay median (40–200 m offshore, away from the channel) is 7.85 m and the channel median is 17.34 m. Both are a slope-from-shore plus the mile 41–44 sailing line. Only mile 44 is inside the map. Max depth 17.64 m. Those two depths are estimates, not chart soundings. The bed blends into the shore; carved cells are at least 0.08 m underwater.

## Test

| Place | Mean | Median | Max |
| --- | ---: | ---: | ---: |
| Spawn | 8.36 ms | 8.33 ms | 24.90 ms |
| Woods (3013, 1704) | 8.33 ms | 8.32 ms | 8.78 ms |
| Shore (931, 1867) | 8.33 ms | 8.33 ms | 8.76 ms |

Spawn terrain 3.73 m and woods terrain 40.40 m, same as pass 3. On the shore the wheels reported `GROUND shore 1=GRAVEL/RUBBER 2=GRAVEL/RUBBER 3=GRAVEL/RUBBER`. The truck drove 32.7 m along the band and stopped at terrain 1.62 m (water is 1.05 m): `SHORE drive ok`. An earlier facing sent it into the water; that run is not the one above. South wall still stops it: ray hit y=0.65, min y=3.87 from y=10, `EDGE stop ok`. No NO-MATERIAL line. No terrain-texture size errors on the final load (materials repacked after the color change).

Screenshots: `shots-pass4/pass4_shoreline.jpg`, `pass4_shore_ground.jpg`, `pass4_lake.jpg`, `pass4_grass.jpg`, `pass4_minimap.jpg`, `pass4_overview.jpg`. Grass close-up is green. Shore shot is gravel, with clay and mud beside it. Lake shot shows the shallow bottom through the water. The minimap file shows the lake on the west, brown woods, green clearings, and the trail net.

## Known issues

The pass-3 overview camera looks into the sun, so `pass4_overview.jpg` is washed out. The HUD circle still draws the minimap very dark; the jpg itself is the brighter map. Forest floor is brown-orange and reads darker under the trees; sunlit clay banks are redder. The channel and the open-bay depth past the 335 ft contour are estimates.

## Rollback

```
rsync -a --delete ~/Projects/beamng-turkey-bay/backups/level-pass3/ \
  ~/.local/share/Steam/steamapps/compatdata/284160/pfx/drive_c/users/steamuser/AppData/Local/BeamNG/BeamNG.drive/current/mods/unpacked/turkey_bay/
```

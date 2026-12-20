# Turkey Bay off-road AI traffic

Installed and tested 2026-11-22. AI traffic on turkey_bay is off-road only (stock and mods). The player can still spawn or swap to any vehicle. Navgraph, decal roads, routing, and info.json were not changed. Game exit 0. No BeamNG or gamescope process left.

## Files

Staged (source of the live copies):

- `addons/traffic/scripts/turkey_bay/modScript.lua`
- `addons/traffic/lua/ge/extensions/turkeyBay/traffic.lua`
- `addons/traffic/check_pool.py` (offline pool check; not copied into the game)

Live mod (`.../mods/unpacked/turkey_bay/`):

- `scripts/turkey_bay/modScript.lua` (new; the live mod had no modScript)
- `lua/ge/extensions/turkeyBay/traffic.lua`

Both live files match the staged copies. The extension is `turkeyBay_traffic`, unload mode manual, loaded once from modScript. It wraps `createTrafficGroup` and `createPoliceGroup` only while the level id is `turkey_bay`, and puts the original functions back on level end. `info.json` is unchanged: country "United States", `supportsTraffic` false. `backups/pre-traffic/` is empty because nothing was overwritten.

## Pool

Offline checker (`python3 addons/traffic/check_pool.py`, CHECK ok): 1011 car/truck configs, traffic pool 126, police pool 9, forbidden body styles 0 (no sedan, coupe, sports car, or hatchback).

By model: pickup 35, hopper 22, roamer 19, t4runnr 13, midtruck 12, atv 7, utv 7, autobello 3, rockbouncer 3, md_series 2, van 2, racetruck 1.

All 13 non-police T4Runner configs pass (40th, Bad_Guys, Limited, Nightshade, SR5, SR5MY2022, TRDPro, TRDPro2014, TRDPro2022, TRDProOff, TRDProOffEx, TRDProTow, TRDSport). Police pool: hopper/carabinieri, hopper/parkranger, hopper/sheriff, midtruck/4x4_police_petrol, pickup/d10_4wd_parkranger, roamer/police, roamer/sheriff, roamer/unmarked, t4runnr/Police.

In game the same counts appeared: `built traffic group: 5 vehicles from 126 off-road configs` and `built police group: 2 vehicles from 9 off-road configs`.

## Test (beamng.log)

Headless gamescope 1920x1080, d3d12, Proton-GE Latest, player D-Series. Temporary test extension removed after the run. Settings snapshot restored (`settings.json`, `imgui.ini`, `cloud/gameplay_stat.json`, `cloud/settings.json`).

- `off-road traffic pool active`
- `extension turkeyBay_traffic=true` / `level=turkey_bay player=pickup` / pool function `turkeyBay/traffic.lua:88`
- Normal traffic, count 5, bad=0: pickup/d15_roadsport_awd_M, roamer/sport_m, pickup/d25_longbed_4wd_A, pickup/d35_4WD_longbed_A, rockbouncer/rock_bouncer_n2o
- Simple Vehicles on, still 5 from 126, all off-road: pickup/d25_crew_4wd_M, roamer/v8_4wd_lxt, pickup/d15_ext_4wd_A, roamer/v8_4wd_lxt, hopper/xt4_A. Log: `simple vehicles on still off-road`
- Police spawn, police_n=2: hopper/carabinieri, t4runnr/Police, plus three civilian off-roaders. bad=0
- `replace player with bolide config 350` then `swap sports car ok jbeam=bolide` (held)
- Level switch: `startFreeroamByName gridmap_v2 -> true` then `stock traffic pool restored`
- Gridmap group of 8 from the stock function (`trafficUtils` line 58): midsize/LX_A, etk800/844_police_A, bastion/hotlap, vivace/ardente_190d_DCT, van/police, legran/base_i4_facelift_M, sunburst2/street_tuned, etkc/race_DCT
- Spawned gridmap AI (not off-road): etk800/854_190_M wagon, citybus/rambus bus, etkc/kc8_ttsport_heritage_M coupe, midsize/turboburger sedan, lansdale/38_SE_sport_AWD_late_A minivan. Log: `other level normal non-off-road models appeared`
- `RESULT ok`

## Frame time

Turkey Bay with 5 AI: 321 samples, median 8.37 ms (`FRAME place=turkey_bay_5ai`).

## Screenshot

`shots-traffic/traffic_trail.jpg` (also left in the user-folder `screenshots/`). Several off-road vehicles on a forest trail, Turkey Bay OHV HUD visible.

## Known issues

- The test line `original function restored=false` is a log quirk. `debug.getinfo` short_src truncates `trafficUtils` to `trafficUti`, so the string check missed. The stock function was restored: source line 58, group size 8, sedans and a bus spawned on gridmap.
- On this level the wrapper ignores Allow Mods and Simple Vehicles, by design. Simple Vehicles on still drew from the 126 full off-road configs.
- Traffic amount is capped at 6 on this level.
- The checker fails to parse a few prop and simple_traffic JSON files (flail, large_tire, roof_crush_tester, testroller, tsfb, and some simple_traffic pickups). They are not car/truck and are not in the pool.
- In the trail shot a couple of vehicles sit a little low. Navgraph and roads were not edited.

## Rollback

Delete the two live files:

- `mods/unpacked/turkey_bay/scripts/turkey_bay/modScript.lua`
- `mods/unpacked/turkey_bay/lua/ge/extensions/turkeyBay/traffic.lua`

`backups/pre-traffic/` has nothing to restore. Leave `info.json` as it is.

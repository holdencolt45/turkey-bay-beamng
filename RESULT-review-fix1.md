# WO-0250: Review hop left the truck moving in reverse

## Cause

`turkeyBay_review` placed with `veh:setPosRot` and `quatFromDir(desired_forward)`. BeamNG vehicle forward is local **-Y**, and stock teleports (`spawn.safeTeleport`) multiply the quaternion by `quat(0,0,1,0)` (180° around Z) before applying it. The review hop skipped that convention, so the nose pointed opposite the spot heading. `setPosRot` also did not run the stock reset path, so node velocity survived the hop. The HUD then showed ~20–29 mph in **R** (WO-0238 shots; reverse was pegged after each hop).

`hold_still` mashed foot brake + parking brake and scaled only the ref-node cluster; that was not enough and left leftover brake input.

## Change

Every placement (first spawn and each Ctrl hop) now:

1. Builds `quatFromDir` for the spot heading (clockwise from +Y).
2. Calls `spawn.safeTeleport(veh, pos, q, nil, nil, false, false, true)` so physics reset, velocity clears, and the 180° nose convention is applied (fallback: same 180° quat + `requestReset` / cluster zero).
3. Clears throttle/brake/steer/clutch, sets parking brake, shifts gear index 0 (neutral).

Probe now samples speed ~2 s after spot 1, after `nextSpot`, and after `prevSpot`, and fails if speed > 0.5 m/s or XY error > 12 m.

## Files

- `addons/review/lua/ge/extensions/turkeyBay/review.lua` (source)
- Live (same bytes):  
  `.../mods/unpacked/turkey_bay/lua/ge/extensions/turkeyBay/review.lua`
- Pre-change backup: `backups/pre-review-fix1-20261122-181424/lua/ge/extensions/turkeyBay/review.lua`  
  (also `backups/pre-review-fix1-20261122-181424/addons-review.lua`)
- Proof shots: `shots-review/review_spot1.jpg`, `shots-review/review_spot2.jpg`
- No terrain, lake, spawn, or public git commit.

## Undo

```bash
# Run from the project root.
BK=backups/pre-review-fix1-20261122-181424
LIVE="$HOME/.local/share/Steam/steamapps/compatdata/284160/pfx/drive_c/users/steamuser/AppData/Local/BeamNG/BeamNG.drive/current/mods/unpacked/turkey_bay"
cp -a "$BK/lua/ge/extensions/turkeyBay/review.lua" \
  "$LIVE/lua/ge/extensions/turkeyBay/review.lua"
cp -a "$BK/addons-review.lua" \
  addons/review/lua/ge/extensions/turkeyBay/review.lua
```

Reload Turkey Bay after restoring. `tb-review` with no list still disarms the spots file.

## Test proof

BeamNG was not running when the wait poll finished (no `BeamNG.drive.exe`). Headless: `tb-review fords --headless` at 18:15 CT. Exit 0. After exit: no BeamNG/gamescope processes, no BeamNG/gamescope desktop windows. Settings restored from `backups/pre-review-test-20261122-181555/`. Probe spots moved to `backups/review-spots-probe-20261122-181555.json`.

`beamng.log` (`turkeyBay_review`):

```
14.84907|I|GELua.turkeyBay_review.turkeyBay_review| mission /levels/turkey_bay/main.level.json
14.84944|I|GELua.turkeyBay_review.turkeyBay_review| armed list=fords spots=10 probe=true first=X096
17.19840|I|GELua.turkeyBay_review.turkeyBay_review| PLACE 1/10 name=X096 x=1469.40 y=2744.96 z=18.21 heading=271.3 via=terrain
19.19696|I|GELua.turkeyBay_review.turkeyBay_review| VEHICLE spot1 name=X096 x=1469.44 y=2744.99 z=17.94 target=1469.40,2744.96 dist=0.05 speed=0.002 nose=-0.999,0.025
19.19704|I|GELua.turkeyBay_review.turkeyBay_review| PROBE nextSpot ext=true
19.19793|I|GELua.turkeyBay_review.turkeyBay_review| PLACE 2/10 name=X138 x=1696.69 y=2025.34 z=11.59 heading=255.5 via=terrain
21.20029|I|GELua.turkeyBay_review.turkeyBay_review| VEHICLE spot2 name=X138 x=1696.65 y=2025.36 z=11.29 target=1696.69,2025.34 dist=0.04 speed=0.023 nose=-0.968,-0.251
21.20037|I|GELua.turkeyBay_review.turkeyBay_review| PROBE prevSpot ext=true
21.20122|I|GELua.turkeyBay_review.turkeyBay_review| PLACE 1/10 name=X096 x=1469.40 y=2744.96 z=18.21 heading=271.3 via=terrain
23.20098|I|GELua.turkeyBay_review.turkeyBay_review| VEHICLE spot1b name=X096 x=1469.44 y=2744.99 z=17.94 target=1469.40,2744.96 dist=0.05 speed=0.002 nose=-0.999,0.025
24.20100|I|GELua.turkeyBay_review.turkeyBay_review| RESULT review ok
```

All three samples: speed ≪ 0.5 m/s, dist ≤ 0.05 m. Nose at X096 matches heading 271.3° (−X). No `SPEED fail` lines. Shots show HUD **0 mph**, gear **N**, parking brake on (was ~29 / ~20 mph gear R before this fix).

# Turkey Bay review launcher

One command opens Turkey Bay on a review list. The truck starts at spot 1. Ctrl+Right and Ctrl+Left hop forward and back, and the spot name shows on screen. With no list armed, the extension does nothing and the level still starts at the main trail.

## What was built

The live mod loads `turkeyBay_review` from `scripts/turkey_bay_review/modScript.lua`. The extension reads `settings/turkey_bay_review_spots.json` in the BeamNG user folder. If that file is missing, or the level is not Turkey Bay, it does not teleport, does not show a message, and does not exit the game.

Each spot is `name`, `x`, `y`, `heading` (degrees clockwise from +Y), and `z` (ground + 0.6 m). On the level, live terrain height is used when it is within 40 m of the baked z. The player vehicle is placed with `setPosRot`. The on-screen line is the spot name, the index, and the two keys.

Actions `turkeyBay_review_next` and `turkeyBay_review_prev` are in `lua/ge/extensions/core/input/actions/turkey_bay_review.json` (category `gameplay`, context `tlua`). The mod input map binds them to `ctrl right` and `ctrl left`. The headless probe calls `extensions.turkeyBay_review.nextSpot()`, which is the same function the key runs.

`src/15_review_spots.py` writes the four lists from the pass-7 ford table, the pond outlines, and the pass-6 bluff and boulder tables. It reads `theTerrain.ter` and the road file for height and a road snap. It does not write the terrain or the lake. Ford order is X096, X138, X192, X214, X275, X321, X345, X421, X549, X591. Ponds are P1, P2, P3, each 12 m south of the outline, facing north. Bluffs are the 10 highest by `height_max_m`. Boulders are all 22 rows, including B001 (920.43, 4087.43) and B002 (3668.47, 1210.40). P2's viewpoint z is 82.97, below that pond's water surface near 86.6, because the point 12 m south sits in a low cell. The list was left as generated. Terrain and water were not edited.

`~/bin/tb-review` is a symlink to `bin/tb-review`. A list name copies that JSON into the user settings folder and, if BeamNG is not already open, runs `steam -applaunch 284160 -level turkey_bay`. If the game is already open it only arms the file and asks for a level reload. No list moves the spots file into `backups/` and does not launch. `--headless` is the off-screen proof path (gamescope headless, Proton-GE Latest, D-Series `pickup/d15_4wd_A.pc`). It adds `probe: true` only on the copied file, and the exit trap moves that copy aside so a later normal launch is not a probe.

`defaultSpawnPointName` in the live `info.json` is `spawn_main_trail` again. `spawn_ford_x549` is still in `spawnPoints`. `PlayerDropPoints/items.level.json` was not edited.

## Files

Project:

- `addons/review/lua/ge/extensions/turkeyBay/review.lua`
- `addons/review/lua/ge/extensions/core/input/actions/turkey_bay_review.json`
- `addons/review/settings/inputmaps/keyboard_turkey_bay_review.json`
- `addons/review/scripts/turkey_bay_review/modScript.lua`
- `src/15_review_spots.py`
- `review/fords.json`, `review/ponds.json`, `review/bluffs.json`, `review/boulders.json`
- `bin/tb-review` (symlink `~/bin/tb-review`)
- `README.md` section "Review spots"
- `LOCAL-AI.md`
- `shots-review/review_spot1.jpg`, `shots-review/review_spot2.jpg`

Live mod (new files, copied from `addons/review/`, same bytes):

- `.../mods/unpacked/turkey_bay/lua/ge/extensions/turkeyBay/review.lua`
- `.../mods/unpacked/turkey_bay/lua/ge/extensions/core/input/actions/turkey_bay_review.json`
- `.../mods/unpacked/turkey_bay/settings/inputmaps/keyboard_turkey_bay_review.json`
- `.../mods/unpacked/turkey_bay/scripts/turkey_bay_review/modScript.lua`

Live `levels/turkey_bay/info.json` default spawn only. The pre-change copy is `backups/pre-review-launcher-20261122-1631/info.json` (that copy still has default `spawn_ford_x549`). Traffic scripts were not touched. No git commit.

## How to use

```bash
python3 src/15_review_spots.py   # only after a later pass changes the source tables
tb-review fords
tb-review ponds
tb-review bluffs
tb-review boulders
tb-review                        # review mode off, game not launched
```

In the level: Ctrl+Right next spot, Ctrl+Left previous spot. The message names the spot.

## How to undo

Review mode is already off. The probe file is `backups/review-spots-probe-20261122-163836.json`, not in the user settings folder. `tb-review` with no list does the same move later.

To take the extension out of the live mod, move these four paths into `backups/` (do not delete them):

- `lua/ge/extensions/turkeyBay/review.lua`
- `lua/ge/extensions/core/input/actions/turkey_bay_review.json`
- `settings/inputmaps/keyboard_turkey_bay_review.json`
- `scripts/turkey_bay_review/modScript.lua`

Copying `backups/pre-review-launcher-20261122-1631/info.json` back over the live `info.json` returns the default spawn to `spawn_ford_x549`. The current file keeps both spawn points and uses `spawn_main_trail`.

## Proof

Command: `tb-review fords --headless` at 16:38 CT. Exit code 0. No BeamNG process was open beforehand, so none was closed. After exit, no `BeamNG.drive.exe` and no gamescope process remained. Desktop window titles did not include BeamNG or gamescope. Steam and the other open apps were left running.

`beamng.log` (user folder `current/beamng.log`):

```
3.64148|I|GELua.core_loadMapCmd.changeMap| starting in =levels/turkey_bay/
12.81975|I|GELua.levelLoading| Level loaded: /levels/turkey_bay/main.level.json
15.21759|I|GELua.turkeyBay_review.turkeyBay_review| mission /levels/turkey_bay/main.level.json
15.21783|I|GELua.turkeyBay_review.turkeyBay_review| armed list=fords spots=10 probe=true first=X096
15.21799|I|GELua.turkeyBay_review.turkeyBay_review| INPUT next=true prev=true control=ctrl right
16.98184|I|GELua.turkeyBay_review.turkeyBay_review| PLACE 1/10 name=X096 x=1469.40 y=2744.96 z=18.21 heading=271.3 via=terrain
19.58637|I|GELua.turkeyBay_review.turkeyBay_review| VEHICLE spot1 name=X096 x=1469.10 y=2744.94 z=17.99 target=1469.40,2744.96 dist=0.30
19.58647|I|GELua.turkeyBay_review.turkeyBay_review| PROBE nextSpot ext=true
19.58662|I|GELua.turkeyBay_review.turkeyBay_review| PLACE 2/10 name=X138 x=1696.69 y=2025.34 z=11.59 heading=255.5 via=terrain
22.18649|I|GELua.turkeyBay_review.turkeyBay_review| VEHICLE spot2 name=X138 x=1694.79 y=2024.81 z=11.17 target=1696.69,2025.34 dist=1.98
24.18804|I|GELua.turkeyBay_review.turkeyBay_review| RESULT review ok
```

X096 is about 1.8 km from `spawn_main_trail` (2246.7, 573.2) and from `spawn_ford_x549` (3440.1, 3482.7), so the position is the extension, not the default spawn. Both XY errors are under 12 m. The HUD in the shots still showed about 29 mph at X096 and about 20 mph at X138 (gear R) from the teleport; the logged positions stayed on the spots.

Screenshots, 1920×1080, also left in the BeamNG `screenshots/` folder:

- `shots-review/review_spot1.jpg` — D-Series D15 4WD (A) on the Turkey Bay OHV trail, message `X096 (1/10)`.
- `shots-review/review_spot2.jpg` — same truck after `nextSpot`, message `X138 (2/10)`.

Settings restored and `cmp` matched: `settings/settings.json`, `settings/imgui.ini`, `settings/game-settings.json`, `settings/cloud/settings.json`, `settings/cloud/gameplay_stat.json`. Snapshot: `backups/pre-review-test-20261122-163836/`.

The headless script looked for `BeamNG.drive.ini` one directory too low, so this run did not snapshot it. The launch created `AppData/Local/BeamNG/BeamNG.drive.ini` (birth 16:38:38, 102 bytes: version 0.40.6.0 and the install path). `bin/tb-review` now points at that real path for the next headless run. The game was not started again for that one-line change.

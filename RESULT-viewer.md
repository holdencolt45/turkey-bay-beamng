# Turkey Bay OHV, 3D viewer

Open it with one command from the project folder:

```
./viewer/serve.sh
```

That prints a URL, usually http://127.0.0.1:18780/, and serves the page on this machine only. It uses Python's http.server. It does not open a firewall port or install a service. Stop it with Ctrl-C. It was not left running.

Drag to orbit, right-drag to pan, wheel to zoom. The north arrow and the scale bar follow the camera. The vertical-scale slider runs from 1× to 4× true height. The surface toggle swaps the NAIP photo and the land-cover colors. Click a trail for its number, name, and attributes. Drive height puts the eye 1.5 m above the ground, just beside the drawn trail, looking along it. The slider, the wheel, and the arrow keys move along the trail. Escape leaves that view.

## Layers

`viewer/layers.json` was built 2026-11-21 from what is on disk now.

- Official OHV trails: 339, on. Orange ribbons about 7 m wide so the network stays visible from the overview.
- Paved roads: 8, on.
- OHV boundary: 7 parts, on. The campground is drawn blue.
- Lake water: on. A flat plane at 0.75 m above terrain zero (107.75 m NAVD88).
- Trees: 23,469 cones, off until toggled. One crown per 24 m cell, sized by height, from `data/processed/trees_local.csv` (227,307 rows before thinning).
- Trail widths: 62 measured cross-sections, off until toggled. Guessed 4 m widths are the gray ones on that same layer.
- Ride tracks: unavailable. `data/processed/rides_clipped.geojson` is not in the public tree.
- Off-trail reference: unavailable. No off-trail geojson in `data/processed` yet.

A missing layer stays in the list, grayed out, with the reason.

## Refresh

```
./viewer/refresh.sh
```

Runs under `nice -n 10` with the project `.venv`. It rebuilds `viewer/assets` and `viewer/layers.json` from `terrain/heightmap_u16.png`, the NAIP photo, the land-cover mask, the trail JSON, and whatever trees, rides, and off-trail files are in `data/processed`. An optional argument is the height samples on a side. The default is 1025, about 4 m. `./viewer/refresh.sh 2049` makes a finer mesh. It does not delete pass-1 or pass-1b outputs. three.js r170 is vendored at `viewer/vendor/three.module.js`. The page does not load a CDN.

## Screenshots

Headless Chromium loaded the page, ran the frame checks, clicked YQMYM04, and saved:

- `viewer/shots/overview.png` — the whole square, lake on the west, trail network, 1 km scale.
- `viewer/shots/trail.png` — YQMYM04 close-up with trees and measured widths, 50 m scale. The panel reads MAIN TRAIL FROM POINT 3 TO 4, TC3, native surface, 2.46 km, 5.5 m, 35.3% grade, USFS.
- `viewer/shots/drive.png` — drive height on that trail at 1.03 km of 2.46 km, trees on, 5 m scale.

The frame checks passed. The mesh spans 0–4095 m east and 0 to −4095 m north, the normals point up, the lake side is the low side, the north arrow points up the screen when the camera looks north, and the drive eye is 1.5 m above the ground.

## Problems

Rides and the off-trail layer have nothing to draw until those files land. Run `./viewer/refresh.sh` after they do. The default mesh is about 4 m, so the ground looks faceted from drive height. Trees are simple cones and are thinned hard. The trail drawing is a 7 m ribbon, wider than the measured tread, so the drive camera stands 6.5 m off its left side instead of inside the ribbon. A selected trail is drawn pale yellow. BeamNG was not opened.

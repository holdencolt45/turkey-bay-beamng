#!/usr/bin/env python3
"""Write Turkey Bay review spot lists.

Reads the pass-7 ford crossings, the pass-5 ponds, and the pass-6 bluff and
boulder tables. Ground height uses the same terrain decode as
src/14_pass7_level.py (read_ter / decode_world / z_at). World z is the
decoded height. The stored z is that height plus 0.6 m.

Heading is degrees clockwise from +Y (north): 0 faces +Y, 90 faces +X.

  python3 src/15_review_spots.py
"""

from __future__ import annotations

import csv
import json
import math
import struct
from pathlib import Path

from common import ROOT, beamng_level

import numpy as np

LEVEL = beamng_level()
OUT = ROOT / "review"

# Same constants as src/14_pass7_level.py.
SIZE = 4096
TERRAIN_POS_Z = -20.0
MAX_HEIGHT_OUT = 112.0
STEP_M = MAX_HEIGHT_OUT / 65536.0
LIFT = 0.6

FORD_IDS = (
    "X096",
    "X138",
    "X192",
    "X214",
    "X275",
    "X321",
    "X345",
    "X421",
    "X549",
    "X591",
)
X591_ROAD = "tb_main_00010"
HEADING_NOTE = "degrees clockwise from +Y; 0 faces +Y, 90 faces +X"


def read_height(path: Path) -> np.ndarray:
    """Height block of a version-9 .ter. Matches read_ter in 14_pass7_level.py."""
    data = path.read_bytes()
    version = data[0]
    size = struct.unpack_from("<I", data, 1)[0]
    if version != 9 or size != SIZE:
        raise SystemExit(f"ter header version={version} size={size} path={path}")
    count = SIZE * SIZE
    return np.frombuffer(data, np.uint16, count=count, offset=5).reshape(SIZE, SIZE).copy()


def decode_world(samples: np.ndarray) -> np.ndarray:
    return samples.astype(np.float32) * np.float32(STEP_M) + np.float32(TERRAIN_POS_Z)


def z_at(grid: np.ndarray, x: float, y: float) -> float:
    ix = min(SIZE - 1, max(0, int(round(x))))
    iy = min(SIZE - 1, max(0, int(round(y))))
    return float(grid[iy, ix])


def heading_of(dx: float, dy: float) -> float:
    return math.degrees(math.atan2(dx, dy)) % 360.0


def check_heading() -> None:
    samples = ((0.0, 0.0, 1.0), (90.0, 1.0, 0.0), (180.0, 0.0, -1.0), (270.0, -1.0, 0.0))
    for deg, dx, dy in samples:
        got = heading_of(dx, dy)
        if abs((got - deg + 180) % 360 - 180) > 0.01:
            raise SystemExit(f"heading {deg} -> {got}")
        rad = math.radians(got)
        if abs(math.sin(rad) - dx) > 1e-6 or abs(math.cos(rad) - dy) > 1e-6:
            raise SystemExit(f"forward {deg}")


def nearest_segment(nodes: list, x: float, y: float):
    best = None
    for i in range(len(nodes) - 1):
        ax, ay = float(nodes[i][0]), float(nodes[i][1])
        bx, by = float(nodes[i + 1][0]), float(nodes[i + 1][1])
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        if length2 <= 1e-8:
            t = 0.0
        else:
            t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / length2))
        px = ax + t * dx
        py = ay + t * dy
        dist2 = (px - x) ** 2 + (py - y) ** 2
        if best is None or dist2 < best[0]:
            best = (dist2, px, py, dx, dy)
    if best is None:
        raise SystemExit("road has no segment")
    return best


def load_roads(path: Path) -> dict[str, list]:
    roads = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        row = json.loads(line)
        if row.get("class") != "DecalRoad":
            continue
        nodes = row.get("nodes") or []
        if len(nodes) >= 2 and isinstance(nodes[0], list):
            roads[row["name"]] = nodes
    return roads


def closest_road(roads: dict[str, list], x: float, y: float, prefer: str | None):
    names = [prefer] if prefer and prefer in roads else []
    if not names:
        names = list(roads)
    best = None
    best_name = None
    for name in names:
        dist2, px, py, dx, dy = nearest_segment(roads[name], x, y)
        if best is None or dist2 < best[0]:
            best = (dist2, px, py, dx, dy)
            best_name = name
    if prefer and prefer in roads and best and best[0] > 40.0 ** 2:
        return closest_road(roads, x, y, None)
    return best_name, best


def spot(name: str, x: float, y: float, heading: float, ground: np.ndarray, **extra) -> dict:
    gz = z_at(ground, x, y)
    row = {
        "name": name,
        "x": round(x, 2),
        "y": round(y, 2),
        "heading": round(heading % 360.0, 1),
        "z": round(gz + LIFT, 2),
    }
    row.update(extra)
    return row


def write_list(name: str, spots: list[dict], note: str) -> None:
    doc = {
        "list": name,
        "heading_deg": HEADING_NOTE,
        "z": "ground + 0.6 m from the live terrain. The game recomputes it on load.",
        "note": note,
        "spots": spots,
    }
    path = OUT / f"{name}.json"
    path.write_text(json.dumps(doc, indent=2) + "\n")
    print(f"{name}: {len(spots)} -> {path}")


def polyline_mid(grid: list) -> tuple[float, float]:
    if len(grid) == 1:
        return float(grid[0][0]), float(grid[0][1])
    lengths = [0.0]
    for a, b in zip(grid, grid[1:]):
        lengths.append(lengths[-1] + math.hypot(float(b[0]) - float(a[0]), float(b[1]) - float(a[1])))
    half = lengths[-1] * 0.5
    for i in range(1, len(lengths)):
        if lengths[i] >= half:
            span = lengths[i] - lengths[i - 1] or 1.0
            t = (half - lengths[i - 1]) / span
            ax, ay = float(grid[i - 1][0]), float(grid[i - 1][1])
            bx, by = float(grid[i][0]), float(grid[i][1])
            return ax + (bx - ax) * t, ay + (by - ay) * t
    last = grid[-1]
    return float(last[0]), float(last[1])


def build_fords(ground: np.ndarray) -> list[dict]:
    rows = {}
    with (ROOT / "reference/diag-pass6/creek_crossings.csv").open(newline="") as f:
        for rec in csv.DictReader(f):
            rows[rec["id"]] = rec
    missing = [fid for fid in FORD_IDS if fid not in rows]
    if missing:
        raise SystemExit(f"missing fords {missing}")
    roads = load_roads(LEVEL / "main/MissionGroup/roads/items.level.json")
    spots = []
    for fid in FORD_IDS:
        rec = rows[fid]
        csv_x, csv_y = float(rec["grid_x"]), float(rec["grid_y"])
        prefer = X591_ROAD if fid == "X591" else rec["road_name"]
        road_name, best = closest_road(roads, csv_x, csv_y, prefer)
        dist2, px, py, dx, dy = best
        spots.append(
            spot(
                fid,
                px,
                py,
                heading_of(dx, dy),
                ground,
                road=road_name,
                csv_x=round(csv_x, 2),
                csv_y=round(csv_y, 2),
                snap_m=round(math.sqrt(dist2), 2),
            )
        )
        print(f"  {fid} road={road_name} snap={math.sqrt(dist2):.2f}m heading={spots[-1]['heading']}")
    return spots


def build_ponds(ground: np.ndarray) -> list[dict]:
    ponds = json.loads((ROOT / "reference/diag-pass5/ponds.json").read_text())
    spots = []
    for pond in ponds:
        name = pond["name"].split()[0]
        cx, _cy = pond["centroid_grid_xy"]
        _xmin, ymin, _xmax, _ymax = pond["bbox_grid"]
        # South of the outline, looking north across the water.
        spots.append(
            spot(
                name,
                float(cx),
                float(ymin) - 12.0,
                0.0,
                ground,
                label=pond["name"],
            )
        )
    return spots


def build_bluffs(ground: np.ndarray) -> list[dict]:
    doc = json.loads((ROOT / "reference/diag-pass6/ledges.geojson").read_text())
    bluffs = [f for f in doc["features"] if f["properties"].get("kind") == "bluff"]
    bluffs.sort(
        key=lambda f: (
            -float(f["properties"]["height_max_m"]),
            -float(f["properties"]["height_mean_m"]),
            f["properties"]["id"],
        )
    )
    spots = []
    for feat in bluffs[:10]:
        prop = feat["properties"]
        mx, my = polyline_mid(prop["grid_xy"])
        aspect = float(prop["aspect_deg"])
        rad = math.radians(aspect)
        # Stand 12 m upslope of the crest and look downhill.
        x = mx - math.sin(rad) * 12.0
        y = my - math.cos(rad) * 12.0
        spots.append(
            spot(
                prop["id"],
                x,
                y,
                aspect,
                ground,
                height_max_m=prop["height_max_m"],
                crest_x=round(mx, 2),
                crest_y=round(my, 2),
            )
        )
    return spots


def build_boulders(ground: np.ndarray) -> list[dict]:
    spots = []
    with (ROOT / "reference/diag-pass6/boulders.csv").open(newline="") as f:
        recs = list(csv.DictReader(f))
    recs.sort(key=lambda r: r["id"])
    for rec in recs:
        spots.append(
            spot(
                rec["id"],
                float(rec["grid_x"]),
                float(rec["grid_y"]),
                0.0,
                ground,
                height_m=float(rec["height_m"]),
            )
        )
    return spots


def main() -> None:
    check_heading()
    ground = decode_world(read_height(LEVEL / "theTerrain.ter"))
    print(f"spawn ground z={z_at(ground, 2246.679, 573.240):.2f}")
    OUT.mkdir(parents=True, exist_ok=True)
    write_list(
        "fords",
        build_fords(ground),
        "Pass 7 fords, on the road centerline, facing along the road.",
    )
    write_list(
        "ponds",
        build_ponds(ground),
        "12 m south of each pond outline, facing north.",
    )
    write_list(
        "bluffs",
        build_bluffs(ground),
        "Top 10 bluffs by height_max_m. 12 m upslope of the crest, facing downhill.",
    )
    write_list(
        "boulders",
        build_boulders(ground),
        "Pass 6 boulders, at the grid point, facing north.",
    )


if __name__ == "__main__":
    main()

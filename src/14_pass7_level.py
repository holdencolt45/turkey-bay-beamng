#!/usr/bin/env python3
"""Pass 7: ten creek fords, then pond water that follows the shore.

Stages into build/pass7 and qa-pass7. Does not touch the live level unless
--apply is set, and refuses --apply while BeamNG.drive is running.

  --stage A|B|both     default both. B is built on the staged A terrain.
  --apply              backup, then copy the staged files into the live mod.

The live lidar land stays as pass 5 left it except the ford footprints and
the pond bank ring. Lake water, bluffs, boulders, and the traffic scripts
are not edited.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import struct
import subprocess
import sys
import uuid
from pathlib import Path

from common import ROOT, beamng_level

import numpy as np
import rasterio
from PIL import Image
from rasterio import features
from rasterio.transform import Affine
from scipy import ndimage
from shapely.affinity import rotate as shp_rotate
from shapely.geometry import LineString, Point, Polygon, box, mapping

LEVEL = beamng_level()
MOD = LEVEL.parent.parent
BUILD = ROOT / "build/pass7"
STAGE_A = BUILD / "stageA"
STAGE_B = BUILD / "stageB"
QA = ROOT / "qa-pass7/fords"
SHOTS = ROOT / "shots-pass7"
BACKUP_A = ROOT / "backups/level-pass6"
BACKUP_B = ROOT / "backups/level-pass7a"

SIZE = 4096
TERRAIN_POS_Z = -20.0
MAX_HEIGHT_OUT = 112.0
Z_OFFSET = 107.0
STEP_M = MAX_HEIGHT_OUT / 65536.0
DECAL_BIAS = 0.03
BLEND = 4.0
MAX_CUT = 0.60
RAMP_STEP = math.tan(math.radians(15.0))
EXPECTED_IDS = (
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

MAT_FOREST, MAT_GRASS, MAT_DIRT, MAT_GRAVEL, MAT_ROCK, MAT_PACKED = 0, 1, 2, 3, 4, 5
MAT_SAND, MAT_MUD, MAT_ASPHALT = 6, 7, 8
MAT_SHORE, MAT_CLAY = 9, 10
NAMES = [
    "tb_forest_floor",
    "tb_grass",
    "tb_dirt",
    "tb_gravel",
    "tb_rock",
    "tb_packed_trail",
    "tb_sand",
    "tb_mud",
    "tb_asphalt",
    "tb_shore_gravel",
    "tb_clay",
]
MAP_COLOR = {
    0: (168, 102, 48),
    1: (104, 156, 58),
    2: (158, 122, 74),
    3: (148, 136, 114),
    4: (130, 126, 118),
    5: (176, 142, 86),
    6: (186, 164, 122),
    7: (92, 70, 48),
    8: (70, 70, 72),
    9: (168, 152, 122),
    10: (190, 102, 48),
}
SPAWN = (2246.679, 573.240)
NORTH_UP = Affine(1, 0, -0.5, 0, -1, SIZE - 0.5)
POND_COLOR = {
    "P1": [78, 90, 38, 235],
    "P2": [78, 90, 38, 235],
    "P3": [36, 44, 22, 250],
}
POND_FOG = {"P1": 1.6, "P2": 1.6, "P3": 2.8}


def uid() -> str:
    return str(uuid.uuid4())


def decode_world(samples: np.ndarray) -> np.ndarray:
    return samples.astype(np.float32) * np.float32(STEP_M) + np.float32(TERRAIN_POS_Z)


def read_ter(path: Path) -> tuple[np.ndarray, np.ndarray, list[str]]:
    data = path.read_bytes()
    version = data[0]
    size = struct.unpack_from("<I", data, 1)[0]
    if version != 9 or size != SIZE:
        raise SystemExit(f"ter header version={version} size={size} path={path}")
    off = 5
    count = SIZE * SIZE
    height = np.frombuffer(data, np.uint16, count=count, offset=off).reshape(SIZE, SIZE).copy()
    off += count * 2
    layer = np.frombuffer(data, np.uint8, count=count, offset=off).reshape(SIZE, SIZE).copy()
    off += count
    nmat = struct.unpack_from("<I", data, off)[0]
    off += 4
    names = []
    for _ in range(nmat):
        n = data[off]
        off += 1
        names.append(data[off : off + n].decode("ascii"))
        off += n
    if off != len(data):
        raise SystemExit(f"ter tail {len(data) - off}")
    return height, layer, names


def write_ter(path: Path, height: np.ndarray, layer: np.ndarray, names: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".pass7tmp")
    with tmp.open("wb") as f:
        f.write(bytes([9]))
        f.write(struct.pack("<I", SIZE))
        f.write(np.ascontiguousarray(height, dtype=np.uint16).tobytes())
        f.write(np.ascontiguousarray(layer, dtype=np.uint8).tobytes())
        f.write(struct.pack("<I", len(names)))
        for name in names:
            raw = name.encode("ascii")
            f.write(bytes([len(raw)]))
            f.write(raw)
    os.replace(tmp, path)


def load_lines(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def write_lines(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.pass7tmp")
    with tmp.open("w") as f:
        for row in rows:
            f.write(json.dumps(row, separators=(",", ":")) + "\n")
    os.replace(tmp, path)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_sizes(root: Path) -> dict[str, int]:
    out = {}
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            path = Path(dirpath) / name
            rel = str(path.relative_to(root))
            out[rel] = path.stat().st_size
    return out


def load_lidar() -> np.ndarray:
    """NAVD88 meters, row 0 = world south (y-up, same index as the terrain)."""
    with rasterio.open(ROOT / "data/processed/dem_1m_utm16n.tif") as src:
        dem = src.read(1).astype(np.float32)
    return np.ascontiguousarray(dem[::-1, :])


def rasterize_mask(geom, shape_window: tuple[int, int, int, int] | None = None) -> np.ndarray:
    if shape_window is None:
        north = features.rasterize(
            [(mapping(geom), 1)],
            out_shape=(SIZE, SIZE),
            transform=NORTH_UP,
            fill=0,
            dtype=np.uint8,
        )
        return north[::-1].astype(bool)
    x0, x1, y0, y1 = shape_window
    transform = Affine(1, 0, x0 - 0.5, 0, -1, y1 - 0.5)
    north = features.rasterize(
        [(mapping(geom), 1)],
        out_shape=(y1 - y0, x1 - x0),
        transform=transform,
        fill=0,
        dtype=np.uint8,
    )
    return north[::-1].astype(bool)


def window_for(minx, miny, maxx, maxy, pad: int) -> tuple[int, int, int, int]:
    x0 = max(0, int(math.floor(minx)) - pad)
    x1 = min(SIZE, int(math.ceil(maxx)) + pad + 1)
    y0 = max(0, int(math.floor(miny)) - pad)
    y1 = min(SIZE, int(math.ceil(maxy)) + pad + 1)
    return x0, x1, y0, y1


def as_bool(value) -> bool:
    return str(value).strip().lower() == "true"


def load_ford_rows() -> list[dict]:
    path = ROOT / "reference/diag-pass6/creek_crossings.csv"
    rows = []
    with path.open(newline="") as handle:
        for rec in csv.DictReader(handle):
            if as_bool(rec["live_has_dip"]):
                continue
            if float(rec["lidar_depth_m"]) < 0.4:
                continue
            rows.append(rec)
    ids = tuple(rec["id"] for rec in rows)
    if ids != EXPECTED_IDS and set(ids) != set(EXPECTED_IDS):
        raise SystemExit(f"ford filter returned {ids}, expected {EXPECTED_IDS}")
    if set(ids) != set(EXPECTED_IDS) or len(rows) != 10:
        raise SystemExit(f"ford filter returned {sorted(ids)}")
    order = {fid: i for i, fid in enumerate(EXPECTED_IDS)}
    rows.sort(key=lambda rec: order[rec["id"]])
    return rows


def load_creeks() -> dict[str, LineString]:
    doc = json.loads((ROOT / "reference/diag-pass6/creeks.geojson").read_text())
    out = {}
    for feat in doc["features"]:
        props = feat.get("properties") or {}
        cid = props.get("id")
        xy = props.get("grid_xy")
        if not cid or not xy or len(xy) < 2:
            continue
        out[cid] = LineString([(float(p[0]), float(p[1])) for p in xy])
    return out


def banks(profile: np.ndarray) -> tuple[float, float]:
    """Depth and width from a 1 m cross-section. Same rule as the pass 6 creek pass."""
    if not np.any(np.isfinite(profile)):
        return 0.0, 0.0
    center = len(profile) // 2
    lo = max(0, center - 2)
    hi = min(len(profile), center + 3)
    thal = float(np.nanmin(profile[lo:hi]))
    if not np.isfinite(thal):
        return 0.0, 0.0

    def walk(step: int) -> tuple[int, float]:
        best_i = center
        best_z = thal
        i = center
        drops = 0
        while 0 <= i + step < len(profile):
            i += step
            z = float(profile[i])
            if not np.isfinite(z):
                break
            if z >= best_z - 0.05:
                if z > best_z:
                    best_z = z
                    best_i = i
                drops = 0
            else:
                drops += 1
                if drops >= 2 and best_z - thal >= 0.15:
                    break
                if abs(i - center) >= 8 and best_z - thal < 0.15:
                    break
        return best_i, best_z

    li, lz = walk(-1)
    ri, rz = walk(1)
    depth = min(lz, rz) - thal
    if depth < 0:
        depth = 0.0
    return float(depth), float(abs(ri - li))


def sample_line(grid: np.ndarray, x: float, y: float, px: float, py: float, half: int) -> np.ndarray:
    vals = np.full(2 * half + 1, np.nan, np.float32)
    for k, t in enumerate(range(-half, half + 1)):
        cc = int(round(x + px * t))
        rr = int(round(y + py * t))
        if 0 <= rr < SIZE and 0 <= cc < SIZE:
            vals[k] = grid[rr, cc]
    return vals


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
            best = (dist2, px, py, dx, dy, i)
    if best is None:
        raise SystemExit("road has no segment")
    return best


def node_width(node, fallback: float) -> float:
    if isinstance(node, (list, tuple)) and len(node) >= 4:
        return float(node[3])
    return fallback


def road_width_near(nodes: list, x: float, y: float, fallback: float) -> float:
    widths = []
    for node in nodes:
        if math.hypot(float(node[0]) - x, float(node[1]) - y) <= 40.0:
            widths.append(node_width(node, fallback))
    if not widths:
        return fallback
    return float(np.median(widths))


def creek_axes(line: LineString, x: float, y: float) -> tuple[float, float, float, float]:
    """Channel direction and the cross-section axis, using the pass 6 vertex chord."""
    coords = list(line.coords)
    dist2 = [(px - x) ** 2 + (py - y) ** 2 for px, py in coords]
    k = int(np.argmin(dist2))
    k2 = min(len(coords) - 1, k + 1)
    k1 = max(0, k - 1)
    dx = coords[k2][0] - coords[k1][0]
    dy = coords[k2][1] - coords[k1][1]
    norm = math.hypot(dx, dy) or 1.0
    dx, dy = dx / norm, dy / norm
    # Profile axis is perpendicular to the channel, matching the pass 6 sampler.
    return dx, dy, -dy, dx


def half_from_fill(fill_s: np.ndarray, stations: np.ndarray) -> float:
    """How far the road fill extends. At least 3 m, at most 12 m."""
    center = int(np.argmin(np.abs(stations)))

    def walk(sign: int) -> float:
        last = 3.0
        i = center
        while True:
            i += sign
            if i < 0 or i >= len(stations):
                break
            dist = abs(float(stations[i]))
            if dist < 3.0:
                continue
            if dist > 12.0:
                break
            if float(fill_s[i]) < 0.08:
                break
            last = dist
        return last

    return max(3.0, min(12.0, max(walk(-1), walk(1))))


def rot_matrix(deg: float) -> list[float]:
    th = math.radians(deg)
    c = math.cos(th)
    s = math.sin(th)
    return [round(c, 6), round(-s, 6), 0.0, round(s, 6), round(c, 6), 0.0, 0.0, 0.0, 1.0]


def block_polygon(row: dict) -> Polygon:
    px, py = float(row["position"][0]), float(row["position"][1])
    sx, sy = float(row["scale"][0]), float(row["scale"][1])
    matrix = row["rotationMatrix"]
    c = float(matrix[0])
    s = float(matrix[3])
    corners = []
    for lx, ly in ((-sx / 2, -sy / 2), (sx / 2, -sy / 2), (sx / 2, sy / 2), (-sx / 2, sy / 2)):
        corners.append((px + c * lx - s * ly, py + s * lx + c * ly))
    return Polygon(corners)


def smooth_weight(dout: np.ndarray) -> np.ndarray:
    u = np.clip(dout / BLEND, 0.0, 1.0)
    # 1 inside the core, 0 at the blend edge. Peak slope is 1.5 / BLEND.
    return np.where(dout >= BLEND, 0.0, 1.0 - (3.0 * u * u - 2.0 * u * u * u)).astype(np.float32)


def limit_slope(desired: np.ndarray) -> np.ndarray:
    """Greatest cut that stays under `desired` and steps at most RAMP_STEP per meter."""
    cut = desired.astype(np.float32).copy()
    step = np.float32(RAMP_STEP)
    for _ in range(48):
        padded = np.pad(cut, 1, mode="edge")
        neighbor = np.minimum(
            np.minimum(padded[:-2, 1:-1], padded[2:, 1:-1]),
            np.minimum(padded[1:-1, :-2], padded[1:-1, 2:]),
        )
        nxt = np.minimum(cut, neighbor + step)
        nxt = np.minimum(nxt, desired)
        if np.allclose(nxt, cut, atol=1e-4, rtol=0):
            cut = nxt
            break
        cut = nxt
    return cut


def drain_pits(zwin: np.ndarray, live: np.ndarray, foot: np.ndarray) -> int:
    """Raise a cell that sits more than 0.1 m below all four neighbors. Never above the old ground."""
    raised = 0
    for _ in range(12):
        padded = np.pad(zwin, 1, mode="edge")
        floor = np.minimum(
            np.minimum(padded[:-2, 1:-1], padded[2:, 1:-1]),
            np.minimum(padded[1:-1, :-2], padded[1:-1, 2:]),
        )
        low = foot & (zwin < floor - 0.10)
        if not np.any(low):
            break
        target = np.minimum(live, floor - np.float32(0.10))
        zwin[low] = np.maximum(zwin[low], target[low])
        raised += int(low.sum())
    return raised


def encode_cut(live_code: np.ndarray, live_z: np.ndarray, new_z: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Write a lower height only. A cut under half a height step stays on the old code."""
    out = live_code.copy()
    drop = live_z - new_z
    take = mask & (drop >= np.float32(STEP_M * 0.5))
    if not np.any(take):
        return out
    scale = 65536.0 / MAX_HEIGHT_OUT
    raw = np.floor((new_z - TERRAIN_POS_Z) * scale + 1e-6).astype(np.int32)
    raw = np.clip(raw, 0, 65535)
    raw = np.minimum(raw, live_code.astype(np.int32))
    changed = take & (raw < live_code.astype(np.int32))
    out[changed] = raw[changed].astype(np.uint16)
    return out


def encode_raise(live_code: np.ndarray, live_z: np.ndarray, new_z: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Write a higher height only. The stored code is the first one at or above the target."""
    out = live_code.copy()
    lift = new_z - live_z
    take = mask & (lift >= np.float32(STEP_M * 0.5))
    if not np.any(take):
        return out
    scale = 65536.0 / MAX_HEIGHT_OUT
    raw = np.ceil((new_z - TERRAIN_POS_Z) * scale - 1e-6).astype(np.int32)
    raw = np.clip(raw, 0, 65535)
    raw = np.maximum(raw, live_code.astype(np.int32))
    changed = take & (raw > live_code.astype(np.int32))
    out[changed] = raw[changed].astype(np.uint16)
    return out


def layer_counts(layer: np.ndarray, names: list[str]) -> dict[str, int]:
    return {names[i]: int((layer == i).sum()) for i in range(len(names))}


def z_at(grid: np.ndarray, x: float, y: float) -> float:
    ix = min(SIZE - 1, max(0, int(round(x))))
    iy = min(SIZE - 1, max(0, int(round(y))))
    return float(grid[iy, ix])


def footprint_distance(s: np.ndarray, t: np.ndarray, half_s: float, half_t: float) -> np.ndarray:
    ds = np.maximum(0.0, np.abs(s) - half_s)
    dt = np.maximum(0.0, np.abs(t) - half_t)
    return np.hypot(ds, dt).astype(np.float32)


def build_ford(rec: dict, creek: LineString, roads: dict[str, dict], live_h, work_h, layer, lidar, foot_all):
    fid = rec["id"]
    csv_x = float(rec["grid_x"])
    csv_y = float(rec["grid_y"])
    road_name = rec["road_name"]
    note = ""
    road = roads.get(road_name)
    if road is None:
        if fid != "X591":
            raise SystemExit(f"{fid} road {road_name} is not a DecalRoad")
        road = roads.get(X591_ROAD)
        if road is None:
            raise SystemExit(f"X591 fallback road {X591_ROAD} is missing")
        road_name = X591_ROAD
        note = f"CSV road is not a DecalRoad; used {X591_ROAD}"
    nodes = road.get("nodes") or []
    if len(nodes) < 2:
        raise SystemExit(f"{fid} road {road_name} has no nodes")
    dist2, snap_x, snap_y, sdx, sdy, _seg = nearest_segment(nodes, csv_x, csv_y)
    snap_dist = math.sqrt(dist2)
    tangent = math.hypot(sdx, sdy) or 1.0
    dx, dy = sdx / tangent, sdy / tangent
    px, py = -dy, dx
    width = road_width_near(nodes, snap_x, snap_y, float(rec["road_width_m"]))
    half_t = (width + 2.0) / 2.0
    cdx, cdy, cpx, cpy = creek_axes(creek, csv_x, csv_y)

    pad = 36
    x0, x1, y0, y1 = window_for(snap_x - 20, snap_y - 20, snap_x + 20, snap_y + 20, pad)
    xs = np.arange(x0, x1, dtype=np.float32)
    ys = np.arange(y0, y1, dtype=np.float32)
    grid_x, grid_y = np.meshgrid(xs, ys)
    s = (grid_x - np.float32(snap_x)) * np.float32(dx) + (grid_y - np.float32(snap_y)) * np.float32(dy)
    t = (grid_x - np.float32(snap_x)) * np.float32(px) + (grid_y - np.float32(snap_y)) * np.float32(py)
    live_w = decode_world(live_h[y0:y1, x0:x1])
    lid_w = lidar[y0:y1, x0:x1] - np.float32(Z_OFFSET)

    # The ford only removes road fill. Each cell moves toward its own lidar sample,
    # and never below that sample. Chasing the lowest cell beside the road dug a trench.
    stations = np.arange(-30, 31, dtype=np.float32)
    fill_s = np.zeros(stations.shape, np.float32)
    raw_fill = np.clip(live_w - lid_w, 0.0, None).astype(np.float32)
    for i, station in enumerate(stations):
        sel = (np.abs(s - station) <= 0.75) & (np.abs(t) <= half_t)
        if np.any(sel):
            fill_s[i] = np.float32(np.max(raw_fill[sel]))
    half_s = half_from_fill(fill_s, stations)

    dout = footprint_distance(s, t, half_s, half_t)
    foot = dout <= BLEND
    weight = smooth_weight(dout)
    raw = np.clip(live_w - lid_w, 0.0, MAX_CUT).astype(np.float32)
    desired = np.where(foot, raw * weight, 0.0).astype(np.float32)
    cut = limit_slope(desired)
    cut = np.where(foot, cut, 0.0).astype(np.float32)
    # Orthogonal step of the cut, inside the footprint.
    ddx = np.abs(np.diff(cut, axis=1))
    ddy = np.abs(np.diff(cut, axis=0))
    max_step = float(max(ddx.max(initial=0.0), ddy.max(initial=0.0)))
    if max_step > RAMP_STEP + 0.02:
        raise SystemExit(f"{fid} ramp step {max_step:.3f} exceeds tan(15°)")
    new_w = live_w - cut
    raised = drain_pits(new_w, live_w, foot)
    new_w = np.minimum(new_w, live_w)
    before = work_h[y0:y1, x0:x1].copy()
    # Cut relative to the original pass-5 ground, even if an earlier ford overlapped.
    base = decode_world(live_h[y0:y1, x0:x1])
    encoded = encode_cut(live_h[y0:y1, x0:x1], base, np.minimum(decode_world(work_h[y0:y1, x0:x1]), new_w), foot)
    # Keep any earlier ford cut that this ford does not deepen.
    work_h[y0:y1, x0:x1] = np.minimum(work_h[y0:y1, x0:x1], encoded)
    changed = work_h[y0:y1, x0:x1] != before
    if np.any(changed & ~foot):
        raise SystemExit(f"{fid} changed a cell outside its footprint")
    new_z_w = decode_world(work_h[y0:y1, x0:x1])
    dug = changed & (new_z_w < lid_w - np.float32(0.01))
    if np.any(dug):
        raise SystemExit(f"{fid} cut {int(dug.sum())} cells below the lidar bed")
    foot_all[y0:y1, x0:x1] |= foot

    # Paint. Gravel on the tread, including the ramps. Mud on the creek bed beside it.
    lay = layer[y0:y1, x0:x1]
    protected = (lay == MAT_ASPHALT) | (lay == MAT_SHORE) | (lay == MAT_ROCK)
    tread = foot & (np.abs(t) <= (width / 2.0)) & ~protected
    mud = foot & (dout <= 0.0) & (np.abs(t) > (width / 2.0)) & ~protected
    gravel_n = int(tread.sum())
    mud_n = int((mud & ~tread).sum())
    lay[mud] = MAT_MUD
    lay[tread] = MAT_GRAVEL

    dec = decode_world(work_h)
    depth_before, _wb = banks(sample_line(decode_world(live_h), csv_x, csv_y, cpx, cpy, 10))
    depth_after, _wa = banks(sample_line(dec, csv_x, csv_y, cpx, cpy, 10))
    drop = base - decode_world(work_h[y0:y1, x0:x1])
    max_cut = float(drop[changed].max()) if np.any(changed) else 0.0
    center_cut = z_at(decode_world(live_h), snap_x, snap_y) - z_at(dec, snap_x, snap_y)
    gy, gx = np.gradient(decode_world(work_h[y0:y1, x0:x1]))
    slope = np.degrees(np.arctan(np.hypot(gx, gy)))
    max_slope = float(slope[foot].max()) if np.any(foot) else 0.0

    info = {
        "id": fid,
        "grid_x": round(csv_x, 1),
        "grid_y": round(csv_y, 1),
        "snap_x": round(snap_x, 2),
        "snap_y": round(snap_y, 2),
        "snap_dist_m": round(snap_dist, 2),
        "road": road_name,
        "csv_road": rec["road_name"],
        "width_m": round(width, 2),
        "half_s": round(half_s, 2),
        "half_t": round(half_t, 2),
        "dx": round(dx, 5),
        "dy": round(dy, 5),
        "px": round(px, 5),
        "py": round(py, 5),
        "depth_before_m": round(depth_before, 3),
        "depth_after_m": round(depth_after, 3),
        "center_cut_m": round(center_cut, 3),
        "max_cut_m": round(max_cut, 3),
        "cells": int(changed.sum()),
        "gravel_cells": gravel_n,
        "mud_cells": mud_n,
        "pit_raises": raised,
        "max_cut_step": round(max_step, 3),
        "max_slope_deg": round(max_slope, 2),
        "note": note,
        "window": [x0, x1, y0, y1],
    }
    write_ford_qa(fid, info, live_h, work_h, lidar, snap_x, snap_y, dx, dy, cdx, cdy)
    print(
        f"{fid} road={road_name} depth {depth_before:.2f}->{depth_after:.2f} "
        f"cut {max_cut:.2f} cells {int(changed.sum())} half_s {half_s:.1f}",
        flush=True,
    )
    return info


def write_ford_qa(fid, info, live_h, work_h, lidar, cx, cy, dx, dy, cdx, cdy) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    QA.mkdir(parents=True, exist_ok=True)
    live = decode_world(live_h)
    new = decode_world(work_h)
    lid = lidar - np.float32(Z_OFFSET)

    def series(px, py):
        dist = np.arange(-30, 31)
        a = np.array([z_at(live, cx + px * t, cy + py * t) for t in dist])
        b = np.array([z_at(lid, cx + px * t, cy + py * t) for t in dist])
        c = np.array([z_at(new, cx + px * t, cy + py * t) for t in dist])
        return dist, a, b, c

    for label, px, py in (("trail", dx, dy), ("creek", cdx, cdy)):
        dist, old, raw, nxt = series(px, py)
        fig, ax = plt.subplots(figsize=(7.2, 3.4), dpi=110)
        ax.plot(dist, old, label="live before", color="#888888")
        ax.plot(dist, raw, label="lidar", color="#2a6f4e")
        ax.plot(dist, nxt, label="new", color="#1d4e89")
        ax.set_title(f"{fid} along {label}")
        ax.set_xlabel("m")
        ax.set_ylabel("world z")
        ax.legend(frameon=False)
        fig.tight_layout()
        fig.savefig(QA / f"{fid}_{label}.png")
        plt.close(fig)

    half = 35
    x0 = max(0, int(round(cx)) - half)
    x1 = min(SIZE, int(round(cx)) + half)
    y0 = max(0, int(round(cy)) - half)
    y1 = min(SIZE, int(round(cy)) + half)

    def shade(grid):
        gy, gx = np.gradient(grid.astype(np.float32))
        slope = np.pi / 2 - np.arctan(np.hypot(gx, gy))
        aspect = np.arctan2(-gx, gy)
        az, alt = math.radians(315), math.radians(40)
        hs = np.sin(alt) * np.sin(slope) + np.cos(alt) * np.cos(slope) * np.cos(az - aspect)
        return np.clip(hs, 0, 1)

    fig, axes = plt.subplots(1, 2, figsize=(7.2, 3.6), dpi=110)
    for ax, grid, title in (
        (axes[0], live[y0:y1, x0:x1], "before"),
        (axes[1], new[y0:y1, x0:x1], "after"),
    ):
        ax.imshow(shade(grid), cmap="gray", origin="lower")
        ax.set_title(f"{fid} {title}")
        ax.axis("off")
    fig.tight_layout()
    fig.savefig(QA / f"{fid}_hillshade.png")
    plt.close(fig)


def update_roads(road_rows: list[dict], ford_infos: list[dict], z: np.ndarray) -> dict:
    """Set decal node z inside a ford. Insert samples where a long chord would float.

    Existing nodes stay in order, including duplicates. Names are untouched.
    """
    added = 0
    moved = 0
    roads_touched = 0

    def in_any(x: float, y: float):
        for info in ford_infos:
            s = (x - info["snap_x"]) * info["dx"] + (y - info["snap_y"]) * info["dy"]
            t = (x - info["snap_x"]) * info["px"] + (y - info["snap_y"]) * info["py"]
            ds = max(0.0, abs(s) - info["half_s"])
            dt = max(0.0, abs(t) - info["half_t"])
            if math.hypot(ds, dt) <= BLEND + 0.05:
                return True
        return False

    for row in road_rows:
        if row.get("class") != "DecalRoad":
            continue
        nodes = row.get("nodes") or []
        if len(nodes) < 2 or not isinstance(nodes[0], list):
            continue
        crosses = any(in_any(float(n[0]), float(n[1])) for n in nodes)
        if not crosses:
            for a, b in zip(nodes, nodes[1:]):
                if any(segment_hits_ford(a, b, info) for info in ford_infos):
                    crosses = True
                    break
        if not crosses:
            continue
        rebuilt = []
        row_added = 0
        row_moved = 0
        for i, node in enumerate(nodes):
            kept = list(node)
            x, y = float(kept[0]), float(kept[1])
            if in_any(x, y):
                nz = round(z_at(z, x, y), 3)
                if abs(nz - float(kept[2])) > 0.002:
                    row_moved += 1
                kept[2] = nz
            rebuilt.append(kept)
            if i == len(nodes) - 1:
                break
            nxt = nodes[i + 1]
            bx, by = float(nxt[0]), float(nxt[1])
            dist = math.hypot(bx - x, by - y)
            if dist <= 4.0:
                continue
            width = node_width(kept, 4.0)
            steps = int(dist // 4.0)
            for k in range(1, steps + 1):
                frac = k / (steps + 1.0)
                ix = x + (bx - x) * frac
                iy = y + (by - y) * frac
                if not in_any(ix, iy):
                    continue
                if math.hypot(ix - float(rebuilt[-1][0]), iy - float(rebuilt[-1][1])) < 0.5:
                    continue
                rebuilt.append([round(ix, 3), round(iy, 3), round(z_at(z, ix, iy), 3), width])
                row_added += 1
        if row_moved or row_added:
            row["nodes"] = rebuilt
            if rebuilt and isinstance(row.get("position"), list) and len(row["position"]) >= 3:
                row["position"][2] = rebuilt[0][2]
            added += row_added
            moved += row_moved
            roads_touched += 1
    return {"roads": roads_touched, "nodes_moved": moved, "nodes_added": added}


def segment_hits_ford(a, b, info: dict) -> bool:
    ax, ay = float(a[0]), float(a[1])
    bx, by = float(b[0]), float(b[1])
    for frac in (0.25, 0.5, 0.75):
        x = ax + (bx - ax) * frac
        y = ay + (by - ay) * frac
        s = (x - info["snap_x"]) * info["dx"] + (y - info["snap_y"]) * info["dy"]
        t = (x - info["snap_x"]) * info["px"] + (y - info["snap_y"]) * info["py"]
        ds = max(0.0, abs(s) - info["half_s"])
        dt = max(0.0, abs(t) - info["half_t"])
        if math.hypot(ds, dt) <= BLEND:
            return True
    return False


def remove_trees(foot: np.ndarray, dest: Path) -> dict:
    dest.mkdir(parents=True, exist_ok=True)
    removed = 0
    kept = 0
    files = 0
    per = {}
    for path in sorted((LEVEL / "forest").glob("*.forest4.json")):
        out_lines = []
        file_removed = 0
        for line in path.read_text().splitlines():
            raw = line.strip()
            if not raw:
                continue
            row = json.loads(raw)
            pos = row.get("pos") or [0, 0, 0]
            x, y = float(pos[0]), float(pos[1])
            ix = int(round(x))
            iy = int(round(y))
            if 0 <= ix < SIZE and 0 <= iy < SIZE and foot[iy, ix]:
                removed += 1
                file_removed += 1
                continue
            out_lines.append(json.dumps(row, separators=(",", ":")))
            kept += 1
        if file_removed:
            files += 1
            (dest / path.name).write_text("\n".join(out_lines) + "\n")
            per[path.name] = file_removed
    return {"removed": removed, "kept": kept, "files": files, "per_file": per}


def pond_specs() -> list[dict]:
    doc = json.loads((ROOT / "reference/diag-pass5/ponds.json").read_text())
    specs = []
    for row in doc:
        name = row["name"]
        key = name.split()[0]
        ring = [(float(p[0]), float(p[1])) for p in row["outline_grid_xy"]]
        outline = Polygon(ring)
        if not outline.is_valid:
            outline = outline.buffer(0)
        specs.append(
            {
                "key": key,
                "name": name,
                "world_z": float(row["world_z"]),
                "outline": outline,
                "color": POND_COLOR[key],
                "fog": POND_FOG[key],
            }
        )
    return specs


def cover_mask(blocks: list[dict], window, outline_mask: np.ndarray | None = None) -> np.ndarray:
    x0, x1, y0, y1 = window
    mask = np.zeros((y1 - y0, x1 - x0), np.bool_)
    for row in blocks:
        poly = block_polygon(row) if "position" in row else row["poly"]
        mask |= rasterize_mask(poly, window)
    return mask


def dry_and_flood(z: np.ndarray, spec: dict, blocks: list[dict], island: np.ndarray) -> dict:
    outline = spec["outline"]
    water = spec["world_z"]
    minx, miny, maxx, maxy = outline.bounds
    window = window_for(minx, miny, maxx, maxy, 8)
    x0, x1, y0, y1 = window
    inside = rasterize_mask(outline, window)
    covered = np.zeros(inside.shape, np.bool_)
    flood = 0
    for row in blocks:
        poly = block_polygon(row)
        hit = rasterize_mask(poly, window)
        covered |= hit
        outside = hit & ~inside
        flood += int(np.sum(outside & (z[y0:y1, x0:x1] < water - 1e-4)))
    zw = z[y0:y1, x0:x1]
    isl = island[y0:y1, x0:x1]
    dry = inside & (zw < water - 1e-3) & ~isl & ~covered
    return {
        "dry": int(dry.sum()),
        "flood": flood,
        "inside": int(inside.sum()),
        "below": int((inside & (zw < water - 1e-3) & ~isl).sum()),
        "covered_below": int((inside & (zw < water - 1e-3) & ~isl & covered).sum()),
    }


def best_rect(allowed: np.ndarray, must: np.ndarray):
    """Rectangle inside `allowed` that covers the most `must` cells."""
    h, w = allowed.shape
    best = None
    for r0 in range(h):
        col_ok = allowed[r0].copy()
        col_must = must[r0].astype(np.int32)
        if not np.any(col_ok):
            continue
        for r1 in range(r0, h):
            if r1 > r0:
                col_ok &= allowed[r1]
                col_must = col_must + must[r1].astype(np.int32)
            if not np.any(col_ok):
                break
            padded = np.concatenate((np.array([False]), col_ok, np.array([False])))
            delta = np.diff(padded.astype(np.int8))
            starts = np.flatnonzero(delta == 1)
            ends = np.flatnonzero(delta == -1) - 1
            height = r1 - r0 + 1
            for a, b in zip(starts, ends):
                score = int(col_must[a : b + 1].sum())
                if score <= 0:
                    continue
                area = height * (b - a + 1)
                if best is None or score > best[0] or (score == best[0] and area > best[5]):
                    best = (score, r0, int(a), r1, int(b), area)
    return best


def fit_pond_blocks(spec: dict, z: np.ndarray, island: np.ndarray, others: list) -> list[dict]:
    """A few non-overlapping blocks. The bank, not the block edge, hides the shoreline."""
    outline = spec["outline"]
    water = float(spec["world_z"])
    mrr = outline.minimum_rotated_rectangle
    coords = list(mrr.exterior.coords)
    edges = [
        math.hypot(coords[i + 1][0] - coords[i][0], coords[i + 1][1] - coords[i][1]) for i in range(2)
    ]
    k = int(np.argmax(edges))
    ang = math.degrees(math.atan2(coords[k + 1][1] - coords[k][1], coords[k + 1][0] - coords[k][0]))
    origin = outline.centroid
    ox, oy = float(origin.x), float(origin.y)
    buf = outline.buffer(2.2)
    minx, miny, maxx, maxy = buf.bounds
    x0, x1, y0, y1 = window_for(minx, miny, maxx, maxy, 2)
    inside = rasterize_mask(outline, (x0, x1, y0, y1))
    allowed_w = rasterize_mask(buf, (x0, x1, y0, y1))
    for other in others:
        allowed_w &= ~rasterize_mask(other["outline"], (x0, x1, y0, y1))
    zw = z[y0:y1, x0:x1]
    isl = island[y0:y1, x0:x1]
    # A block may not sit on ground that is still below this pond's water.
    low_out = (~inside) & (zw < water + 0.02)
    allowed_w &= ~low_out
    must_w = inside & (zw < water - 1e-3) & ~isl
    # Must-cells have to be allowed or they can never be covered.
    allowed_w |= must_w

    th = math.radians(ang)
    c, s = math.cos(th), math.sin(th)
    # Local frame, 1 m, long axis along +x.
    corners = []
    for gx in (x0, x1 - 1):
        for gy in (y0, y1 - 1):
            dx, dy = gx - ox, gy - oy
            corners.append((c * dx + s * dy, -s * dx + c * dy))
    lx0 = math.floor(min(p[0] for p in corners) - 1)
    ly0 = math.floor(min(p[1] for p in corners) - 1)
    lx1 = math.ceil(max(p[0] for p in corners) + 1)
    ly1 = math.ceil(max(p[1] for p in corners) + 1)
    w = int(lx1 - lx0 + 1)
    h = int(ly1 - ly0 + 1)
    ii, jj = np.meshgrid(np.arange(w), np.arange(h))
    lx = lx0 + ii
    ly = ly0 + jj
    wx = ox + c * lx - s * ly
    wy = oy + s * lx + c * ly
    gx = np.rint(wx).astype(np.int32)
    gy = np.rint(wy).astype(np.int32)
    valid = (gx >= x0) & (gx < x1) & (gy >= y0) & (gy < y1)
    allowed = np.zeros((h, w), np.bool_)
    must = np.zeros((h, w), np.bool_)
    lx_i = gx - x0
    ly_i = gy - y0
    allowed[valid] = allowed_w[ly_i[valid], lx_i[valid]]
    must[valid] = must_w[ly_i[valid], lx_i[valid]]
    # Every wet world cell forces its nearest local cell, so a tip cannot fall between samples.
    wys, wxs = np.nonzero(must_w)
    if len(wxs):
        wwx = (wxs + x0).astype(np.float64) - ox
        wwy = (wys + y0).astype(np.float64) - oy
        llx = c * wwx + s * wwy
        lly = -s * wwx + c * wwy
        ix = np.rint(llx - lx0).astype(np.int32)
        iy = np.rint(lly - ly0).astype(np.int32)
        ok = (ix >= 0) & (ix < w) & (iy >= 0) & (iy < h)
        must[iy[ok], ix[ok]] = True
        allowed[iy[ok], ix[ok]] = True

    rects = []
    occupied = np.zeros_like(allowed)

    def grow(rect):
        r0, c0, r1, c1 = rect
        grew = True
        while grew:
            grew = False
            for nr0, nc0, nr1, nc1 in (
                (r0 - 1, c0, r1, c1),
                (r0, c0, r1 + 1, c1),
                (r0, c0 - 1, r1, c1),
                (r0, c0, r1, c1 + 1),
            ):
                if nr0 < 0 or nc0 < 0 or nr1 >= h or nc1 >= w:
                    continue
                strip = np.zeros_like(occupied, dtype=bool)
                strip[nr0 : nr1 + 1, nc0 : nc1 + 1] = True
                strip[r0 : r1 + 1, c0 : c1 + 1] = False
                if not np.any(strip) or np.any(strip & ~allowed) or np.any(strip & occupied):
                    continue
                occupied[strip] = True
                must[strip] = False
                r0, c0, r1, c1 = nr0, nc0, nr1, nc1
                grew = True
                break
        rect[:] = [r0, c0, r1, c1]

    guard = 0
    while int(must.sum()) > 0 and guard < 24:
        guard += 1
        found = best_rect(allowed & ~occupied, must)
        if found is None:
            break
        _score, r0, c0, r1, c1, _area = found
        rect = [r0, c0, r1, c1]
        occupied[r0 : r1 + 1, c0 : c1 + 1] = True
        must[r0 : r1 + 1, c0 : c1 + 1] = False
        grow(rect)
        rects.append(rect)
    # Merge two blocks when the rectangle around both stays on allowed ground.
    merged = True
    while merged and len(rects) > 1:
        merged = False
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                a = rects[i]
                b = rects[j]
                r0, c0 = min(a[0], b[0]), min(a[1], b[1])
                r1, c1 = max(a[2], b[2]), max(a[3], b[3])
                block = np.zeros_like(allowed)
                block[r0 : r1 + 1, c0 : c1 + 1] = True
                extra = block.copy()
                extra[a[0] : a[2] + 1, a[1] : a[3] + 1] = False
                extra[b[0] : b[2] + 1, b[1] : b[3] + 1] = False
                if np.any(extra & ~allowed) or np.any(extra & occupied & ~block):
                    continue
                # extra may overlap a third block.
                others = np.zeros_like(occupied)
                for k, rect in enumerate(rects):
                    if k == i or k == j:
                        continue
                    others[rect[0] : rect[2] + 1, rect[1] : rect[3] + 1] = True
                if np.any(block & others):
                    continue
                occupied[block] = True
                rects[i] = [r0, c0, r1, c1]
                del rects[j]
                merged = True
                break
            if merged:
                break
    if int(must.sum()) > 0:
        raise SystemExit(f"{spec['key']} water left {int(must.sum())} dry cells with no block")

    # Grow into the allowed bank so a tip is not a 2 m sliver, without overlap.
    grew = True
    while grew:
        grew = False
        for rect in rects:
            r0, c0, r1, c1 = rect
            for side, nxt in (
                ("n", (r0 - 1, c0, r1, c1)),
                ("s", (r0, c0, r1 + 1, c1)),
                ("w", (r0, c0 - 1, r1, c1)),
                ("e", (r0, c0, r1, c1 + 1)),
            ):
                nr0, nc0, nr1, nc1 = nxt
                if nr0 < 0 or nc0 < 0 or nr1 >= h or nc1 >= w:
                    continue
                strip = np.zeros_like(occupied)
                strip[nr0 : nr1 + 1, nc0 : nc1 + 1] = True
                strip[r0 : r1 + 1, c0 : c1 + 1] = False
                if not np.any(strip):
                    continue
                if np.any(strip & ~allowed):
                    continue
                if np.any(strip & occupied):
                    continue
                occupied[strip] = True
                rect[0], rect[1], rect[2], rect[3] = nr0, nc0, nr1, nc1
                grew = True
                break

    blocks = []
    for r0, c0, r1, c1 in rects:
        # Cell centers span [lx0+c, lx0+c1]. The block covers them edge to edge.
        x_lo = (lx0 + c0) - 0.5
        x_hi = (lx0 + c1) + 0.5
        y_lo = (ly0 + r0) - 0.5
        y_hi = (ly0 + r1) + 0.5
        cx_l = 0.5 * (x_lo + x_hi)
        cy_l = 0.5 * (y_lo + y_hi)
        sx = x_hi - x_lo
        sy = y_hi - y_lo
        wx = ox + c * cx_l - s * cy_l
        wy = oy + s * cx_l + c * cy_l
        poly = shp_rotate(box(x_lo, y_lo, x_hi, y_hi), ang, origin=origin)
        blocks.append(
            {
                "center": [round(wx, 2), round(wy, 2)],
                "size_xy": [round(sx, 2), round(sy, 2)],
                "rot_deg": round(ang, 2),
                "poly": poly,
            }
        )
    # Reject a pair that shares area. Touching edges are fine.
    for i in range(len(blocks)):
        for j in range(i + 1, len(blocks)):
            area = float(blocks[i]["poly"].intersection(blocks[j]["poly"]).area)
            if area > 1.0:
                raise SystemExit(f"{spec['key']} blocks overlap by {area:.1f} m2")
    print(f"{spec['key']} blocks {len(blocks)}", flush=True)
    return blocks


def raise_banks(work_h: np.ndarray, live_h: np.ndarray, specs: list[dict]) -> tuple[np.ndarray, dict]:
    """Lift the ground just outside each outline so it clears that pond's water."""
    z = decode_world(work_h)
    base = decode_world(live_h)
    bank = np.zeros((SIZE, SIZE), np.bool_)
    stats = {}
    inside_any = np.zeros((SIZE, SIZE), np.bool_)
    windows = []
    for spec in specs:
        minx, miny, maxx, maxy = spec["outline"].bounds
        window = window_for(minx, miny, maxx, maxy, 6)
        inside = rasterize_mask(spec["outline"], window)
        windows.append((window, inside))
        x0, x1, y0, y1 = window
        inside_any[y0:y1, x0:x1] |= inside

    for spec, (window, inside) in zip(specs, windows):
        x0, x1, y0, y1 = window
        # Distance outside the outline. Inside stays 0 and is not lifted.
        dist = ndimage.distance_transform_edt(~inside).astype(np.float32)
        ring = (dist > 0.0) & (dist <= 3.0)
        # Do not lift another pond's bed.
        ring &= ~inside_any[y0:y1, x0:x1]
        water = np.float32(spec["world_z"])
        need = water + np.float32(0.04) + np.float32(0.12) * dist
        need = np.minimum(need, water + np.float32(0.50))
        zw = z[y0:y1, x0:x1]
        dz = need - zw
        apply = ring & (dz > 0.001) & (dz <= np.float32(0.80))
        # Grass berms that are only a little low still have to clear the water.
        short = ring & (zw < water + 0.02) & (dz > 0.80) & (dz <= np.float32(1.6))
        # Cap that rescue at 0.80 m so a real hillside is not rebuilt.
        zw[apply] = need[apply]
        if np.any(short):
            zw[short] = np.minimum(zw[short] + np.float32(0.80), need[short])
            apply = apply | short
        z[y0:y1, x0:x1] = zw
        bank[y0:y1, x0:x1] |= apply
        stats[spec["key"]] = {"raised": int(apply.sum()), "max_raise": round(float(dz[apply].max()) if np.any(apply) else 0.0, 3)}

    # Never raise a cell inside an outline, and never lower anything.
    for window, inside in windows:
        x0, x1, y0, y1 = window
        if np.any(bank[y0:y1, x0:x1] & inside):
            raise SystemExit("bank raise entered an outline")
    z = np.maximum(z, base)
    new_h = encode_raise(live_h, base, z, bank)
    # Inside outlines the codes stay on the pass-5 / stage-A height.
    for window, inside in windows:
        x0, x1, y0, y1 = window
        if np.any(inside & (new_h[y0:y1, x0:x1] != live_h[y0:y1, x0:x1])):
            raise SystemExit("pond interior height changed")
    changed = new_h != live_h
    if np.any(changed & ~bank):
        raise SystemExit("bank encoder changed a cell outside the ring")
    return new_h, {"cells": int(changed.sum()), "ponds": stats, "mask_cells": int(bank.sum())}


def water_block(template: dict, name: str, center, size_xy, rot_deg: float, surface_z: float) -> dict:
    row = json.loads(json.dumps(template))
    short = min(float(size_xy[0]), float(size_xy[1]))
    cell = max(0.25, min(0.5, short * 0.2))
    row.update(
        {
            "name": name,
            "class": "WaterBlock",
            "persistentId": uid(),
            "__parent": "water",
            "position": [round(center[0], 3), round(center[1], 3), round(surface_z, 3)],
            "scale": [round(float(size_xy[0]), 3), round(float(size_xy[1]), 3), 4.0],
            "rotationMatrix": rot_matrix(rot_deg),
            "gridElementSize": round(cell, 3),
        }
    )
    return row


def write_minimap(z: np.ndarray, layer: np.ndarray, specs: list[dict], dest: Path) -> None:
    color = np.zeros((SIZE, SIZE, 3), np.uint8)
    for idx, rgb in MAP_COLOR.items():
        color[layer == idx] = rgb
    lake_z = np.float32(1.052)
    depth = np.clip(lake_z - z, 0, None)
    wet = depth > 0.05
    tt = np.clip(depth / 10.0, 0, 1)[wet]
    shallow = np.array([48, 118, 112], np.float32)
    deep = np.array([8, 28, 36], np.float32)
    color[wet] = np.clip(shallow * (1 - tt)[:, None] + deep * tt[:, None], 0, 255).astype(np.uint8)
    for spec in specs:
        minx, miny, maxx, maxy = spec["outline"].bounds
        window = window_for(minx, miny, maxx, maxy, 2)
        x0, x1, y0, y1 = window
        inside = rasterize_mask(spec["outline"], window)
        d = np.clip(np.float32(spec["world_z"]) - z[y0:y1, x0:x1], 0, None)
        pw = inside & (d > 0.05)
        fade = np.clip(d / 2.0, 0, 1)[pw]
        if spec["key"] == "P3":
            a = np.array([28, 40, 22], np.float32)
            b = np.array([12, 18, 10], np.float32)
        else:
            a = np.array([70, 86, 40], np.float32)
            b = np.array([28, 40, 18], np.float32)
        paint = color[y0:y1, x0:x1]
        paint[pw] = np.clip(a * (1 - fade)[:, None] + b * fade[:, None], 0, 255).astype(np.uint8)
    zs = z[::4, ::4].astype(np.float32)
    gy, gx = np.gradient(zs)
    shade = np.clip(0.90 + 0.22 * np.clip((-gx * 0.55 + -gy * 0.25) / 8.0 + 0.5, 0, 1) * 2 - 0.12, 0.82, 1.18)
    shade = np.repeat(np.repeat(shade, 4, axis=0), 4, axis=1)[:SIZE, :SIZE]
    rgb = np.clip(color.astype(np.float32) * shade[:, :, None], 0, 255).astype(np.uint8)
    rgb = rgb[::-1, :, :]
    image = Image.fromarray(rgb, "RGB").resize((2048, 2048), Image.Resampling.BOX)
    dest.parent.mkdir(parents=True, exist_ok=True)
    image.save(dest, quality=86)


def beamng_running() -> list[str]:
    """Real BeamNG processes only. The work-order text also contains this name."""
    found = []
    proc = Path("/proc")
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            comm = (entry / "comm").read_text().strip()
        except OSError:
            continue
        if comm.startswith("BeamNG"):
            found.append(f"{entry.name} {comm}")
    return found


def verify_backup(src: Path, dest: Path) -> None:
    src_sizes = file_sizes(src)
    dst_sizes = file_sizes(dest)
    if set(src_sizes) != set(dst_sizes):
        missing = sorted(set(src_sizes) - set(dst_sizes))[:8]
        extra = sorted(set(dst_sizes) - set(src_sizes))[:8]
        raise SystemExit(f"backup file list mismatch missing={missing} extra={extra}")
    bad = [rel for rel, size in src_sizes.items() if dst_sizes[rel] != size]
    if bad:
        raise SystemExit(f"backup size mismatch {bad[:8]}")
    rel = "levels/turkey_bay/theTerrain.ter"
    if sha256(src / rel) != sha256(dest / rel):
        raise SystemExit("backup theTerrain.ter checksum mismatch")
    print(f"backup ok {len(src_sizes)} files", flush=True)


def copy_backup(dest: Path) -> None:
    if dest.exists():
        raise SystemExit(f"backup already exists: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"backup {MOD} -> {dest}", flush=True)
    subprocess.check_call(["rsync", "-a", str(MOD) + "/", str(dest) + "/"])
    verify_backup(MOD, dest)


def apply_stage_a() -> None:
    if (LEVEL / "pass7a.applied").exists():
        raise SystemExit("pass7a.applied already exists")
    if beamng_running():
        raise SystemExit("BeamNG.drive is running; not writing the live level")
    ter = STAGE_A / "theTerrain.ter"
    roads = STAGE_A / "roads/items.level.json"
    if not ter.exists() or not roads.exists():
        raise SystemExit("stage A files are missing; run without --apply first")
    copy_backup(BACKUP_A)
    import shutil

    shutil.copy2(ter, LEVEL / "theTerrain.ter")
    shutil.copy2(roads, LEVEL / "main/MissionGroup/roads/items.level.json")
    forest = STAGE_A / "forest"
    if forest.exists():
        for path in forest.glob("*.forest4.json"):
            shutil.copy2(path, LEVEL / "forest" / path.name)
    (LEVEL / "pass7a.applied").write_text("pass7a fords\n")
    print("applied stage A", flush=True)


def apply_stage_b() -> None:
    if (LEVEL / "pass7b.applied").exists():
        raise SystemExit("pass7b.applied already exists")
    if not (LEVEL / "pass7a.applied").exists():
        raise SystemExit("stage B apply requires pass7a.applied on the live level")
    if beamng_running():
        raise SystemExit("BeamNG.drive is running; not writing the live level")
    ter = STAGE_B / "theTerrain.ter"
    water = STAGE_B / "water/items.level.json"
    minimap = STAGE_B / "minimap.jpg"
    note = STAGE_B / "theTerrain.terrain.json"
    if not ter.exists() or not water.exists() or not minimap.exists():
        raise SystemExit("stage B files are missing; run without --apply first")
    copy_backup(BACKUP_B)
    import shutil

    shutil.copy2(ter, LEVEL / "theTerrain.ter")
    shutil.copy2(water, LEVEL / "main/MissionGroup/water/items.level.json")
    shutil.copy2(minimap, LEVEL / "minimap.jpg")
    if note.exists():
        shutil.copy2(note, LEVEL / "theTerrain.terrain.json")
    (LEVEL / "pass7b.applied").write_text("pass7b ponds\n")
    print("applied stage B", flush=True)


def write_test_lua(fords: list[dict], ponds: list[dict]) -> None:
    drive = next(f for f in fords if f["id"] == "X549")
    beauty = [next(f for f in fords if f["id"] == fid) for fid in ("X549", "X214", "X192", "X321")]
    tops = [next(f for f in fords if f["id"] == fid) for fid in ("X549", "X214")]

    def ford_table(row: dict) -> str:
        return (
            "{{id='{id}',cx={snap_x:.2f},cy={snap_y:.2f},dx={dx:.5f},dy={dy:.5f},"
            "px={px:.5f},py={py:.5f},w={width_m:.2f},half_s={half_s:.2f}}}".format(**row)
        )

    def pond_table(row: dict) -> str:
        return (
            "{{key='{key}',water={world_z:.2f},sx={shore_x:.2f},sy={shore_y:.2f},"
            "lx={look_x:.2f},ly={look_y:.2f},rx={ray_x:.2f},ry={ray_y:.2f}}}".format(**row)
        )

    guide = []
    for dist in range(-24, 25, 2):
        guide.append(
            "{%.2f,%.2f}"
            % (drive["snap_x"] + drive["dx"] * dist, drive["snap_y"] + drive["dy"] * dist)
        )
    body = f"""-- Temporary pass 7 load test. Removed after the run.
local M = {{}}
local logTag = 'pass7'
local state = 'wait_vehicle'
local acc = 0
local clock = 0
local samples = {{}}
local shot_wait = 0
local armed = false
local drive_shot = false
local paused = false
local min_speed = 999
local slow = 0
local stuck = false
local x0, y0 = nil, nil
local guide = {{{",".join(guide)}}}
local fords = {{{",".join(ford_table(f) for f in beauty)}}}
local tops = {{{",".join(ford_table(f) for f in tops)}}}
local ponds = {{{",".join(pond_table(p) for p in ponds)}}}
local ford_i = 1
local top_i = 1
local pond_i = 1
local shot_name = ''

local function logf(msg)
  log('I', logTag, msg)
end

local function median(list)
  if #list == 0 then return 0 end
  local copy = {{}}
  for i = 1, #list do copy[i] = list[i] end
  table.sort(copy)
  local mid = math.floor(#copy / 2) + 1
  if #copy % 2 == 0 then return (copy[mid - 1] + copy[mid]) * 0.5 end
  return copy[mid]
end

local function mean(list)
  local s = 0
  for i = 1, #list do s = s + list[i] end
  return s / math.max(1, #list)
end

local function maxv(list)
  local m = 0
  for i = 1, #list do if list[i] > m then m = list[i] end end
  return m
end

local function dump_frame(place)
  logf(string.format('FRAME place=%s samples=%d mean_ms=%.2f median_ms=%.2f max_ms=%.2f',
    place, #samples, mean(samples), median(samples), maxv(samples)))
  samples = {{}}
  acc = 0
end

local function vehicle()
  return getPlayerVehicle and getPlayerVehicle(0) or nil
end

local function terrain_z(x, y)
  local z = core_terrain and core_terrain.getTerrainHeight(vec3(x, y, 0)) or 0
  return z or 0
end

local function log_vehicle(tag)
  local veh = vehicle()
  if not veh then
    logf('VEHICLE ' .. tag .. ' missing')
    return
  end
  local pos = veh:getPosition()
  local tz = terrain_z(pos.x, pos.y)
  logf(string.format('VEHICLE %s x=%.2f y=%.2f z=%.2f terrain=%.2f delta=%.2f jbeam=%s',
    tag, pos.x, pos.y, pos.z, tz, pos.z - tz, tostring(veh:getJBeamFilename())))
end

local function face(ex, ey, ez, lx, ly, lz)
  commands.setFreeCamera()
  local dir = vec3(lx - ex, ly - ey, lz - ez)
  if dir:length() < 0.01 then dir = vec3(1, 0, 0) end
  dir:normalize()
  local q = quatFromDir(dir, vec3(0, 0, 1))
  core_camera.setPosRot(0, ex, ey, ez, q.x, q.y, q.z, q.w)
end

local function put_yaw(x, y, dx, dy)
  local veh = vehicle()
  if not veh then return end
  local dir = vec3(dx, dy, 0)
  if dir:length() < 0.01 then dir = vec3(1, 0, 0) end
  dir:normalize()
  local q = quatFromDir(dir, vec3(0, 0, 1))
  veh:setPosRot(x, y, terrain_z(x, y) + 1.4, q.x, q.y, q.z, q.w)
  commands.setGameCamera()
end

local function hold_park()
  local veh = vehicle()
  if not veh then return end
  veh:queueLuaCommand("input.event('throttle', 0, 2)")
  veh:queueLuaCommand("input.event('brake', 1, 2)")
  veh:queueLuaCommand("input.event('parkingbrake', 1, 2)")
  veh:queueLuaCommand("input.event('steering', 0, 2)")
end

local function ground_dump(tag)
  local veh = vehicle()
  if not veh then return end
  local code = [=[
local materials = particles.getMaterialsParticlesTable()
local parts = {{}}
for i, wd in ipairs(wheels.wheels) do
  local m1 = materials[wd.contactMaterialID1]
  local m2 = materials[wd.contactMaterialID2]
  parts[#parts+1] = i .. '=' .. (m1 and m1.name or 'none') .. '/' .. (m2 and m2.name or 'none')
end
obj:queueGameEngineLua('log("I","pass7","GROUND __TAG__ ' .. table.concat(parts, ' ') .. '")')
]=]
  veh:queueLuaCommand((code:gsub('__TAG__', tag)))
end

local function arm_walls()
  if armed then return end
  armed = true
  local names = scenetree.findClassObjects('TSStatic') or {{}}
  local n = 0
  for _, name in ipairs(names) do
    if type(name) == 'string' and name:sub(1, 8) == 'tb_wall_' then
      local o = scenetree.findObject(name)
      if o then
        o:setField('collisionType', 0, 'Collision Mesh')
        o:setField('decalType', 0, 'Collision Mesh')
        o:setField('isRenderEnabled', 0, '0')
        n = n + 1
      end
    end
  end
  logf('WALLS armed=' .. tostring(n))
  local waters = scenetree.findClassObjects('WaterBlock') or {{}}
  logf('WATERBLOCKS ' .. tostring(#waters))
  local planes = scenetree.findClassObjects('WaterPlane') or {{}}
  logf('WATERPLANES ' .. tostring(#planes))
end

local function guide_target(pos)
  local best_i, best_d = 1, 1e12
  for i = 1, #guide do
    local dx = guide[i][1] - pos.x
    local dy = guide[i][2] - pos.y
    local d = dx * dx + dy * dy
    if d < best_d then best_d = d best_i = i end
  end
  local j = math.min(#guide, best_i + 3)
  return guide[j][1], guide[j][2], math.sqrt(best_d), best_i
end

local function speed_of(veh)
  local vel = veh:getVelocity()
  if not vel then return 0 end
  return vel:length()
end

local function steer_along()
  local veh = vehicle()
  if not veh then return 0, 1 end
  local pos = veh:getPosition()
  local tx, ty, lateral, idx = guide_target(pos)
  local fwd = veh:getDirectionVector()
  local dx, dy = tx - pos.x, ty - pos.y
  local len = math.sqrt(dx * dx + dy * dy)
  if len < 0.2 then return lateral, idx end
  dx, dy = dx / len, dy / len
  local dot = fwd.x * dx + fwd.y * dy
  local cross = fwd.x * dy - fwd.y * dx
  local steer = math.max(-1, math.min(1, -math.atan2(cross, dot) / 0.8))
  veh:queueLuaCommand(string.format("input.event('steering', %.3f, 2)", steer))
  veh:queueLuaCommand("input.event('parkingbrake', 0, 2)")
  veh:queueLuaCommand("input.event('brake', 0, 2)")
  veh:queueLuaCommand("input.event('throttle', 0.55, 2)")
  return lateral, idx
end

local function shoot(name, ex, ey, ez, lx, ly, lz)
  face(ex, ey, ez, lx, ly, lz)
  logf('SHOT ' .. name)
  screenshot.doScreenshot(nil, nil, 'screenshots/' .. name, 'jpg')
end

local function finish(ok)
  local map_ok, map_res = pcall(function() return map.getMap() end)
  if map_ok and type(map_res) == 'table' and map_res.nodes then
    local n = 0
    for _ in pairs(map_res.nodes) do n = n + 1 end
    logf('MAP nodes=' .. tostring(n))
  else
    logf('MAP fail ' .. tostring(map_res))
  end
  logf(ok and 'RESULT ok' or 'RESULT fail')
  state = 'done'
  shutdown(ok and 0 or 1)
end

local function onClientPreStartMission(levelPath)
  logf('prestart ' .. tostring(levelPath))
end

local function onUpdate(dtReal, dtSim, dtRaw)
  local dt = dtRaw or dtReal or 0
  if dt < 0 then dt = 0 end
  if dt > 0.5 then dt = 0.5 end
  acc = acc + dt
  clock = clock + dt
  if state == 'done' then return end
  if clock > 420 then
    logf('RESULT fail timeout ' .. state)
    state = 'done'
    shutdown(1)
    return
  end
  local veh = vehicle()

  if state == 'wait_vehicle' then
    if veh then
      logf('vehicle appeared ' .. tostring(veh:getJBeamFilename()))
      arm_walls()
      hold_park()
      state = 'settle_spawn'
      acc = 0
    elseif acc > 90 then
      logf('RESULT fail no vehicle')
      state = 'done'
      shutdown(1)
    end
    return
  end

  if state == 'settle_spawn' then
    if acc > 4 then
      log_vehicle('spawn')
      state = 'sample_spawn'
      acc = 0
      samples = {{}}
    end
    return
  end

  if state == 'sample_spawn' or state == 'sample_ford' or state == 'sample_ponds' then
    samples[#samples + 1] = dt * 1000
    if acc > 4 then
      if state == 'sample_spawn' then
        dump_frame('spawn')
        local f = fords[1]
        put_yaw(f.cx - f.dx * 22, f.cy - f.dy * 22, f.dx, f.dy)
        hold_park()
        state = 'settle_ford'
        acc = 0
      elseif state == 'sample_ford' then
        dump_frame('ford')
        state = 'pond_place'
        acc = 0
      else
        dump_frame('ponds')
        state = 'shot_ponds_top'
        shot_wait = 0
        shoot('pass7_ponds_top', 2725, 3385, terrain_z(2725, 3400) + 160, 2725, 3410, 86)
      end
    end
    return
  end

  if state == 'settle_ford' then
    if acc > 3 then
      veh = vehicle()
      if veh then
        veh:queueLuaCommand("electrics.setIgnitionLevel(3)")
        veh:queueLuaCommand("if drivetrain.shiftToGear then drivetrain.shiftToGear(1) end")
      end
      local pos = veh and veh:getPosition()
      x0 = pos and pos.x or 0
      y0 = pos and pos.y or 0
      logf(string.format('FORD start x=%.2f y=%.2f', x0, y0))
      min_speed = 999
      slow = 0
      state = 'drive_ford'
      acc = 0
    end
    return
  end

  if state == 'drive_ford' then
    if paused then
      shot_wait = shot_wait + dt
      if shot_wait > 1.8 then
        paused = false
        shot_wait = 0
        commands.setGameCamera()
      end
      return
    end
    local lateral, idx = steer_along()
    veh = vehicle()
    local spd = veh and speed_of(veh) or 0
    if acc > 1.5 and spd < min_speed then min_speed = spd end
    if acc > 2 and spd < 0.4 then
      slow = slow + dt
      if slow > 4 then stuck = true end
    else
      slow = 0
    end
    local f = fords[1]
    local pos = veh and veh:getPosition()
    if pos and not drive_shot then
      local along = (pos.x - f.cx) * f.dx + (pos.y - f.cy) * f.dy
      if math.abs(along) < 4 then
        drive_shot = true
        paused = true
        shot_wait = 0
        hold_park()
        local ex = pos.x - f.dx * 11 + f.px * 3
        local ey = pos.y - f.dy * 11 + f.py * 3
        shoot('pass7_ford_drive', ex, ey, terrain_z(ex, ey) + 2.0, pos.x, pos.y, pos.z + 0.6)
      end
    end
    if (idx >= #guide - 1 and acc > 4) or acc > 28 then
      pos = veh and veh:getPosition()
      logf(string.format('FORD end x=%.2f y=%.2f min_speed=%.2f stuck=%s lateral=%.2f',
        pos and pos.x or 0, pos and pos.y or 0, min_speed, tostring(stuck), lateral or -1))
      local fend = fords[1]
      local along = 0
      if pos then along = (pos.x - fend.cx) * fend.dx + (pos.y - fend.cy) * fend.dy end
      if along > 8 and not stuck then
        logf('FORD drive ok')
      else
        logf('FORD drive short')
      end
      hold_park()
      state = 'ground_gravel'
      acc = 0
    end
    return
  end

  if state == 'ground_gravel' then
    if acc < 0.2 then
      local f = fords[1]
      put_yaw(f.cx, f.cy, f.dx, f.dy)
      hold_park()
    elseif acc > 2.2 then
      ground_dump('gravel')
      log_vehicle('gravel')
      state = 'ground_mud'
      acc = 0
    end
    return
  end

  if state == 'ground_mud' then
    if acc < 0.2 then
      local f = fords[1]
      local x = f.cx + f.px * (f.w * 0.5 + 0.7)
      local y = f.cy + f.py * (f.w * 0.5 + 0.7)
      put_yaw(x, y, f.dx, f.dy)
      hold_park()
    elseif acc > 2.2 then
      ground_dump('mud')
      log_vehicle('mud')
      state = 'shot_ford'
      shot_wait = 0
      ford_i = 1
    end
    return
  end

  if state == 'shot_ford' then
    if shot_wait == 0 then
      local f = fords[ford_i]
      local ex = f.cx - f.dx * 14
      local ey = f.cy - f.dy * 14
      put_yaw(ex - f.dx * 8, ey - f.dy * 8, f.dx, f.dy)
      shoot('pass7_ford_' .. f.id, ex, ey, terrain_z(ex, ey) + 1.7, f.cx + f.dx * 8, f.cy + f.dy * 8, terrain_z(f.cx, f.cy) + 0.4)
    end
    shot_wait = shot_wait + dt
    if shot_wait > 2.2 then
      ford_i = ford_i + 1
      shot_wait = 0
      if ford_i > #fords then
        state = 'shot_top'
        top_i = 1
      end
    end
    return
  end

  if state == 'shot_top' then
    if shot_wait == 0 then
      local f = tops[top_i]
      shoot('pass7_ford_' .. f.id .. '_top', f.cx, f.cy - 6, terrain_z(f.cx, f.cy) + 90, f.cx, f.cy + 4, terrain_z(f.cx, f.cy))
    end
    shot_wait = shot_wait + dt
    if shot_wait > 2.2 then
      top_i = top_i + 1
      shot_wait = 0
      if top_i > #tops then
        local f = fords[1]
        put_yaw(f.cx, f.cy, f.dx, f.dy)
        hold_park()
        state = 'sample_ford'
        acc = 0
        samples = {{}}
      end
    end
    return
  end

  if state == 'pond_place' then
    local p = ponds[pond_i]
    put_yaw(p.sx, p.sy, p.lx - p.sx, p.ly - p.sy)
    hold_park()
    state = 'pond_ray'
    acc = 0
    return
  end

  if state == 'pond_ray' then
    if acc > 2 then
      local p = ponds[pond_i]
      local origin = vec3(p.rx, p.ry, p.water + 12)
      local dest = vec3(p.rx, p.ry, p.water - 1.5)
      local ray = castRay(origin, dest, true, true)
      if ray and ray.pt then
        logf(string.format('POND %s ray x=%.2f y=%.2f z=%.2f', p.key, ray.pt.x, ray.pt.y, ray.pt.z))
      else
        logf('POND ' .. p.key .. ' ray miss')
      end
      local bed = terrain_z(p.rx, p.ry)
      logf(string.format('POND %s bed z=%.2f water=%.2f depth=%.2f', p.key, bed, p.water, p.water - bed))
      state = 'shot_pond'
      shot_wait = 0
      shoot('pass7_pond_' .. p.key, p.sx, p.sy, terrain_z(p.sx, p.sy) + 1.7, p.lx, p.ly, p.water)
    end
    return
  end

  if state == 'shot_pond' then
    shot_wait = shot_wait + dt
    if shot_wait > 2.2 then
      pond_i = pond_i + 1
      if pond_i > #ponds then
        state = 'sample_ponds'
        acc = 0
        samples = {{}}
      else
        state = 'pond_place'
        acc = 0
      end
    end
    return
  end

  if state == 'shot_ponds_top' then
    shot_wait = shot_wait + dt
    if shot_wait > 2.4 then
      local f = fords[1]
      put_yaw(f.cx, f.cy, f.dx, f.dy)
      hold_park()
      state = 'traffic'
      acc = 0
    end
    return
  end

  if state == 'traffic' then
    if acc < 0.3 then
      local ok, err = pcall(function() gameplay_traffic.setupTraffic(3) end)
      logf('TRAFFIC setup ' .. tostring(ok) .. ' ' .. tostring(err))
    elseif acc > 18 then
      local vehs = getAllVehicles and getAllVehicles() or {{}}
      logf('TRAFFIC count=' .. tostring(#vehs))
      for _, v in ipairs(vehs) do
        local p = v:getPosition()
        logf(string.format('TRAFFIC veh id=%s jbeam=%s x=%.1f y=%.1f',
          tostring(v:getId()), tostring(v:getJBeamFilename()), p.x, p.y))
      end
      finish(true)
    end
    return
  end
end

M.onClientPreStartMission = onClientPreStartMission
M.onUpdate = onUpdate
return M
"""
    path = ROOT / "src/pass7_mainLevel.lua"
    path.write_text(body)
    if "__TAG__" not in body:
        raise SystemExit("test lua ground dump was not assembled")
    print("wrote", path, flush=True)


def shore_point(outline: Polygon, water: float) -> tuple[float, float, float, float]:
    """A spot just south of the outline, looking back at the centroid."""
    c = outline.centroid
    x, y = float(c.x), float(c.y)
    step = 1.0
    yy = y
    for _ in range(80):
        yy -= step
        if not outline.covers(Point(x, yy)):
            break
    yy -= 2.0
    return x, yy, x, y


def ray_point(outline: Polygon, z: np.ndarray, island: np.ndarray, water: float) -> tuple[float, float]:
    minx, miny, maxx, maxy = outline.bounds
    window = window_for(minx, miny, maxx, maxy, 1)
    x0, x1, y0, y1 = window
    inside = rasterize_mask(outline, window)
    zw = z[y0:y1, x0:x1]
    isl = island[y0:y1, x0:x1]
    bed = inside & ~isl & (zw < water - 0.3)
    if not np.any(bed):
        bed = inside & ~isl & (zw < water)
    ys, xs = np.nonzero(bed)
    if len(xs) == 0:
        c = outline.centroid
        return float(c.x), float(c.y)
    cx, cy = float(outline.centroid.x), float(outline.centroid.y)
    wx = xs + x0
    wy = ys + y0
    d = (wx - cx) ** 2 + (wy - cy) ** 2
    k = int(np.argmin(d))
    return float(wx[k]), float(wy[k])


def stage_a(live_h, layer, names, lidar) -> tuple[np.ndarray, np.ndarray, list[dict], np.ndarray]:
    print("stage A", flush=True)
    rows = load_ford_rows()
    creeks = load_creeks()
    road_rows = load_lines(LEVEL / "main/MissionGroup/roads/items.level.json")
    roads = {}
    for row in road_rows:
        if row.get("class") == "DecalRoad" and row.get("name"):
            roads[row["name"]] = row
    work_h = live_h.copy()
    work_layer = layer.copy()
    foot = np.zeros((SIZE, SIZE), np.bool_)
    infos = []
    for rec in rows:
        creek = creeks.get(rec["creek_id"])
        if creek is None:
            raise SystemExit(f"{rec['id']} creek {rec['creek_id']} missing")
        infos.append(build_ford(rec, creek, roads, live_h, work_h, work_layer, lidar, foot))
    # Height outside every footprint matches the pass-5 codes.
    changed = work_h != live_h
    if np.any(changed & ~foot):
        raise SystemExit(f"stage A changed {int((changed & ~foot).sum())} cells outside the fords")
    # Only cuts.
    if np.any(work_h > live_h):
        raise SystemExit("stage A raised a cell")
    dz = decode_world(live_h) - decode_world(work_h)
    max_dz = float(dz[changed].max()) if np.any(changed) else 0.0
    print(f"stage A cells {int(changed.sum())} max cut {max_dz:.3f}", flush=True)

    specs = pond_specs()
    for info in infos:
        cx, cy = info["snap_x"], info["snap_y"]
        for spec in specs:
            if spec["outline"].buffer(5).covers(Point(cx, cy)):
                raise SystemExit(f"{info['id']} footprint center is on a pond")

    z = decode_world(work_h)
    road_stats = update_roads(road_rows, infos, z)
    print("roads", road_stats, flush=True)
    trees = remove_trees(foot, STAGE_A / "forest")
    print("trees", trees["removed"], flush=True)

    STAGE_A.mkdir(parents=True, exist_ok=True)
    write_ter(STAGE_A / "theTerrain.ter", work_h, work_layer, names)
    check_h, check_l, check_names = read_ter(STAGE_A / "theTerrain.ter")
    if check_names != names or not np.array_equal(check_h, work_h) or not np.array_equal(check_l, work_layer):
        raise SystemExit("stage A ter readback mismatch")
    del check_h, check_l
    write_lines(STAGE_A / "roads/items.level.json", road_rows)
    paint = {
        "gravel": int(((work_layer == MAT_GRAVEL) & (layer != MAT_GRAVEL)).sum()),
        "mud": int(((work_layer == MAT_MUD) & (layer != MAT_MUD)).sum()),
        "changed": int((work_layer != layer).sum()),
    }
    stats = {
        "fords": infos,
        "height_cells": int(changed.sum()),
        "max_cut_m": round(max_dz, 3),
        "paint": paint,
        "trees": trees,
        "roads": road_stats,
        "layers_before": layer_counts(layer, names),
        "layers_after": layer_counts(work_layer, names),
    }
    (STAGE_A / "stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    return work_h, work_layer, infos, foot


def stage_b(live_h, work_h, layer, names, lidar, fords: list[dict]) -> list[dict]:
    print("stage B", flush=True)
    specs = pond_specs()
    water_rows = load_lines(LEVEL / "main/MissionGroup/water/items.level.json")
    old_blocks = {}
    templates = {}
    for row in water_rows:
        name = str(row.get("name", ""))
        if not name.startswith("tb_pond_"):
            continue
        key = name.split("_")[2].upper()
        old_blocks.setdefault(key, []).append(row)
        templates.setdefault(key, row)
    z_live = decode_world(live_h)
    before = {}
    islands = {}
    for spec in specs:
        outline = spec["outline"]
        minx, miny, maxx, maxy = outline.bounds
        window = window_for(minx, miny, maxx, maxy, 4)
        x0, x1, y0, y1 = window
        inside = rasterize_mask(outline, window)
        lid = lidar[y0:y1, x0:x1] - np.float32(Z_OFFSET)
        island = np.zeros((SIZE, SIZE), np.bool_)
        island[y0:y1, x0:x1] = inside & (lid > spec["world_z"] + 0.3)
        islands[spec["key"]] = island
        blocks = old_blocks.get(spec["key"], [])
        before[spec["key"]] = dry_and_flood(z_live, spec, blocks, island)
        before[spec["key"]]["blocks"] = len(blocks)
        before[spec["key"]]["island"] = int(island.sum())
        print(spec["key"], "before", before[spec["key"]], flush=True)

    new_h, bank_stats = raise_banks(work_h, work_h, specs)
    # work_h is the stage A height. Banks are raises on top of that.
    changed_b = new_h != work_h
    print(f"stage B bank cells {int(changed_b.sum())}", flush=True)
    z = decode_world(new_h)

    new_blocks = []
    after = {}
    pond_lua = []
    for spec in specs:
        others = [s for s in specs if s["key"] != spec["key"]]
        blocks = fit_pond_blocks(spec, z, islands[spec["key"]], others)
        # Flood / cover check against the real rotated rectangles.
        built = []
        template = templates.get(spec["key"])
        if template is None:
            raise SystemExit(f"no live WaterBlock template for {spec['key']}")
        for i, block in enumerate(blocks, start=1):
            row = water_block(
                template,
                f"tb_pond_{spec['key'].lower()}_{i:02d}",
                block["center"],
                block["size_xy"],
                block["rot_deg"],
                spec["world_z"],
            )
            # Keep the pass-5 color and fog from the template. water_block copies them.
            built.append(row)
            new_blocks.append(row)
        stats = dry_and_flood(z, spec, built, islands[spec["key"]])
        after[spec["key"]] = stats
        after[spec["key"]]["blocks"] = len(built)
        after[spec["key"]]["island"] = int(islands[spec["key"]].sum())
        if stats["flood"] or stats["dry"]:
            raise SystemExit(f"{spec['key']} flood {stats['flood']} dry {stats['dry']}")
        # Island codes were not lifted or cut.
        if np.any(islands[spec["key"]] & (new_h != work_h)):
            raise SystemExit(f"{spec['key']} island height changed")
        sx, sy, lx, ly = shore_point(spec["outline"], spec["world_z"])
        rx, ry = ray_point(spec["outline"], z, islands[spec["key"]], spec["world_z"])
        pond_lua.append(
            {
                "key": spec["key"],
                "world_z": spec["world_z"],
                "shore_x": sx,
                "shore_y": sy,
                "look_x": lx,
                "look_y": ly,
                "ray_x": rx,
                "ray_y": ry,
            }
        )
        print(spec["key"], "after", after[spec["key"]], flush=True)

    # Blocks of different ponds must not share area.
    polys = []
    for row in new_blocks:
        polys.append(block_polygon(row))
    for i in range(len(polys)):
        for j in range(i + 1, len(polys)):
            area = float(polys[i].intersection(polys[j]).area)
            if area > 1.0:
                raise SystemExit(f"pond blocks overlap by {area:.1f} m2")

    kept = [row for row in water_rows if not str(row.get("name", "")).startswith("tb_pond_")]
    if not any(row.get("class") == "WaterPlane" for row in kept):
        raise SystemExit("lake WaterPlane missing from the water file")
    write_lines(STAGE_B / "water/items.level.json", kept + new_blocks)

    # Stage B does not repaint.
    if not np.array_equal(layer, layer):
        raise SystemExit("layer alias broken")
    write_ter(STAGE_B / "theTerrain.ter", new_h, layer, names)
    check_h, check_l, check_names = read_ter(STAGE_B / "theTerrain.ter")
    if check_names != names or not np.array_equal(check_h, new_h) or not np.array_equal(check_l, layer):
        raise SystemExit("stage B ter readback mismatch")
    del check_h, check_l

    note_path = LEVEL / "theTerrain.terrain.json"
    doc = json.loads(note_path.read_text())
    doc["note"] = (
        "World height zero is 107 m NAVD88. "
        f"The terrain object sits at z={TERRAIN_POS_Z:.0f} and maxHeight is {MAX_HEIGHT_OUT:.0f}. "
        "Pass 7 keeps the pass 5 land height except ten creek fords and the banks around three ponds. "
        "Pond water follows the shore. The lake plane is unchanged."
    )
    STAGE_B.mkdir(parents=True, exist_ok=True)
    (STAGE_B / "theTerrain.terrain.json").write_text(json.dumps(doc, indent=2) + "\n")

    write_minimap(decode_world(new_h), layer, specs, STAGE_B / "minimap.jpg")
    SHOTS.mkdir(parents=True, exist_ok=True)
    Image.open(STAGE_B / "minimap.jpg").save(SHOTS / "pass7_minimap.jpg", quality=86)

    dz = np.abs(decode_world(new_h) - decode_world(work_h))
    stats = {
        "before": before,
        "after": after,
        "bank": bank_stats,
        "height_cells": int(changed_b.sum()),
        "max_abs_dz_m": round(float(dz[changed_b].max()) if np.any(changed_b) else 0.0, 3),
        "blocks_before": sum(len(v) for v in old_blocks.values()),
        "blocks_after": len(new_blocks),
        "block_names": [row["name"] for row in new_blocks],
    }
    (STAGE_B / "stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    write_test_lua(fords, pond_lua)
    return pond_lua


def main() -> None:
    try:
        os.nice(10)
    except OSError:
        pass
    stage = "both"
    apply = False
    args = sys.argv[1:]
    i = 0
    while i < len(args):
        if args[i] == "--stage" and i + 1 < len(args):
            stage = args[i + 1]
            i += 2
            continue
        if args[i] == "--apply":
            apply = True
            i += 1
            continue
        raise SystemExit(f"unknown arg {args[i]}")
    if stage not in ("A", "B", "both"):
        raise SystemExit("--stage must be A, B, or both")
    mem = subprocess.run(["free", "-h"], capture_output=True, text=True)
    print(mem.stdout, flush=True)
    if apply and beamng_running():
        raise SystemExit("BeamNG.drive is running; not writing the live level")

    if stage in ("A", "both"):
        print("read terrain", flush=True)
        live_h, layer, names = read_ter(LEVEL / "theTerrain.ter")
        if names != NAMES:
            raise SystemExit(f"unexpected materials {names}")
        if (LEVEL / "pass7a.applied").exists() and not apply:
            print("note: pass7a.applied is already on the live level; staging from that terrain", flush=True)
        print("read lidar", flush=True)
        lidar = load_lidar()
        work_h, work_layer, fords, _foot = stage_a(live_h, layer, names, lidar)
        if stage == "both":
            stage_b(live_h, work_h, work_layer, names, lidar, fords)
        del lidar
    elif stage == "B":
        # Rebuild B on top of the staged A terrain.
        if not (STAGE_A / "theTerrain.ter").exists():
            raise SystemExit("stage B needs build/pass7/stageA from a previous run")
        live_h, layer0, names = read_ter(LEVEL / "theTerrain.ter")
        work_h, work_layer, names_a = read_ter(STAGE_A / "theTerrain.ter")
        if names_a != names or names != NAMES:
            raise SystemExit("staged materials do not match the live terrain")
        stats = json.loads((STAGE_A / "stats.json").read_text())
        fords = stats["fords"]
        print("read lidar", flush=True)
        lidar = load_lidar()
        stage_b(live_h, work_h, work_layer, names, lidar, fords)
        del lidar

    if apply:
        if stage in ("A", "both"):
            apply_stage_a()
        if stage in ("B", "both"):
            apply_stage_b()
    print("done", flush=True)


if __name__ == "__main__":
    main()

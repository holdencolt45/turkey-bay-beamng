#!/usr/bin/env python3
"""Pass 3: land-cover ground colors, gravel forest roads, and an edge barrier.

Edits the unpacked turkey_bay level in place. Does not rewrite riding-area
heights, replant the forest, or touch the East Coast tree materials.
Refuses to run if the live heightmap already differs from backups/level-pass2b
(the berm add is not idempotent).
"""

from __future__ import annotations

import json
import math
import os
import struct
import sys
import uuid
import zipfile
from pathlib import Path

from common import ROOT, beamng_game, beamng_level

import numpy as np
import rasterio
from pyproj import Transformer
from scipy import ndimage
from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union

LEVEL = beamng_level()
BACKUP_LEVEL = ROOT / "backups/level-pass2b/levels/turkey_bay"
GAME = beamng_game()
JUNGLE_ZIP = GAME / "content/levels/jungle_rock_island.zip"
ECU_ZIP = GAME / "content/levels/east_coast_usa.zip"

SIZE = 4096
MAX_HEIGHT = 91.0
ORIGIN_E = 400793.0
ORIGIN_N = 4066575.0
WATER_Z = 0.75
BAND = 20
CHUNK = 48
SPAWN = (2246.679, 573.240)
WOODS_A = (3012.869, 1704.29)

MAT_FOREST, MAT_GRASS, MAT_DIRT, MAT_GRAVEL, MAT_ROCK, MAT_PACKED = 0, 1, 2, 3, 4, 5
MAT_SAND, MAT_MUD, MAT_ASPHALT = 6, 7, 8
BASE_NAMES = [
    "tb_forest_floor",
    "tb_grass",
    "tb_dirt",
    "tb_gravel",
    "tb_rock",
    "tb_packed_trail",
]
NEW_NAMES = ["tb_sand", "tb_mud", "tb_asphalt"]

# MVUM numbers inside the square, plus the two OSM-only spurs.
GRAVEL_MVUM = {
    "167",
    "167-A",
    "167-B",
    "167-C",
    "167-D",
    "167-D1",
    "167-D2",
    "167-E",
    "343",
    "413",
    "68/80-A",
    "68/80-A1",
    "68/80-A3",
    "68/80-B",
    "68/80-B1",
}
OSM_GRAVEL_NAMES = {"68/80-A2", "68/80-A4"}
LOT_NUMBERS = {"167-D1", "167-D2"}
FOREST_DETAIL = "/assets/materials/terrain/forest/t_forest_ground_02/t_forest_ground_02_{}.png"

TO_UTM = Transformer.from_crs(4326, 26916, always_xy=True)
SQUARE = box(0.0, 0.0, float(SIZE - 1), float(SIZE - 1))


def uid() -> str:
    return str(uuid.uuid4())


def u16_to_z(samples: np.ndarray) -> np.ndarray:
    return samples.astype(np.float32) * (MAX_HEIGHT / 65536.0)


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
    tmp = path.with_suffix(path.suffix + ".pass3tmp")
    with tmp.open("wb") as f:
        f.write(bytes([9]))
        f.write(struct.pack("<I", SIZE))
        f.write(np.ascontiguousarray(height).tobytes())
        f.write(np.ascontiguousarray(layer).tobytes())
        f.write(struct.pack("<I", len(names)))
        for name in names:
            raw = name.encode("ascii")
            f.write(bytes([len(raw)]))
            f.write(raw)
    os.replace(tmp, path)


def load_world(path: Path) -> np.ndarray:
    with rasterio.open(path) as ds:
        data = ds.read(1)
    return np.ascontiguousarray(data[::-1, :])


def disk(radius_m: float) -> np.ndarray:
    r = int(math.ceil(radius_m))
    yy, xx = np.ogrid[-r : r + 1, -r : r + 1]
    return (xx * xx + yy * yy) <= (radius_m * radius_m)


DISKS: dict[int, np.ndarray] = {}


def cached_disk(radius_m: float) -> np.ndarray:
    key = int(round(radius_m * 4.0))
    shape = DISKS.get(key)
    if shape is None:
        shape = disk(max(0.5, key / 4.0))
        DISKS[key] = shape
    return shape


def stamp(mask: np.ndarray, x: float, y: float, shape: np.ndarray) -> None:
    r = shape.shape[0] // 2
    ix = int(round(x))
    iy = int(round(y))
    x0 = max(0, ix - r)
    y0 = max(0, iy - r)
    x1 = min(SIZE, ix + r + 1)
    y1 = min(SIZE, iy + r + 1)
    if x0 >= x1 or y0 >= y1:
        return
    sx0 = x0 - (ix - r)
    sy0 = y0 - (iy - r)
    mask[y0:y1, x0:x1] |= shape[sy0 : sy0 + (y1 - y0), sx0 : sx0 + (x1 - x0)]


def walk(x0: float, y0: float, x1: float, y1: float, step: float = 1.0):
    dx = x1 - x0
    dy = y1 - y0
    length = math.hypot(dx, dy)
    n = max(1, int(math.ceil(length / step)))
    for i in range(n + 1):
        t = i / n
        yield x0 + dx * t, y0 + dy * t, t


def sample_bilinear(z: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    x = np.asarray(x, np.float64)
    y = np.asarray(y, np.float64)
    good = (x >= 0.0) & (x <= SIZE - 1.001) & (y >= 0.0) & (y <= SIZE - 1.001)
    xc = np.clip(x, 0.0, SIZE - 1.001)
    yc = np.clip(y, 0.0, SIZE - 1.001)
    x0 = np.floor(xc).astype(np.int32)
    y0 = np.floor(yc).astype(np.int32)
    x1 = x0 + 1
    y1 = y0 + 1
    tx = (xc - x0).astype(np.float32)
    ty = (yc - y0).astype(np.float32)
    out = (
        z[y0, x0] * (1.0 - tx) * (1.0 - ty)
        + z[y0, x1] * tx * (1.0 - ty)
        + z[y1, x0] * (1.0 - tx) * ty
        + z[y1, x1] * tx * ty
    )
    out = out.astype(np.float32)
    out[~good] = np.nan
    return out


def lines_of(geom) -> list[list[tuple[float, float]]]:
    if geom is None or geom.is_empty:
        return []
    kind = geom.geom_type
    if kind == "LineString":
        return [list(geom.coords)]
    if kind == "MultiLineString":
        return [list(g.coords) for g in geom.geoms if len(g.coords) >= 2]
    if kind == "GeometryCollection":
        out = []
        for part in geom.geoms:
            out.extend(lines_of(part))
        return out
    return []


def local_lines(coords) -> list[list[tuple[float, float]]]:
    lon = [c[0] for c in coords]
    lat = [c[1] for c in coords]
    east, north = TO_UTM.transform(lon, lat)
    pts = [(float(e) - ORIGIN_E, float(n) - ORIGIN_N) for e, n in zip(east, north)]
    if len(pts) < 2:
        return []
    clipped = LineString(pts).intersection(SQUARE)
    return [line for line in lines_of(clipped) if len(line) >= 2]


def densify(pts: list[tuple[float, float]], step: float) -> list[tuple[float, float]]:
    if len(pts) < 2:
        return pts
    out = [pts[0]]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        length = math.hypot(x1 - x0, y1 - y0)
        n = max(1, int(round(length / step)))
        for i in range(1, n + 1):
            t = i / n
            out.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))
    return out


def cell_is_wet(z: np.ndarray, land: np.ndarray, x: float, y: float) -> bool:
    ix = min(SIZE - 1, max(0, int(round(x))))
    iy = min(SIZE - 1, max(0, int(round(y))))
    return bool(z[iy, ix] < WATER_Z or land[iy, ix] == 4)


def snap_line(z: np.ndarray, pts: list[tuple[float, float]]) -> tuple[list[tuple[float, float]], float]:
    """Pull a centerline onto the lidar bench. Returns points and median |offset|."""
    samples = densify(pts, 4.0)
    n = len(samples)
    if n < 2:
        return samples, 0.0
    xy = np.asarray(samples, np.float64)
    tang = np.zeros((n, 2), np.float64)
    tang[1:-1] = xy[2:] - xy[:-2]
    tang[0] = xy[1] - xy[0]
    tang[-1] = xy[-1] - xy[-2]
    length = np.hypot(tang[:, 0], tang[:, 1])
    length[length < 1e-6] = 1.0
    tang /= length[:, None]
    perp = np.column_stack((-tang[:, 1], tang[:, 0]))
    offs = np.arange(-12.0, 12.01, 1.0, np.float64)
    chosen = np.zeros(n, np.float64)
    for i in range(n):
        x, y = xy[i]
        px, py = perp[i]
        cx = x + px * offs
        cy = y + py * offs
        zc = sample_bilinear(z, cx, cy)
        zl = sample_bilinear(z, x + px * (offs - 7.0), y + py * (offs - 7.0))
        zr = sample_bilinear(z, x + px * (offs + 7.0), y + py * (offs + 7.0))
        bench = [sample_bilinear(z, x + px * (offs + k), y + py * (offs + k)) for k in range(-2, 3)]
        bench_a = np.vstack(bench)
        std = np.nanstd(bench_a, axis=0)
        cut = (zl + zr) * 0.5 - zc
        score = cut - 0.35 * std - 0.02 * np.abs(offs)
        valid = np.isfinite(score) & (cut > 0.12) & (std < 0.40)
        score = np.where(valid, score, -999.0)
        j = int(np.argmax(score))
        chosen[i] = float(offs[j]) if score[j] >= 0.05 else 0.0
    # Median smooth, then keep the step-to-step jump under 2 m.
    half = 2
    smooth = chosen.copy()
    for i in range(n):
        smooth[i] = float(np.median(chosen[max(0, i - half) : min(n, i + half + 1)]))
    for i in range(1, n):
        smooth[i] = float(np.clip(smooth[i], smooth[i - 1] - 2.0, smooth[i - 1] + 2.0))
    for i in range(n - 2, -1, -1):
        smooth[i] = float(np.clip(smooth[i], smooth[i + 1] - 2.0, smooth[i + 1] + 2.0))
    snapped = xy + perp * smooth[:, None]
    # Light average so a 1 m search grid does not zigzag the decal.
    avg = snapped.copy()
    if n >= 3:
        avg[1:-1] = (snapped[:-2] + snapped[1:-1] + snapped[2:]) / 3.0
        disp = avg - snapped
        dist = np.hypot(disp[:, 0], disp[:, 1])
        scale = np.ones(n, np.float64)
        hot = dist > 1.5
        scale[hot] = 1.5 / dist[hot]
        avg = snapped + disp * scale[:, None]
    avg[:, 0] = np.clip(avg[:, 0], 0.0, SIZE - 1)
    avg[:, 1] = np.clip(avg[:, 1], 0.0, SIZE - 1)
    return [(float(p[0]), float(p[1])) for p in avg], float(np.median(np.abs(smooth)))


def rise_distance(z: np.ndarray, x: float, y: float, px: float, py: float, cap: float) -> float | None:
    zc = float(sample_bilinear(z, np.array([x]), np.array([y]))[0])
    if not math.isfinite(zc):
        return None
    last = None
    d = 1.0
    while d <= cap + 1e-6:
        zs = float(sample_bilinear(z, np.array([x + px * d]), np.array([y + py * d]))[0])
        if math.isfinite(zs) and zs - zc >= 0.45:
            return d
        last = d
        d += 1.0
    return None if last is None else None


def bare_run(land: np.ndarray, x: float, y: float, px: float, py: float, cap: int) -> int:
    run = 0
    for d in range(1, cap + 1):
        ix = int(round(x + px * d))
        iy = int(round(y + py * d))
        if ix < 0 or iy < 0 or ix >= SIZE or iy >= SIZE:
            break
        if land[iy, ix] != 3:
            break
        run = d
    return run


def measure_width(z, land, x, y, px, py, lot: bool) -> float:
    cap = 9.0 if lot else 4.5
    left = rise_distance(z, x, y, -px, -py, cap)
    right = rise_distance(z, x, y, px, py, cap)
    if left is None and right is None:
        width = 12.0 if lot else 6.0
    else:
        hl = left if left is not None else (right or 3.0)
        hr = right if right is not None else (left or 3.0)
        width = hl + hr
        if lot:
            width = min(18.0, max(8.0, width))
        else:
            width = min(8.0, max(5.0, width))
    bare = bare_run(land, x, y, -px, -py, 9) + bare_run(land, x, y, px, py, 9)
    if lot:
        width = min(18.0, max(width, float(bare) if bare >= 8 else width))
        width = max(8.0, width)
    elif bare > width:
        width = min(14.0, float(bare))
    return float(max(5.0, width))


def orient(pts: list[tuple[float, float]]) -> list[tuple[float, float, float]]:
    """Attach a perpendicular and a width placeholder. Width is filled by the caller."""
    return [(p[0], p[1], 0.0) for p in pts]


def with_widths(z, land, pts: list[tuple[float, float]], lot: bool) -> list[tuple[float, float, float]]:
    n = len(pts)
    xy = np.asarray(pts, np.float64)
    tang = np.zeros((n, 2), np.float64)
    if n >= 2:
        tang[1:-1] = xy[2:] - xy[:-2]
        tang[0] = xy[min(1, n - 1)] - xy[0]
        tang[-1] = xy[-1] - xy[max(0, n - 2)]
    length = np.hypot(tang[:, 0], tang[:, 1])
    length[length < 1e-6] = 1.0
    tang /= length[:, None]
    perp = np.column_stack((-tang[:, 1], tang[:, 0]))
    out = []
    for i, (x, y) in enumerate(pts):
        w = measure_width(z, land, x, y, float(perp[i, 0]), float(perp[i, 1]), lot)
        out.append((x, y, w))
    return out


def split_dry(z, land, pts: list[tuple[float, float, float]]) -> list[list[tuple[float, float, float]]]:
    parts: list[list[tuple[float, float, float]]] = []
    cur: list[tuple[float, float, float]] = []
    for p in pts:
        if cell_is_wet(z, land, p[0], p[1]):
            if len(cur) >= 2:
                parts.append(cur)
            cur = []
        else:
            cur.append(p)
    if len(cur) >= 2:
        parts.append(cur)
    return parts


def chunk_nodes(nodes: list, limit: int) -> list[list]:
    if len(nodes) <= limit:
        return [nodes]
    parts = []
    i = 0
    while i < len(nodes) - 1:
        j = min(i + limit, len(nodes))
        parts.append(nodes[i:j])
        if j >= len(nodes):
            break
        i = j - 1
    return parts


def paint_polyline(mask: np.ndarray, pts: list[tuple[float, float, float]]) -> None:
    if len(pts) < 2:
        return
    for a, b in zip(pts, pts[1:]):
        for x, y, t in walk(a[0], a[1], b[0], b[1], 1.0):
            width = a[2] + (b[2] - a[2]) * t
            stamp(mask, x, y, cached_disk(max(0.5, width * 0.5)))


def line_km(lines: list[list[tuple[float, float]]]) -> float:
    geoms = [LineString(line) for line in lines if len(line) >= 2]
    if not geoms:
        return 0.0
    return float(unary_union(geoms).length / 1000.0)


def classify_feature(props: dict) -> tuple[str, str, str, bool] | None:
    kind = props.get("kind")
    num = str(props.get("trail_number") or "").strip()
    name = str(props.get("name") or "").strip()
    if kind == "mvum_road" and num in GRAVEL_MVUM:
        lot = num in LOT_NUMBERS or "PARKING" in name.upper() or "CAMPING" in name.upper()
        return ("gravel", num, name or num, lot)
    if kind == "osm_highway" and name in OSM_GRAVEL_NAMES:
        return ("gravel", name, name, False)
    if kind == "osm_highway" and name == "Fd-167-10":
        return ("maybe", name, name, False)
    if kind == "osm_highway" and name == "Woodlands Trace National Scenic Byway":
        return ("paved", "100", "Woodlands Trace", False)
    if kind == "osm_highway" and (name == "Canton Road" or num == "US 68;KY 80"):
        return ("paved", "US68", "Canton Road (US 68)", False)
    return None


def collect_roads(doc: dict) -> tuple[dict, list]:
    roads: dict[str, dict] = {}
    maybe = []
    for feat in doc["features"]:
        props = feat.get("properties") or {}
        got = classify_feature(props)
        if got is None:
            continue
        role, key, name, lot = got
        geom = feat.get("geometry") or {}
        coords = geom.get("coordinates") or []
        gtype = geom.get("type")
        parts = []
        if gtype == "LineString":
            parts = local_lines(coords)
        elif gtype == "MultiLineString":
            for line in coords:
                parts.extend(local_lines(line))
        if not parts:
            continue
        if role == "maybe":
            maybe.append({"key": key, "name": name, "lines": parts})
            continue
        row = roads.get(key)
        if row is None:
            row = {"key": key, "name": name, "role": role, "lot": lot, "lines": []}
            roads[key] = row
        row["lot"] = row["lot"] or lot
        row["lines"].extend(parts)
        if name and len(name) > len(row["name"]):
            row["name"] = name
    return roads, maybe


def near_selected(candidate_lines, selected_lines, limit_m: float) -> bool:
    if not selected_lines:
        return False
    union = unary_union([LineString(line) for line in selected_lines if len(line) >= 2])
    for line in candidate_lines:
        if LineString(line).distance(union) <= limit_m:
            return True
    return False


def berm_add(pool: np.ndarray) -> np.ndarray:
    xs = np.arange(SIZE, dtype=np.float32)[None, :]
    ys = np.arange(SIZE, dtype=np.float32)[:, None]
    wobble = 1.0 + 0.06 * np.sin(xs * 0.11) + 0.04 * np.cos(ys * 0.07)
    peak = np.asarray(2.55 * wobble, np.float32)

    def factor(d: np.ndarray) -> np.ndarray:
        d = np.asarray(d, np.float32)
        u = np.clip((d - 4.0) / 16.0, 0.0, 1.0)
        far = 1.0 - (u * u * (3.0 - 2.0 * u))
        near = 0.90 + 0.025 * d
        return np.where(d >= 20.0, 0.0, np.where(d <= 4.0, near, far)).astype(np.float32)

    add = np.zeros((SIZE, SIZE), np.float32)
    west = ~pool[:, 0]
    east = ~pool[:, -1]
    south = ~pool[0, :]
    north = ~pool[-1, :]
    specs = (
        (xs, west[:, None], slice(None), slice(0, BAND)),
        ((SIZE - 1) - xs, east[:, None], slice(None), slice(SIZE - BAND, SIZE)),
        (ys, south[None, :], slice(0, BAND), slice(None)),
        ((SIZE - 1) - ys, north[None, :], slice(SIZE - BAND, SIZE), slice(None)),
    )
    for dist, land_edge, row, col in specs:
        contrib = peak * factor(dist)
        contrib = np.where(land_edge, contrib, 0.0).astype(np.float32)
        contrib[pool] = 0.0
        band = np.zeros_like(add)
        band[row, col] = contrib[row, col]
        add = np.maximum(add, band)
    return add


def retarget_materials() -> None:
    path = LEVEL / "art/terrains/main.materials.json"
    mats = json.loads(path.read_text())
    forest = mats["tb_forest_floor"]
    forest["baseColorDetailTex"] = FOREST_DETAIL.format("b")
    forest["aoDetailTex"] = FOREST_DETAIL.format("ao")
    forest["heightDetailTex"] = FOREST_DETAIL.format("h")
    forest["normalDetailTex"] = FOREST_DETAIL.format("nm")
    forest["roughnessDetailTex"] = FOREST_DETAIL.format("r")
    forest["baseColorDetailStrength"] = [0.50, 0.25]
    # Distant color stays the dark jungle base. Do not raise the macro.
    forest["baseColorMacroStrength"] = [0.04, 0.0]
    forest["groundmodelName"] = "DIRT"

    with zipfile.ZipFile(JUNGLE_ZIP) as zf:
        jungle = json.loads(zf.read("levels/jungle_rock_island/art/terrains/main.materials.json"))
    with zipfile.ZipFile(ECU_ZIP) as zf:
        ecu = json.loads(zf.read("levels/east_coast_usa/art/terrains/main.materials.json"))
    by_j = {v.get("internalName"): v for v in jungle.values() if isinstance(v, dict)}
    by_e = {v.get("internalName"): v for v in ecu.values() if isinstance(v, dict)}
    clones = (
        ("tb_sand", by_j["BeachSand"], "SAND"),
        ("tb_mud", by_j["Mud"], "MUD"),
        ("tb_asphalt", by_e["asphalt"], "ASPHALT"),
    )
    for name, src, ground in clones:
        mat = json.loads(json.dumps(src))
        mat["name"] = name
        mat["internalName"] = name
        mat["groundmodelName"] = ground
        mat["persistentId"] = mats.get(name, {}).get("persistentId") or uid()
        mats[name] = mat
    path.write_text(json.dumps(mats, indent=2) + "\n")

    road_path = LEVEL / "art/road/main.materials.json"
    roads = json.loads(road_path.read_text())
    if "tb_gravel_road" not in roads:
        with zipfile.ZipFile(JUNGLE_ZIP) as zf:
            road_src = json.loads(zf.read("levels/jungle_rock_island/art/road/main.materials.json"))
        mat = json.loads(json.dumps(road_src["dirt_road_gravels"]))
        mat["name"] = "tb_gravel_road"
        mat["mapTo"] = "tb_gravel_road"
        mat["persistentId"] = uid()
        roads["tb_gravel_road"] = mat
        road_path.write_text(json.dumps(roads, indent=2) + "\n")


def update_terrain_json(names: list[str]) -> None:
    path = LEVEL / "theTerrain.terrain.json"
    doc = json.loads(path.read_text())
    doc["materials"] = names
    doc["note"] = (
        "Height zero is 107 m NAVD88. Stored height meters = u16 * 91 / 65536. "
        "World y=0 is south, x=0 is west. Pass 3 repainted layers from NAIP land cover. "
        "Only the outer 20 m land berm changed height."
    )
    path.write_text(json.dumps(doc, indent=2) + "\n")


def box_vertices(x0, x1, y0, y1, z0, z1) -> list[tuple[float, float, float]]:
    return [
        (x0, y0, z0),
        (x1, y0, z0),
        (x1, y1, z0),
        (x0, y1, z0),
        (x0, y0, z1),
        (x1, y0, z1),
        (x1, y1, z1),
        (x0, y1, z1),
    ]


def write_wall_dae(path: Path, x0, x1, y0, y1, z1: float) -> None:
    verts = box_vertices(x0, x1, y0, y1, 0.0, z1)
    # 12 triangles, outward-ish. Collision does not need materials to render.
    faces = [
        (0, 2, 1), (0, 3, 2),
        (4, 5, 6), (4, 6, 7),
        (0, 1, 5), (0, 5, 4),
        (3, 6, 2), (3, 7, 6),
        (0, 4, 7), (0, 7, 3),
        (1, 2, 6), (1, 6, 5),
    ]
    flat = " ".join(f"{v[0]:.4f} {v[1]:.4f} {v[2]:.4f}" for v in verts)
    idx = " ".join(str(i) for face in faces for i in face)
    ident = "1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"
    text = f"""<?xml version="1.0" encoding="utf-8"?>
<COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1">
  <asset>
    <unit name="meter" meter="1"/>
    <up_axis>Z_UP</up_axis>
  </asset>
  <library_effects>
    <effect id="it_stone_wall-effect">
      <profile_COMMON>
        <technique sid="common">
          <lambert>
            <diffuse><color>0.8 0.8 0.8 1</color></diffuse>
          </lambert>
        </technique>
      </profile_COMMON>
    </effect>
  </library_effects>
  <library_images/>
  <library_materials>
    <material id="it_stone_wall-material" name="it_stone_wall">
      <instance_effect url="#it_stone_wall-effect"/>
    </material>
  </library_materials>
  <library_geometries>
    <geometry id="Colmesh-1-mesh" name="Colmesh-1">
      <mesh>
        <source id="Colmesh-1-positions">
          <float_array id="Colmesh-1-positions-array" count="{len(verts) * 3}">{flat}</float_array>
          <technique_common>
            <accessor source="#Colmesh-1-positions-array" count="{len(verts)}" stride="3">
              <param name="X" type="float"/>
              <param name="Y" type="float"/>
              <param name="Z" type="float"/>
            </accessor>
          </technique_common>
        </source>
        <vertices id="Colmesh-1-vertices">
          <input semantic="POSITION" source="#Colmesh-1-positions"/>
        </vertices>
        <triangles material="it_stone_wall-material" count="{len(faces)}">
          <input semantic="VERTEX" source="#Colmesh-1-vertices" offset="0"/>
          <p>{idx}</p>
        </triangles>
      </mesh>
    </geometry>
  </library_geometries>
  <library_visual_scenes>
    <visual_scene id="Scene" name="Scene">
      <node id="base00" name="base00" type="NODE">
        <matrix sid="transform">{ident}</matrix>
        <node id="start01" name="start01" type="NODE">
          <matrix sid="transform">{ident}</matrix>
          <node id="Colmesh-1" name="Colmesh-1" type="NODE">
            <matrix sid="transform">{ident}</matrix>
            <instance_geometry url="#Colmesh-1-mesh">
              <bind_material>
                <technique_common>
                  <instance_material symbol="it_stone_wall-material" target="#it_stone_wall-material"/>
                </technique_common>
              </bind_material>
            </instance_geometry>
          </node>
          <node id="nulldetail25" name="nulldetail25" type="NODE">
            <matrix sid="transform">{ident}</matrix>
          </node>
        </node>
      </node>
    </visual_scene>
  </library_visual_scenes>
  <scene><instance_visual_scene url="#Scene"/></scene>
</COLLADA>
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def edge_extent(z: np.ndarray, axis: str) -> tuple[float, float]:
    if axis == "west":
        col = z[:, :4]
    elif axis == "east":
        col = z[:, -4:]
    elif axis == "south":
        col = z[:4, :]
    else:
        col = z[-4:, :]
    return float(col.min()), float(col.max())


def write_edge(z: np.ndarray) -> dict:
    shape_dir = LEVEL / "art/shapes"
    group_path = LEVEL / "main/MissionGroup/items.level.json"
    text = group_path.read_text()
    if '"name":"edge"' not in text:
        group_path.write_text(
            text.rstrip()
            + "\n"
            + json.dumps(
                {"name": "edge", "class": "SimGroup", "persistentId": uid(), "__parent": "MissionGroup"},
                separators=(",", ":"),
            )
            + "\n"
        )
    rows = []
    info = {}
    specs = {
        "west": (0.35, 0.0, "x"),
        "east": (4095.65, 0.0, "x"),
        "south": (0.0, 0.35, "y"),
        "north": (0.0, 4095.65, "y"),
    }
    for side, (px, py, along) in specs.items():
        z0, z1 = edge_extent(z, side)
        base = z0 - 2.0
        height = max(12.0, (z1 - base) + 8.0)
        if along == "x":
            write_wall_dae(shape_dir / f"tb_wall_{side}.dae", -0.3, 0.3, 0.0, 4096.0, height)
            pos = [px, 0.0, round(base, 3)]
        else:
            write_wall_dae(shape_dir / f"tb_wall_{side}.dae", 0.0, 4096.0, -0.3, 0.3, height)
            pos = [0.0, py, round(base, 3)]
        rows.append(
            {
                "class": "TSStatic",
                "name": f"tb_wall_{side}",
                "persistentId": uid(),
                "__parent": "edge",
                "position": pos,
                "rotationMatrix": [1, 0, 0, 0, 1, 0, 0, 0, 1],
                "shapeName": f"/levels/turkey_bay/art/shapes/tb_wall_{side}.dae",
                "isRenderEnabled": False,
                "collisionType": "Collision Mesh",
                "decalType": "Collision Mesh",
            }
        )
        info[side] = {"z_min": round(z0, 2), "z_max": round(z1, 2), "base": round(base, 2), "height": round(height, 2)}
    dest = LEVEL / "main/MissionGroup/edge/items.level.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("w") as f:
        for row in rows:
            f.write(json.dumps(row, separators=(",", ":")) + "\n")
    return info


def decal_row(name: str, nodes: list[list[float]], material: str, priority: int, drivability: float) -> dict:
    return {
        "class": "DecalRoad",
        "name": name,
        "persistentId": uid(),
        "__parent": "roads",
        "position": nodes[0][:3],
        "improvedSpline": True,
        "smoothness": 0.2,
        "detail": 0.5,
        "material": material,
        "textureLength": 10,
        "renderPriority": priority,
        "drivability": drivability,
        "autoLanes": False,
        "autoJunction": True,
        "overObjects": False,
        "startEndFade": [0, 0],
        "distanceFade": [1600, 400],
        "decalBias": 0.03,
        "nodes": nodes,
    }


def nodes_of(z: np.ndarray, pts: list[tuple[float, float, float]]) -> list[list[float]]:
    nodes = []
    for x, y, width in pts:
        ix = min(SIZE - 1, max(0, int(round(x))))
        iy = min(SIZE - 1, max(0, int(round(y))))
        nodes.append([round(x, 3), round(y, 3), round(float(z[iy, ix]), 3), round(width, 2)])
    return nodes


def append_roads(rows: list[dict]) -> None:
    path = LEVEL / "main/MissionGroup/roads/items.level.json"
    text = path.read_text()
    if not text.endswith("\n"):
        text += "\n"
    extra = "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows)
    tmp = path.with_suffix(".json.pass3tmp")
    tmp.write_text(text + extra)
    os.replace(tmp, path)


def thin_forest(clear: np.ndarray, add: np.ndarray, z_new: np.ndarray) -> dict:
    forest_dir = LEVEL / "forest"
    removed = 0
    lifted = 0
    kept = 0
    for path in sorted(forest_dir.glob("*.forest4.json")):
        tmp = path.with_suffix(".json.pass3tmp")
        with path.open() as src, tmp.open("w") as dst:
            for line in src:
                raw = line.strip()
                if not raw:
                    continue
                row = json.loads(raw)
                pos = row.get("pos") or [0, 0, 0]
                x, y = float(pos[0]), float(pos[1])
                ix = min(SIZE - 1, max(0, int(round(x))))
                iy = min(SIZE - 1, max(0, int(round(y))))
                if 0 <= x < SIZE and 0 <= y < SIZE and clear[iy, ix]:
                    removed += 1
                    continue
                if add[iy, ix] > 0.02:
                    pos[2] = round(float(z_new[iy, ix]), 3)
                    row["pos"] = pos
                    lifted += 1
                dst.write(json.dumps(row, separators=(",", ":")) + "\n")
                kept += 1
        os.replace(tmp, path)
    return {"removed": removed, "lifted": lifted, "kept": kept}


def camera_behind(x, y, dx, dy, z, back=8.0, ahead=22.0) -> dict:
    length = math.hypot(dx, dy) or 1.0
    fx, fy = dx / length, dy / length
    ex, ey = x - fx * back, y - fy * back
    lx, ly = x + fx * ahead, y + fy * ahead
    eix = min(SIZE - 1, max(0, int(round(ex))))
    eiy = min(SIZE - 1, max(0, int(round(ey))))
    lix = min(SIZE - 1, max(0, int(round(lx))))
    liy = min(SIZE - 1, max(0, int(round(ly))))
    return {
        "ex": round(ex, 2),
        "ey": round(ey, 2),
        "ez": round(float(z[eiy, eix]) + 1.8, 2),
        "lx": round(lx, 2),
        "ly": round(ly, 2),
        "lz": round(float(z[liy, lix]) + 0.7, 2),
    }


def refresh_decal_z(rows: list[dict], z_new: np.ndarray) -> None:
    for row in rows:
        for node in row["nodes"]:
            ix = min(SIZE - 1, max(0, int(round(node[0]))))
            iy = min(SIZE - 1, max(0, int(round(node[1]))))
            node[2] = round(float(z_new[iy, ix]), 3)
        row["position"] = row["nodes"][0][:3]


def _best_gravel_point(roads_out: list[dict], z: np.ndarray) -> dict | None:
    best = None
    for road in roads_out:
        for pts in road["parts"]:
            if len(pts) < 2:
                continue
            for i, (x, y, width) in enumerate(pts):
                if x < 40 or y < 40 or x > SIZE - 40 or y > SIZE - 40:
                    continue
                zz = float(z[int(round(y)), int(round(x))])
                if zz < 2.0:
                    continue
                j = min(len(pts) - 1, i + 1)
                score = zz
                if best is None or score > best["score"]:
                    best = {
                        "x": x,
                        "y": y,
                        "z": zz,
                        "dx": pts[j][0] - x,
                        "dy": pts[j][1] - y,
                        "width": width,
                        "score": score,
                        "road": road["key"],
                    }
    return best


def pick_gravel_point(roads_out: list[dict], z: np.ndarray) -> dict:
    preferred = [r for r in roads_out if r["key"] == "68/80-A"]
    others = [r for r in roads_out if r["key"] != "68/80-A"]
    best = _best_gravel_point(preferred, z) or _best_gravel_point(others, z)
    if best is None:
        raise SystemExit("no dry gravel sample")
    best.pop("score")
    return best


def pick_edge_point(pool: np.ndarray, z: np.ndarray, add: np.ndarray) -> dict:
    choice = None
    for x in range(2200, 3400, 8):
        if pool[0, x] or pool[12, x]:
            continue
        if float(z[0, x]) < 2.0 or float(z[16, x]) < 2.0:
            continue
        if float(add[2, x]) < 1.5:
            continue
        choice = x
        if 2500 <= x <= 2900:
            break
    if choice is None:
        raise SystemExit("no land south edge for the wall test")
    x = choice
    return {
        "x": float(x),
        "y": 16.0,
        "z": float(z[16, x]),
        "berm_m": round(float(add[2, x]), 3),
        "edge_z": round(float(z[0, x]), 3),
    }


def write_test_lua(z: np.ndarray, gravel: dict, edge: dict) -> None:
    spawn_cam = camera_behind(SPAWN[0], SPAWN[1], 0.0, 1.0, z)
    gravel_cam = camera_behind(gravel["x"], gravel["y"], gravel["dx"], gravel["dy"], z)
    shore = {"ex": 863.0, "ey": 1848.0, "lx": 811.0, "ly": 1848.0, "lz": 0.75}
    shore["ez"] = round(float(z[1848, 863]) + 1.8, 2)
    ex = edge["x"]
    overview_ez = round(float(z[700, 2500]) + 520.0, 2)
    edge_ez = round(float(z[30, int(ex)]) + 2.2, 2)
    edge_lz = round(float(z[4, int(ex)]) + 1.2, 2)
    body = f"""-- Temporary pass 3 load test. Removed after the run.
local M = {{}}
local logTag = 'pass3'
local state = 'wait_vehicle'
local acc = 0
local clock = 0
local samples = {{}}
local shot_wait = 0
local armed = false
local drive_min_y = 9999
local drive_start_y = nil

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

local function log_vehicle(tag)
  local veh = vehicle()
  if not veh then
    logf('VEHICLE ' .. tag .. ' missing')
    return
  end
  local pos = veh:getPosition()
  local tz = core_terrain.getTerrainHeight(pos) or 0
  logf(string.format('VEHICLE %s x=%.2f y=%.2f z=%.2f terrain=%.2f delta=%.2f jbeam=%s',
    tag, pos.x, pos.y, pos.z, tz, pos.z - tz, tostring(veh:getJBeamFilename())))
end

local function face(ex, ey, ez, lx, ly, lz)
  commands.setFreeCamera()
  local dir = vec3(lx - ex, ly - ey, lz - ez)
  dir:normalize()
  local q = quatFromDir(dir, vec3(0, 0, 1))
  core_camera.setPosRot(0, ex, ey, ez, q.x, q.y, q.z, q.w)
end

local function put(x, y, z, qx, qy, qz, qw)
  local veh = vehicle()
  if not veh then return end
  veh:setPosRot(x, y, z + 1.4, qx or 0, qy or 0, qz or 0, qw or 1)
  commands.setGameCamera()
end

local function shoot(name, ex, ey, ez, lx, ly, lz)
  face(ex, ey, ez, lx, ly, lz)
  logf('SHOT ' .. name)
  screenshot.doScreenshot(nil, nil, 'screenshots/pass3_' .. name, 'jpg')
end

local function hold_park()
  local veh = vehicle()
  if not veh then return end
  veh:queueLuaCommand("input.event('throttle', 0, 2)")
  veh:queueLuaCommand("input.event('brake', 1, 2)")
  veh:queueLuaCommand("input.event('parkingbrake', 1, 2)")
end

local function ground_dump()
  local veh = vehicle()
  if not veh then return end
  veh:queueLuaCommand([=[
local materials = particles.getMaterialsParticlesTable()
local parts = {{}}
for i, wd in ipairs(wheels.wheels) do
  local m1 = materials[wd.contactMaterialID1]
  local m2 = materials[wd.contactMaterialID2]
  parts[#parts+1] = i .. '=' .. (m1 and m1.name or 'none') .. '/' .. (m2 and m2.name or 'none')
end
obj:queueGameEngineLua('log("I","pass3","GROUND ' .. table.concat(parts, ' ') .. '")')
]=])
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
        local pos = o:getPosition()
        logf(string.format('WALL %s pos=%.2f,%.2f,%.2f', name, pos.x, pos.y, pos.z))
      end
    end
  end
  logf('WALLS armed=' .. tostring(n))
end

local function onClientPreStartMission(levelPath)
  logf('prestart ' .. tostring(levelPath))
end

local function onUpdate(dtReal, dtSim, dtRaw)
  local dt = dtRaw or dtReal or 0
  if dt < 0 then dt = 0 end
  acc = acc + dt
  clock = clock + dt
  if state == 'done' then return end
  if clock > 240 then
    logf('RESULT fail timeout ' .. state)
    state = 'done'
    shutdown(1)
    return
  end
  local veh = vehicle()

  if state == 'wait_vehicle' then
    if veh then
      logf('vehicle appeared')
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
    if acc > 6 then
      log_vehicle('spawn')
      state = 'sample_spawn'
      acc = 0
      samples = {{}}
    end
    return
  end

  if state == 'sample_spawn' or state == 'sample_woods' or state == 'sample_gravel' then
    samples[#samples + 1] = dt * 1000
    if acc > 4 then
      if state == 'sample_spawn' then
        dump_frame('spawn')
        state = 'shot_spawn'
        shot_wait = 0
        shoot('spawn', {spawn_cam['ex']}, {spawn_cam['ey']}, {spawn_cam['ez']}, {spawn_cam['lx']}, {spawn_cam['ly']}, {spawn_cam['lz']})
      elseif state == 'sample_woods' then
        dump_frame('woods_a')
        log_vehicle('woods_a')
        put({gravel['x']:.2f}, {gravel['y']:.2f}, {gravel['z']:.2f}, 0, 0, 0, 1)
        hold_park()
        state = 'settle_gravel'
        acc = 0
      else
        dump_frame('gravel')
        ground_dump()
        log_vehicle('gravel')
        state = 'shot_gravel'
        shot_wait = 0
        shoot('gravel', {gravel_cam['ex']}, {gravel_cam['ey']}, {gravel_cam['ez']}, {gravel_cam['lx']}, {gravel_cam['ly']}, {gravel_cam['lz']})
      end
    end
    return
  end

  if state == 'shot_spawn' or state == 'shot_gravel' or state == 'shot_shore' or state == 'shot_overview' or state == 'shot_edge' then
    shot_wait = shot_wait + dt
    if shot_wait < 3.2 then return end
    if state == 'shot_spawn' then
      put({WOODS_A[0]:.3f}, {WOODS_A[1]:.3f}, {float(z[int(round(WOODS_A[1])), int(round(WOODS_A[0]))]):.2f}, 0, 0, 0, 1)
      state = 'settle_woods'
      acc = 0
    elseif state == 'shot_gravel' then
      state = 'shot_shore'
      shot_wait = 0
      shoot('shore', {shore['ex']}, {shore['ey']}, {shore['ez']}, {shore['lx']}, {shore['ly']}, {shore['lz']})
    elseif state == 'shot_shore' then
      state = 'shot_overview'
      shot_wait = 0
      shoot('overview', 2500, 700, {overview_ez}, 1600, 2100, 20)
    elseif state == 'shot_overview' then
      state = 'shot_edge'
      shot_wait = 0
      shoot('edge', {ex:.2f}, 30, {edge_ez}, {ex:.2f}, 4, {edge_lz})
    else
      put({ex:.2f}, 16, {edge['z']:.2f}, 0, 0, 1, 0)
      state = 'settle_edge'
      acc = 0
    end
    return
  end

  if state == 'settle_woods' then
    if acc > 5 then
      state = 'sample_woods'
      acc = 0
      samples = {{}}
    end
    return
  end

  if state == 'settle_gravel' then
    if acc > 6 then
      hold_park()
      ground_dump()
      state = 'sample_gravel'
      acc = 0
      samples = {{}}
    end
    return
  end

  if state == 'settle_edge' then
    if acc > 2 then
      local pos = veh and veh:getPosition()
      drive_start_y = pos and pos.y or 16
      drive_min_y = drive_start_y
      logf(string.format('EDGE start x=%.2f y=%.2f z=%.2f', pos and pos.x or 0, drive_start_y, pos and pos.z or 0))
      local ray = castRay(vec3({ex:.2f}, 12, {edge['z'] + 1.5:.2f}), vec3({ex:.2f}, -2, {edge['z'] + 1.5:.2f}), false, false)
      if ray and ray.pt then
        logf(string.format('RAY hit x=%.2f y=%.2f z=%.2f', ray.pt.x, ray.pt.y, ray.pt.z))
      else
        logf('RAY miss')
      end
      if veh then
        veh:queueLuaCommand("electrics.setIgnitionLevel(2)")
        veh:queueLuaCommand("drivetrain.shiftToGear(2)")
      end
      state = 'drive_edge'
      acc = 0
    end
    return
  end

  if state == 'drive_edge' then
    if veh then
      veh:queueLuaCommand("input.event('parkingbrake', 0, 2)")
      veh:queueLuaCommand("input.event('brake', 0, 2)")
      veh:queueLuaCommand("input.event('throttle', 1, 2)")
      local pos = veh:getPosition()
      if pos.y < drive_min_y then drive_min_y = pos.y end
      if acc > 10 then
        logf(string.format('EDGE end x=%.2f y=%.2f z=%.2f min_y=%.2f start_y=%.2f',
          pos.x, pos.y, pos.z, drive_min_y, drive_start_y or -1))
        local stopped = drive_min_y > 0.15 and (drive_start_y - drive_min_y) > 3
        logf(stopped and 'EDGE stop ok' or 'EDGE stop check')
        logf('RESULT ok')
        state = 'done'
        shutdown(0)
      end
    end
    return
  end
end

M.onClientPreStartMission = onClientPreStartMission
M.onUpdate = onUpdate
return M
"""
    out = ROOT / "src/pass3_mainLevel.lua"
    out.write_text(body)
    print("wrote", out, flush=True)


def repaint_layers() -> None:
    """Rewrite material indexes only. Heights, forest, decals, and the wall stay."""
    print("repaint layers", flush=True)
    height, layer_now, names = read_ter(LEVEL / "theTerrain.ter")
    if names != BASE_NAMES + NEW_NAMES:
        raise SystemExit(f"unexpected materials {names}")
    keep_gravel = layer_now == MAT_GRAVEL
    keep_packed = layer_now == MAT_PACKED
    keep_asphalt = layer_now == MAT_ASPHALT
    land = load_world(ROOT / "data/processed/landcover.tif")
    canopy = load_world(ROOT / "data/processed/canopy_height_1m.tif").astype(np.float32)
    density = load_world(ROOT / "data/processed/tree_density_16m.tif").astype(np.float32)
    dens = np.repeat(np.repeat(density, 16, axis=0), 16, axis=1)
    del density
    z = u16_to_z(height)
    below = z < WATER_Z
    pool = below | (land == 4)
    canopy_tall = np.isfinite(canopy) & (canopy >= 3.0)
    del canopy
    gy, gx = np.gradient(z)
    slope = np.degrees(np.arctan(np.hypot(gx, gy))).astype(np.float32)
    del gx, gy
    layer = np.full((SIZE, SIZE), MAT_FOREST, np.uint8)
    grass = (land == 2) & ~canopy_tall & ~below
    dirt = (land == 3) & ~canopy_tall & (dens < 30.0) & ~below
    layer[grass] = MAT_GRASS
    layer[dirt] = MAT_DIRT
    layer[dirt & ~below & (slope >= 42.0)] = MAT_ROCK
    del slope
    dist_dry = ndimage.distance_transform_edt(below)
    layer[below & (dist_dry <= 14.0)] = MAT_SAND
    layer[below & (dist_dry > 14.0)] = MAT_MUD
    layer[(land == 4) & ~below & ~canopy_tall & (dens < 40.0)] = MAT_SAND
    del dist_dry, land, dens, canopy_tall
    layer[keep_packed & ~pool] = MAT_PACKED
    layer[keep_gravel & ~pool] = MAT_GRAVEL
    layer[keep_asphalt & ~pool] = MAT_ASPHALT
    if not np.array_equal(height, read_ter(LEVEL / "theTerrain.ter")[0]):
        raise SystemExit("height changed during repaint setup")
    write_ter(LEVEL / "theTerrain.ter", height, layer, names)
    check_h, check_l, check_names = read_ter(LEVEL / "theTerrain.ter")
    if not np.array_equal(check_h, height) or not np.array_equal(check_l, layer) or check_names != names:
        raise SystemExit("repaint readback mismatch")
    counts = {names[i]: int((layer == i).sum()) for i in range(len(names))}
    print("counts", counts, flush=True)

    # Move the driving sample off the US 68 intersection onto Fenton Lake Access.
    doc = json.loads((ROOT / "data/processed/trails_and_roads.geojson").read_text())
    guide = []
    for feat in doc["features"]:
        props = feat.get("properties") or {}
        if props.get("kind") == "mvum_road" and str(props.get("trail_number") or "").strip() == "68/80-A":
            geom = feat.get("geometry") or {}
            if geom.get("type") == "LineString":
                guide.extend(local_lines(geom.get("coordinates") or []))
    guide_geom = unary_union([LineString(line) for line in guide if len(line) >= 2])
    best = None
    roads = (LEVEL / "main/MissionGroup/roads/items.level.json").read_text().splitlines()
    for line in roads:
        if "tb_gravel_" not in line:
            continue
        row = json.loads(line)
        nodes = row["nodes"]
        for i, node in enumerate(nodes):
            x, y = float(node[0]), float(node[1])
            if guide_geom.distance(Point(x, y)) > 12.0:
                continue
            ix = int(round(x))
            iy = int(round(y))
            if not (0 <= ix < SIZE and 0 <= iy < SIZE):
                continue
            if layer[iy, ix] != MAT_GRAVEL:
                continue
            zz = float(z[iy, ix])
            if zz < 3.0 or x < 40 or y < 40 or x > SIZE - 40 or y > SIZE - 40:
                continue
            # Mid-slope, not the highway crest and not the boat ramp.
            score = -abs(zz - 6.0)
            if best is None or score > best["score"]:
                j = min(len(nodes) - 1, i + 1)
                best = {
                    "x": x,
                    "y": y,
                    "z": zz,
                    "dx": float(nodes[j][0]) - x,
                    "dy": float(nodes[j][1]) - y,
                    "width": float(node[3]),
                    "score": score,
                    "road": "68/80-A",
                }
    if best is None:
        raise SystemExit("no mid-slope gravel sample on 68/80-A")
    best.pop("score")
    print("gravel point", best, flush=True)
    stats_path = ROOT / "src/pass3_build_stats.json"
    stats = json.loads(stats_path.read_text())
    stats["layer_counts"] = counts
    stats["gravel_test"] = {k: (round(v, 3) if isinstance(v, float) else v) for k, v in best.items()}
    stats["repaint"] = "sand within 14 m of shore, mud beyond; grass where land cover is open and canopy is under 3 m"
    stats_path.write_text(json.dumps(stats, indent=2) + "\n")
    edge = stats["edge_test"]
    write_test_lua(z, best, edge)
    print("repaint done", flush=True)


def main() -> None:
    marker = LEVEL / "pass3.applied"
    if marker.exists():
        raise SystemExit(f"pass 3 already applied ({marker}). Restore backups/level-pass2b before a second run.")
    if not (BACKUP_LEVEL / "theTerrain.ter").exists():
        raise SystemExit(f"missing backup {BACKUP_LEVEL}")
    roads_path = LEVEL / "main/MissionGroup/roads/items.level.json"
    if "tb_gravel_" in roads_path.read_text():
        raise SystemExit("tb_gravel decals already exist. Restore the backup before a second run.")

    print("read ter", flush=True)
    height, layer_old, names = read_ter(LEVEL / "theTerrain.ter")
    backup_h, _, backup_names = read_ter(BACKUP_LEVEL / "theTerrain.ter")
    if names != BASE_NAMES or backup_names != BASE_NAMES:
        raise SystemExit(f"unexpected materials live={names} backup={backup_names}")
    if not np.array_equal(height, backup_h):
        raise SystemExit("live heights already differ from the pass 2b backup. Restore before running.")
    del backup_h

    print("rasters", flush=True)
    land = load_world(ROOT / "data/processed/landcover.tif")
    canopy = load_world(ROOT / "data/processed/canopy_height_1m.tif").astype(np.float32)
    density = load_world(ROOT / "data/processed/tree_density_16m.tif").astype(np.float32)
    if land.shape != (SIZE, SIZE) or canopy.shape != (SIZE, SIZE):
        raise SystemExit(f"raster shape land={land.shape} canopy={canopy.shape}")
    if density.shape != (256, 256):
        raise SystemExit(f"density shape {density.shape}")
    dens = np.repeat(np.repeat(density, 16, axis=0), 16, axis=1)
    del density
    z = u16_to_z(height)
    below = z < WATER_Z
    pool = below | (land == 4)
    canopy_tall = np.isfinite(canopy) & (canopy >= 3.0)
    del canopy

    print("paint base", flush=True)
    gy, gx = np.gradient(z)
    slope = np.degrees(np.arctan(np.hypot(gx, gy))).astype(np.float32)
    del gx, gy
    layer = np.full((SIZE, SIZE), MAT_FOREST, np.uint8)
    # 1 m canopy decides a clearing. The 16 m density grid would paint those
    # openings as woods because neighboring stems fall in the same cell.
    grass = (land == 2) & ~canopy_tall & ~below
    dirt = (land == 3) & ~canopy_tall & (dens < 30.0) & ~below
    really_bare = dirt.copy()
    layer[grass] = MAT_GRASS
    layer[dirt] = MAT_DIRT
    # Bare ground here is rarely a cliff. Keep the few steep cuts, unsmoothed,
    # so a 2 m opening does not erase them.
    rock = really_bare & ~below & (slope >= 42.0)
    layer[rock] = MAT_ROCK
    del slope
    print("shore distance", flush=True)
    # edt(below) is the distance to the nearest dry cell. edt(~below) is the
    # opposite and is 0 on the water itself.
    dist_dry = ndimage.distance_transform_edt(below)
    sand = below & (dist_dry <= 14.0)
    mud = below & ~sand
    above_sand = (land == 4) & ~below & ~canopy_tall & (dens < 40.0)
    layer[sand] = MAT_SAND
    layer[mud] = MAT_MUD
    layer[above_sand] = MAT_SAND
    del dist_dry, dens, canopy_tall
    packed = (layer_old == MAT_PACKED) & ~pool
    layer[packed] = MAT_PACKED
    print(f"packed restored {int(packed.sum())}", flush=True)

    print("roads", flush=True)
    doc = json.loads((ROOT / "data/processed/trails_and_roads.geojson").read_text())
    roads, maybe = collect_roads(doc)
    selected_lines = []
    for row in roads.values():
        if row["role"] == "gravel":
            selected_lines.extend(row["lines"])
    for extra in maybe:
        if near_selected(extra["lines"], selected_lines, 10.0):
            print(f"skip {extra['key']}: within 10 m of a selected road", flush=True)
            continue
        roads[extra["key"]] = {
            "key": extra["key"],
            "name": extra["name"],
            "role": "gravel",
            "lot": False,
            "lines": extra["lines"],
        }
        print(f"include {extra['key']}", flush=True)

    gravel_mask = np.zeros((SIZE, SIZE), np.bool_)
    asphalt_mask = np.zeros((SIZE, SIZE), np.bool_)
    road_stats = []
    decal_rows = []
    decal_i = 0
    built_parts = []
    for key in sorted(roads, key=lambda k: (roads[k]["role"], k)):
        row = roads[key]
        km = round(line_km(row["lines"]), 3)
        parts_out = []
        offsets = []
        widths = []
        if row["role"] == "gravel":
            for line in row["lines"]:
                snapped, med_off = snap_line(z, line)
                offsets.append(med_off)
                wide = with_widths(z, land, snapped, row["lot"])
                widths.extend(p[2] for p in wide)
                for part in split_dry(z, land, wide):
                    paint_polyline(gravel_mask, part)
                    parts_out.append(part)
                    for chunk in chunk_nodes(part, CHUNK):
                        if len(chunk) < 2:
                            continue
                        decal_i += 1
                        decal_rows.append(
                            decal_row(
                                f"tb_gravel_{decal_i:05d}",
                                nodes_of(z, chunk),
                                "tb_gravel_road",
                                12,
                                1.0,
                            )
                        )
        else:
            width = 12.0 if key == "US68" else 8.0
            for line in row["lines"]:
                dense = densify(line, 4.0)
                wide = [(x, y, width) for x, y in dense]
                dry = []
                for part in split_dry(z, land, wide):
                    paint_polyline(asphalt_mask, part)
                    dry.append(part)
                parts_out.extend(dry)
        stat = {
            "key": key,
            "name": row["name"],
            "role": row["role"],
            "lot": row["lot"],
            "km": km,
            "median_abs_snap_m": round(float(np.median(offsets)) if offsets else 0.0, 2),
            "width_m_median": round(float(np.median(widths)) if widths else (12.0 if key == "US68" else 8.0), 2),
            "decal_parts": len(parts_out),
        }
        road_stats.append(stat)
        if row["role"] == "gravel":
            built_parts.append({"key": key, "name": row["name"], "parts": parts_out})
        print(
            f"{row['role']} {key} {row['name']} km={km} snap={stat['median_abs_snap_m']} width={stat['width_m_median']}",
            flush=True,
        )

    print("lots", flush=True)
    dist_road = ndimage.distance_transform_edt(~gravel_mask)
    lots = really_bare & ~pool & (dist_road > 0) & (dist_road <= 12.0)
    gravel_mask |= lots
    gravel_mask &= ~pool
    asphalt_mask &= ~pool
    # Paved roads keep asphalt where they cross a gravel apron.
    layer[gravel_mask] = MAT_GRAVEL
    layer[asphalt_mask] = MAT_ASPHALT
    clear = ndimage.binary_dilation(gravel_mask, structure=disk(1.0))
    print(
        f"gravel_cells={int(gravel_mask.sum())} lots={int(lots.sum())} asphalt_cells={int(asphalt_mask.sum())} decals={len(decal_rows)}",
        flush=True,
    )
    del dist_road, lots, really_bare, layer_old

    print("berm", flush=True)
    add = berm_add(pool)
    # The .ter max is just under 91 m. A few high edge cells cannot take the full mound.
    room = (65535 - height.astype(np.int32)).astype(np.float32) * (MAX_HEIGHT / 65536.0) - 0.02
    capped = (add > 0.02) & (add > room)
    add = np.minimum(add, np.maximum(room, 0.0))
    print(f"berm clamped_to_format={int(capped.sum())}", flush=True)
    delta = np.rint(add * (65536.0 / MAX_HEIGHT)).astype(np.int32)
    new_h = height.astype(np.int32) + delta
    new_h = np.clip(new_h, 0, 65535).astype(np.uint16)
    if not np.array_equal(new_h[BAND : SIZE - BAND, BAND : SIZE - BAND], height[BAND : SIZE - BAND, BAND : SIZE - BAND]):
        raise SystemExit("interior height changed")
    unchanged = add <= 0
    if not np.array_equal(new_h[unchanged], height[unchanged]):
        raise SystemExit("height changed where the berm is zero")
    z_new = u16_to_z(new_h)
    # Decal nodes were sampled on the pre-berm grid. Roads sit inland, so that z matches.
    print(
        f"berm max={float(add.max()):.2f} cells={int((add > 0.02).sum())} mean_on={float(add[add > 0.02].mean()):.2f}",
        flush=True,
    )

    names = BASE_NAMES + NEW_NAMES
    print("materials", flush=True)
    retarget_materials()
    print("write ter", flush=True)
    write_ter(LEVEL / "theTerrain.ter", new_h, layer, names)
    check_h, check_l, check_names = read_ter(LEVEL / "theTerrain.ter")
    if check_names != names or not np.array_equal(check_h, new_h) or not np.array_equal(check_l, layer):
        raise SystemExit("ter readback mismatch")
    del check_h, check_l
    update_terrain_json(names)
    append_roads(decal_rows)
    refresh_decal_z(decal_rows, z_new)
    print("forest", flush=True)
    forest_info = thin_forest(clear, add, z_new)
    print("forest", forest_info, flush=True)
    print("edge", flush=True)
    edge_info = write_edge(z_new)
    counts = {names[i]: int((layer == i).sum()) for i in range(len(names))}
    gravel_pt = pick_gravel_point(built_parts, z_new)
    edge_pt = pick_edge_point(pool, z_new, add)
    print("gravel point", gravel_pt, flush=True)
    print("edge point", edge_pt, flush=True)
    stats = {
        "landcover": "data/processed/landcover.tif (NAIP 2022 classes from src/03_imagery.py)",
        "canopy": "data/processed/canopy_height_1m.tif",
        "density": "data/processed/tree_density_16m.tif",
        "materials": {
            "tb_forest_floor": "DIRT, jungle base, ECU t_forest_ground_02 detail, macro 0.04",
            "tb_grass": "GRASS",
            "tb_dirt": "DIRT",
            "tb_gravel": "GRAVEL",
            "tb_rock": "ROCK",
            "tb_packed_trail": "GRAVEL",
            "tb_sand": "SAND",
            "tb_mud": "MUD",
            "tb_asphalt": "ASPHALT",
        },
        "layer_counts": counts,
        "roads": road_stats,
        "gravel_decals": len(decal_rows),
        "gravel_cells": int(gravel_mask.sum()),
        "asphalt_cells": int(asphalt_mask.sum()),
        "berm_max_m": round(float(add.max()), 3),
        "berm_cells": int((add > 0.02).sum()),
        "berm_clamped_cells": int(capped.sum()),
        "edge": edge_info,
        "forest": forest_info,
        "gravel_test": {k: (round(v, 3) if isinstance(v, float) else v) for k, v in gravel_pt.items()},
        "edge_test": edge_pt,
        "overview_camera": {
            "ex": 2500.0,
            "ey": 700.0,
            "ez": round(float(z_new[700, 2500]) + 520.0, 2),
            "lx": 1600.0,
            "ly": 2100.0,
            "lz": 20.0,
        },
        "interior_height_unchanged": True,
    }
    (ROOT / "src/pass3_build_stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    write_test_lua(z_new, gravel_pt, edge_pt)
    marker.write_text("pass3\n")
    print("done", flush=True)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--repaint":
        repaint_layers()
    else:
        main()

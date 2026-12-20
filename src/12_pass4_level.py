#!/usr/bin/env python3
"""Pass 4: winter-pool shoreline, charted lake bed, ground cleanup, minimap.

Edits the unpacked turkey_bay level in place. Land at or above the 354.5 ft
waterline keeps its lidar height, including the pass 3 berm. The artificial
flat bed pass 2a dropped to 0.08 m is the only surface that is reshaped.
Refuses to run twice. Restore backups/level-pass3 before a second run.
"""

from __future__ import annotations

import json
import math
import os
import struct
import uuid
import zipfile
from pathlib import Path

from common import ROOT, beamng_game, beamng_level

import numpy as np
import rasterio
from PIL import Image
from pyproj import Transformer
from scipy import ndimage
from scipy.spatial import cKDTree
from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union

LEVEL = beamng_level()
BACKUP_LEVEL = ROOT / "backups/level-pass3/levels/turkey_bay"
GAME = beamng_game()
ECU_ZIP = GAME / "content/levels/east_coast_usa.zip"
TERRAIN_ZIP = GAME / "content/assets/materials/terrain.zip"

SIZE = 4096
MAX_HEIGHT = 91.0  # pass 3 and the lidar png: world z = u16 * 91 / 65536
U16_SCALE = 65536.0 / MAX_HEIGHT
# Samples cannot go below 0, and the ridges already use almost all of the 91 m.
# Drop the terrain object 20 m and raise maxHeight so world z on land stays put
# and the channel can sit about 17 m below the waterline.
TERRAIN_POS_Z = -20.0
MAX_HEIGHT_OUT = 112.0
Z_OFFSET = 107.0
FT = 0.304800609601219  # US survey foot, same factor as the DEM
ORIGIN_E = 400793.0
ORIGIN_N = 4066575.0
# Chart 7 sailing line, miles 41 to 44, in this level's meters. Mile 44 is
# inside the square. The rest of the channel lies west of the map.
CHANNEL_XY = np.array(
    [
        [-948.3, 4690.3],
        [-535.1, 3165.4],
        [-110.4, 1650.4],
        [332.1, 362.4],
        [559.6, -299.8],
    ],
    np.float64,
)
# 335 ft bottom contour on chart 7, about 27 m off this shore.
# At the 354.5 ft waterline that contour is 19.5 ft = 5.94 m deep.
CONTOUR_DIST_M = 27.0
CONTOUR_DEPTH_M = (354.5 - 335.0) * FT
DEPTH_FULL_M = 1.0

SPAWN = (2246.679, 573.240)
WOODS_A = (3012.869, 1704.29)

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
OLD_NAMES = NAMES[:9]
LOT_NUMBERS = {"167-D1", "167-D2"}
SQUARE = box(0.0, 0.0, float(SIZE - 1), float(SIZE - 1))
TO_UTM = Transformer.from_crs(4326, 26916, always_xy=True)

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


def uid() -> str:
    return str(uuid.uuid4())


def ft_to_z(feet: float) -> float:
    return feet * FT - Z_OFFSET


def u16_to_z(samples: np.ndarray) -> np.ndarray:
    return samples.astype(np.float32) * (MAX_HEIGHT / 65536.0)


def z_to_u16(z: np.ndarray) -> np.ndarray:
    raw = np.rint(np.asarray(z, np.float64) * U16_SCALE)
    return np.clip(raw, 0, 65535).astype(np.uint16)


def encode_world(world_z: np.ndarray) -> np.ndarray:
    local = np.asarray(world_z, np.float64) - TERRAIN_POS_Z
    raw = np.rint(local * (65536.0 / MAX_HEIGHT_OUT))
    if float(raw.min()) < 0 or float(raw.max()) > 65535:
        raise SystemExit(f"height encode out of range {float(raw.min())} {float(raw.max())}")
    return raw.astype(np.uint16)


def decode_world(samples: np.ndarray) -> np.ndarray:
    return samples.astype(np.float32) * np.float32(MAX_HEIGHT_OUT / 65536.0) + np.float32(TERRAIN_POS_Z)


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
    tmp = path.with_suffix(path.suffix + ".pass4tmp")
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


def load_orig_u16() -> np.ndarray:
    png = np.array(Image.open(ROOT / "terrain/heightmap_u16.png"))
    if png.shape != (SIZE, SIZE) or png.dtype != np.uint16:
        raise SystemExit(f"heightmap png {png.shape} {png.dtype}")
    return np.ascontiguousarray(png[::-1, :])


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


def walk(x0, y0, x1, y1, step=1.0):
    dx = x1 - x0
    dy = y1 - y0
    length = math.hypot(dx, dy)
    n = max(1, int(math.ceil(length / step)))
    for i in range(n + 1):
        t = i / n
        yield x0 + dx * t, y0 + dy * t, t


def sample_z(z: np.ndarray, x: float, y: float) -> float:
    if not (0 <= x < SIZE - 1 and 0 <= y < SIZE - 1):
        return float("nan")
    x0 = int(math.floor(x))
    y0 = int(math.floor(y))
    tx = x - x0
    ty = y - y0
    return float(
        z[y0, x0] * (1 - tx) * (1 - ty)
        + z[y0, x0 + 1] * tx * (1 - ty)
        + z[y0 + 1, x0] * (1 - tx) * ty
        + z[y0 + 1, x0 + 1] * tx * ty
    )


def half_rise(z: np.ndarray, x: float, y: float, px: float, py: float, cap: float) -> float | None:
    zc = sample_z(z, x, y)
    if not math.isfinite(zc):
        return None
    d = 1.0
    while d <= cap + 1e-6:
        zs = sample_z(z, x + px * d, y + py * d)
        if math.isfinite(zs) and zs - zc >= 0.45:
            return d
        d += 1.0
    return None


def road_width(z: np.ndarray, x: float, y: float, px: float, py: float, lot: bool) -> float:
    """Lidar bench only. Bare land cover does not widen the road."""
    cap = 9.0 if lot else 4.5
    left = half_rise(z, x, y, -px, -py, cap)
    right = half_rise(z, x, y, px, py, cap)
    if left is None and right is None:
        width = 8.0 if lot else 6.0
    else:
        hl = left if left is not None else (right or 3.0)
        hr = right if right is not None else (left or 3.0)
        width = hl + hr
    if lot:
        return float(min(12.0, max(7.0, width)))
    return float(min(8.0, max(5.0, width)))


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


def lot_union():
    doc = json.loads((ROOT / "data/processed/trails_and_roads.geojson").read_text())
    lines = []
    for feat in doc["features"]:
        props = feat.get("properties") or {}
        num = str(props.get("trail_number") or "").strip()
        name = str(props.get("name") or "").upper()
        if props.get("kind") != "mvum_road":
            continue
        if num not in LOT_NUMBERS and "PARKING" not in name and "CAMPING" not in name:
            continue
        geom = feat.get("geometry") or {}
        coords = geom.get("coordinates") or []
        if geom.get("type") == "LineString":
            lines.extend(local_lines(coords))
        elif geom.get("type") == "MultiLineString":
            for line in coords:
                lines.extend(local_lines(line))
    geoms = [LineString(line) for line in lines if len(line) >= 2]
    if not geoms:
        return None
    return unary_union(geoms)


def node_width(z: np.ndarray, nodes: list, i: int, lot: bool) -> float:
    x, y = float(nodes[i][0]), float(nodes[i][1])
    if i < len(nodes) - 1:
        tx = float(nodes[i + 1][0]) - x
        ty = float(nodes[i + 1][1]) - y
    else:
        tx = x - float(nodes[i - 1][0])
        ty = y - float(nodes[i - 1][1])
    length = math.hypot(tx, ty) or 1.0
    return road_width(z, x, y, -ty / length, tx / length, lot)


def retint_roads(z: np.ndarray) -> tuple[np.ndarray, np.ndarray, dict]:
    """Narrow gravel decals to the lidar bench and paint that width."""
    lots = lot_union()
    path = LEVEL / "main/MissionGroup/roads/items.level.json"
    lines = path.read_text().splitlines()
    gravel = np.zeros((SIZE, SIZE), np.bool_)
    lot_paint = np.zeros((SIZE, SIZE), np.bool_)
    center = np.zeros((SIZE, SIZE), np.bool_)
    changed = 0
    lot_decals = 0
    out_lines = []
    for line in lines:
        if not line.strip():
            continue
        row = json.loads(line)
        name = str(row.get("name") or "")
        if name.startswith("tb_gravel_") and row.get("nodes"):
            nodes = row["nodes"]
            mid = nodes[len(nodes) // 2]
            lot = False
            if lots is not None:
                lot = lots.distance(Point(float(mid[0]), float(mid[1]))) <= 18.0
            if lot:
                lot_decals += 1
            widths = [node_width(z, nodes, i, lot) for i in range(len(nodes))]
            for i, node in enumerate(nodes):
                if abs(float(node[3]) - widths[i]) > 0.05:
                    changed += 1
                node[3] = round(widths[i], 2)
            for a, b in zip(nodes, nodes[1:]):
                for x, y, t in walk(a[0], a[1], b[0], b[1], 1.0):
                    width = float(a[3]) + (float(b[3]) - float(a[3])) * t
                    stamp(gravel, x, y, cached_disk(max(0.5, width * 0.5)))
                    stamp(center, x, y, cached_disk(1.0))
                    if lot:
                        stamp(lot_paint, x, y, cached_disk(max(0.5, width * 0.5)))
            row["nodes"] = nodes
            row["position"] = nodes[0][:3]
        out_lines.append(json.dumps(row, separators=(",", ":")))
    tmp = path.with_suffix(".json.pass4tmp")
    tmp.write_text("\n".join(out_lines) + "\n")
    os.replace(tmp, path)
    info = {"width_nodes_changed": changed, "lot_decals": lot_decals, "gravel_cells": int(gravel.sum())}
    print("roads", info, flush=True)
    return gravel, center, lot_paint


def shore_profile(dist: np.ndarray) -> np.ndarray:
    """Depth below the water plane. 5.94 m at 27 m matches chart 7's 335 ft contour."""
    d = np.asarray(dist, np.float32)
    toe = 0.15 + 0.12 * d
    span = np.clip((d - 8.0) / (CONTOUR_DIST_M - 8.0), 0.0, 1.0)
    mid = 1.11 + (CONTOUR_DEPTH_M - 1.11) * (span * span * (3.0 - 2.0 * span))
    near = np.where(d < 8.0, toe, mid).astype(np.float32)
    extra = np.maximum(d - CONTOUR_DIST_M, 0.0)
    far = CONTOUR_DEPTH_M + 3.2 * (1.0 - np.exp(-extra / 90.0))
    return np.where(d < CONTOUR_DIST_M, near, far).astype(np.float32)


def channel_distance(mask: np.ndarray) -> np.ndarray:
    pts = []
    for a, b in zip(CHANNEL_XY, CHANNEL_XY[1:]):
        length = float(np.hypot(*(b - a)))
        n = max(1, int(length / 8.0))
        for i in range(n + 1):
            pts.append(a + (b - a) * (i / n))
    tree = cKDTree(np.asarray(pts, np.float64))
    dist = np.full((SIZE, SIZE), 4000.0, np.float32)
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return dist
    step = 750_000
    for i in range(0, len(xs), step):
        sl = slice(i, i + step)
        q = np.column_stack((xs[sl], ys[sl])).astype(np.float64)
        got = tree.query(q, workers=1)[0]
        dist[ys[sl], xs[sl]] = got.astype(np.float32)
    return dist


def carve_bed(live_h: np.ndarray, orig_z: np.ndarray, packed: np.ndarray, water_z: float) -> tuple[np.ndarray, np.ndarray, dict]:
    live_z = u16_to_z(live_h)
    below = orig_z < water_z
    # Real lidar just under the new waterline stays. The dropped 0.08 m bed does not.
    keep_toe = below & (orig_z >= 0.90) & (np.abs(live_z - orig_z) < 0.25)
    carve = below & ~keep_toe & ~packed
    print(
        f"carve cells={int(carve.sum())} toe_kept={int(keep_toe.sum())} packed_locked={int((below & packed).sum())}",
        flush=True,
    )
    dist = ndimage.distance_transform_edt(carve).astype(np.float32)
    print("channel distance", flush=True)
    dist_c = channel_distance(carve)
    depth = shore_profile(dist)
    depth = depth + (8.5 * np.exp(-((dist_c / 110.0) ** 2))).astype(np.float32)
    raw = (np.float32(water_z) - depth).astype(np.float32)
    target = live_z.copy()
    target[carve] = raw[carve]
    blurred = ndimage.gaussian_filter(target, 1.6)
    target[carve] = blurred[carve]
    # The first 10 m stays on the profile so the bank blur cannot dig or shelf it.
    pin = carve & (dist <= 10.0)
    target[pin] = raw[pin]
    target[carve] = np.minimum(target[carve], np.float32(water_z) - 0.08)
    # Keep the outer shelf inside the pass 3 wall, which starts near world z=-1.9.
    yy = np.arange(SIZE, dtype=np.float32)[:, None]
    xx = np.arange(SIZE, dtype=np.float32)[None, :]
    border = np.minimum(np.minimum(xx, yy), np.minimum((SIZE - 1) - xx, (SIZE - 1) - yy))
    edge = carve & (border < 18.0)
    edge_floor = -0.8 - border * 1.15
    target[edge] = np.maximum(target[edge], edge_floor[edge])
    target[carve] = np.minimum(target[carve], np.float32(water_z) - 0.08)
    low = float(target[carve].min()) if np.any(carve) else 0.0
    if low < TERRAIN_POS_Z + 0.5:
        raise SystemExit(f"bed {low:.2f} is below the terrain object range")

    if np.any(carve & (orig_z >= water_z)):
        raise SystemExit("carve crossed the lidar waterline")
    # Re-encode every cell. Locked land keeps its world z within one sample.
    new_h = encode_world(target)
    new_z = decode_world(new_h)
    moved = np.abs(new_z.astype(np.float64) - target.astype(np.float64))
    if float(moved[~carve].max()) > 0.002:
        raise SystemExit(f"locked world height moved {float(moved[~carve].max()):.4f} m")
    water_depth = np.clip(np.float32(water_z) - new_z, 0, None)
    bay = carve & (dist >= 40.0) & (dist <= 200.0) & (dist_c > 180.0)
    thalweg = carve & (dist_c <= 40.0)
    info = {
        "carve_cells": int(carve.sum()),
        "toe_kept": int(keep_toe.sum()),
        "depth_max_m": round(float(water_depth[carve].max()), 2) if np.any(carve) else 0,
        "bay_median_m": round(float(np.median(water_depth[bay])), 2) if np.any(bay) else None,
        "bay_cells": int(bay.sum()),
        "channel_median_m": round(float(np.median(water_depth[thalweg])), 2) if np.any(thalweg) else None,
        "channel_cells": int(thalweg.sum()),
        "contour_depth_m": round(CONTOUR_DEPTH_M, 2),
        "contour_dist_m": CONTOUR_DIST_M,
        "terrain_position_z": TERRAIN_POS_Z,
        "max_height_out": MAX_HEIGHT_OUT,
        "locked_roundtrip_m": round(float(moved[~carve].max()), 5),
    }
    print("bathymetry", info, flush=True)
    return new_h, new_z, carve, info


def component_keep(bare: np.ndarray, slope: np.ndarray, dist_trail: np.ndarray) -> np.ndarray:
    labels, n = ndimage.label(bare)
    if n == 0:
        return np.zeros_like(bare)
    flat = labels.ravel()
    sizes = np.bincount(flat)
    slope_sum = np.bincount(flat, weights=slope.ravel().astype(np.float64))
    dist_sum = np.bincount(flat, weights=dist_trail.ravel().astype(np.float64))
    mean_slope = np.zeros(n + 1, np.float64)
    mean_dist = np.zeros(n + 1, np.float64)
    nz = sizes > 0
    mean_slope[nz] = slope_sum[nz] / sizes[nz]
    mean_dist[nz] = dist_sum[nz] / sizes[nz]
    keep_id = np.zeros(n + 1, np.bool_)
    keep_id |= (sizes >= 500) & (mean_slope >= 7.0)
    keep_id |= (sizes >= 400) & (mean_dist <= 15.0)
    field = (mean_slope < 2.5) & (mean_dist > 30.0)
    keep_id &= ~field
    keep_id[0] = False
    return keep_id[labels]


def paint_layers(
    orig_z: np.ndarray,
    new_z: np.ndarray,
    old_layer: np.ndarray,
    carve: np.ndarray,
    water_z: float,
    summer_z: float,
    gravel: np.ndarray,
    center: np.ndarray,
    lot_paint: np.ndarray,
) -> tuple[np.ndarray, dict]:
    print("land cover", flush=True)
    land = load_world(ROOT / "data/processed/landcover.tif")
    canopy = load_world(ROOT / "data/processed/canopy_height_1m.tif").astype(np.float32)
    density = load_world(ROOT / "data/processed/tree_density_16m.tif").astype(np.float32)
    if density.shape != (256, 256):
        raise SystemExit(f"density shape {density.shape}")
    dens = np.repeat(np.repeat(density, 16, axis=1), 16, axis=0)
    del density
    tall = np.isfinite(canopy) & (canopy >= 3.0)
    del canopy
    packed = old_layer == MAT_PACKED
    asphalt = old_layer == MAT_ASPHALT
    below = orig_z < water_z
    print("shore zone", flush=True)
    low = orig_z <= summer_z
    labels, _n = ndimage.label(low)
    touch = np.unique(labels[below])
    shore = np.isin(labels, touch) & ~below & (orig_z >= water_z)
    del labels, low
    print(f"shore cells={int(shore.sum())}", flush=True)

    gy, gx = np.gradient(orig_z.astype(np.float32))
    slope = np.degrees(np.arctan(np.hypot(gx, gy))).astype(np.float32)
    del gx, gy

    trail_core = packed | center
    dist_trail = ndimage.distance_transform_edt(~trail_core).astype(np.float32)
    bare = (land == 3) & ~tall & (dens < 30.0) & ~below & ~shore
    near = bare & (dist_trail <= 10.0)
    print("bare components", flush=True)
    scars = component_keep(bare, slope, dist_trail)
    keep_dirt = near | (bare & scars)
    del scars, dens

    layer = np.full((SIZE, SIZE), MAT_FOREST, np.uint8)
    grass = (land == 2) & ~tall & ~below & ~shore
    layer[grass] = MAT_GRASS
    layer[keep_dirt] = MAT_DIRT
    layer[keep_dirt & (slope >= 42.0)] = MAT_ROCK

    # Exposed drawdown: mud at the water, clay on the banks, gravel on the flats.
    toe = shore & (orig_z < water_z + 0.40)
    clay = shore & ~toe & (slope >= 7.0)
    beach = shore & ~toe & ~clay
    layer[beach] = MAT_SHORE
    layer[clay] = MAT_CLAY
    layer[toe] = MAT_MUD

    wet = new_z < water_z
    dist_dry = ndimage.distance_transform_edt(wet)
    layer[wet & (dist_dry <= 8.0)] = MAT_MUD
    layer[wet & (dist_dry > 8.0)] = MAT_MUD
    # A few metres of sand on the underwater toe, then mud.
    layer[wet & (dist_dry <= 6.0)] = MAT_SAND
    layer[wet & (dist_dry > 6.0)] = MAT_MUD
    del dist_dry

    # Lots: bare ground within 5 m of the lot paint, not the old 12 m apron.
    dist_lot = ndimage.distance_transform_edt(~lot_paint)
    lot_extra = bare & (dist_lot > 0.0) & (dist_lot <= 5.0) & ~wet
    gravel = gravel | lot_extra
    gravel &= ~wet
    layer[gravel] = MAT_GRAVEL
    layer[asphalt & ~wet] = MAT_ASPHALT
    layer[packed] = MAT_PACKED

    counts = {NAMES[i]: int((layer == i).sum()) for i in range(len(NAMES))}
    old_counts = {OLD_NAMES[i]: int((old_layer == i).sum()) for i in range(len(OLD_NAMES))}
    info = {
        "before": old_counts,
        "after": counts,
        "shore_cells": int(shore.sum()),
        "shore_below_357": int((shore & (orig_z < ft_to_z(357.0))).sum()),
        "dirt_near_trail": int(near.sum()),
        "dirt_scars": int((keep_dirt & ~near).sum()),
        "lot_extra": int(lot_extra.sum()),
        "gravel_cells": int((layer == MAT_GRAVEL).sum()),
    }
    print("layers", info["after"], flush=True)
    return layer, shore, info


def zip_has(zf: zipfile.ZipFile, name: str) -> bool:
    return name in zf.namelist()


def read_zip_png(zf: zipfile.ZipFile, name: str) -> np.ndarray:
    return np.asarray(Image.open(zf.open(name)).convert("RGB"), np.float32)


def write_color_tile(pattern: np.ndarray, color: tuple[float, float, float], path: Path, seed: int) -> None:
    """2048 base color. The terrain texture set rejects any other base size."""
    tile = 2048
    img = pattern
    if img.shape[0] != tile:
        img = np.asarray(
            Image.fromarray(np.clip(img, 0, 255).astype(np.uint8)).resize((tile, tile), Image.Resampling.BOX),
            np.float32,
        )
    scale = np.clip(img / 128.0, 0.70, 1.30)
    rng = np.random.default_rng(seed)
    noise = ndimage.gaussian_filter(rng.standard_normal((512, 512)).astype(np.float32), 8.0)
    noise = np.repeat(np.repeat(noise, 4, axis=0), 4, axis=1)
    grain = 1.0 + 0.05 * (noise / (noise.std() + 1e-6))
    rgb = scale * grain[:, :, None] * np.array(color, np.float32)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8)).save(path)


def retarget_materials() -> None:
    """ECU grass shading, with a green color tile. Stock albedos are neutral gray."""
    path = LEVEL / "art/terrains/main.materials.json"
    mats = json.loads(path.read_text())
    art = LEVEL / "art/terrains"
    with zipfile.ZipFile(TERRAIN_ZIP) as tz:
        grass_pat = read_zip_png(tz, "assets/materials/terrain/grass/t_grass_02/t_grass_02_b.png")
        leaf_pat = read_zip_png(tz, "assets/materials/terrain/forest/t_forest_ground/t_forest_ground_b.png")
        dirt_pat = read_zip_png(tz, "assets/materials/terrain/soil/dirt_crumbly/t_dirt_crumbly_b.png")
        peb_name = "assets/materials/terrain/rock/t_pebbles/t_pebbles_b.png"
        if not zip_has(tz, peb_name):
            peb_name = "assets/materials/terrain/soil/t_gravel/t_gravel_b.png"
        peb_pat = read_zip_png(tz, peb_name)
    # Stock albedo tiles are near gray. These base colors carry the hue.
    # Grass stays grass, with a little fall yellow. Forest floor is leaf litter.
    write_color_tile(grass_pat, (78, 136, 48), art / "tb_grass_color.png", 4)
    write_color_tile(leaf_pat, (120, 72, 34), art / "tb_leaf_color.png", 7)
    write_color_tile(dirt_pat, (184, 84, 40), art / "tb_clay_color.png", 11)
    write_color_tile(peb_pat, (160, 146, 118), art / "tb_shore_color.png", 13)
    write_color_tile(dirt_pat, (80, 62, 44), art / "tb_mud_color.png", 17)

    # Base ao, normal, roughness, and height must be 2048. The texture set
    # rejects other sizes. Detail maps are 1024 and stay in the detail slots.
    jungle = "/levels/jungle_rock_island/art/terrains"
    for name in ("tb_grass", "tb_forest_floor", "tb_mud", "tb_shore_gravel", "tb_clay"):
        mat = mats[name]
        mat["aoBaseTex"] = f"{jungle}/t_terrain_base_ao.png"
        mat["aoBaseTexSize"] = 2048
        mat["normalBaseTex"] = f"{jungle}/t_terrain_base_nm.png"
        mat["normalBaseTexSize"] = 2048
        mat["roughnessBaseTex"] = f"{jungle}/t_terrain_base_r.png"
        mat["roughnessBaseTexSize"] = 2048
        mat["heightBaseTex"] = f"{jungle}/t_terrain_base_h.png"
        mat["heightBaseTexSize"] = 2048

    grass = mats["tb_grass"]
    grass["baseColorBaseTex"] = "/levels/turkey_bay/art/terrains/tb_grass_color.png"
    grass["baseColorBaseTexSize"] = 4
    grass["baseColorDetailTex"] = "/assets/materials/terrain/grass/t_grass_02/t_grass_02_b.png"
    grass["baseColorDetailStrength"] = [0.22, 0.10]
    grass["baseColorMacroTex"] = "/assets/materials/terrain/grass/t_macro_grass/t_macro_grass_b.png"
    grass["baseColorMacroStrength"] = [0.05, 0.06]
    grass["aoDetailTex"] = "/assets/materials/terrain/grass/t_grass_02/t_grass_02_ao.png"
    grass["normalDetailTex"] = "/assets/materials/terrain/grass/t_grass_02/t_grass_02_nm.png"
    grass["normalDetailStrength"] = [0.85, 0.15]
    grass["roughnessDetailTex"] = "/assets/materials/terrain/grass/t_grass_02/t_grass_02_r.png"
    grass["aoMacroTex"] = "/assets/materials/terrain/grass/t_macro_grass/t_macro_grass_ao.png"
    grass["normalMacroTex"] = "/assets/materials/terrain/grass/t_macro_grass/t_macro_grass_nm.png"
    grass["normalMacroStrength"] = [0.15, 0.2]
    grass["roughnessMacroTex"] = "/assets/materials/terrain/grass/t_macro_grass/t_macro_grass_r.png"
    grass["roughnessMacroStrength"] = [0.1, 0.15]
    grass["groundmodelName"] = "GRASS"
    grass["annotation"] = "GRASS"

    forest = mats["tb_forest_floor"]
    forest["baseColorBaseTex"] = "/levels/turkey_bay/art/terrains/tb_leaf_color.png"
    forest["baseColorBaseTexSize"] = 4
    forest["baseColorDetailTex"] = "/assets/materials/terrain/forest/t_forest_ground/t_forest_ground_b.png"
    forest["baseColorDetailStrength"] = [0.36, 0.18]
    forest["baseColorMacroStrength"] = [0.03, 0.0]
    forest["aoDetailTex"] = "/assets/materials/terrain/forest/t_forest_ground/t_forest_ground_ao.png"
    forest["normalDetailTex"] = "/assets/materials/terrain/forest/t_forest_ground/t_forest_ground_nm.png"
    forest["roughnessDetailTex"] = "/assets/materials/terrain/forest/t_forest_ground/t_forest_ground_r.png"
    forest["heightDetailTex"] = "/assets/materials/terrain/forest/t_forest_ground/t_forest_ground_h.png"
    forest["groundmodelName"] = "DIRT"

    mud = mats["tb_mud"]
    mud["baseColorBaseTex"] = "/levels/turkey_bay/art/terrains/tb_mud_color.png"
    mud["baseColorBaseTexSize"] = 4
    mud["baseColorDetailStrength"] = [0.45, 0.30]
    mud["baseColorMacroStrength"] = [0.06, 0.08]
    mud["groundmodelName"] = "MUD"

    def clone(src_name: str, name: str, color_file: str, ground: str) -> None:
        mat = json.loads(json.dumps(mats[src_name]))
        mat["name"] = name
        mat["internalName"] = name
        mat["persistentId"] = uid()
        mat["groundmodelName"] = ground
        mat["baseColorBaseTex"] = f"/levels/turkey_bay/art/terrains/{color_file}"
        mat["baseColorBaseTexSize"] = 4
        mat["baseColorDetailStrength"] = [0.55, 0.35]
        mat["baseColorMacroStrength"] = [0.05, 0.06]
        mats[name] = mat

    clone("tb_gravel", "tb_shore_gravel", "tb_shore_color.png", "GRAVEL")
    clone("tb_dirt", "tb_clay", "tb_clay_color.png", "DIRT")
    mats["tb_shore_gravel"]["annotation"] = "GRAVEL"
    mats["tb_clay"]["annotation"] = "DIRT"
    path.write_text(json.dumps(mats, indent=2) + "\n")


def write_depth(path: Path, z: np.ndarray, water_z: float) -> dict:
    column = np.clip(np.float32(water_z) - z, 0.0, None)
    pix = np.full((SIZE, SIZE), 255, np.uint8)
    wet = column > 0.02
    scaled = np.clip(column / DEPTH_FULL_M, 0.0, 1.0)
    pix[wet] = np.rint(255.0 * (1.0 - scaled[wet])).astype(np.uint8)
    Image.fromarray(pix, mode="L").save(path, format="PNG", optimize=False)
    return {"wet": int(wet.sum()), "min": int(pix.min()), "black_equals_m": DEPTH_FULL_M}


def write_minimap(z: np.ndarray, layer: np.ndarray, water_z: float) -> None:
    print("minimap", flush=True)
    color = np.zeros((SIZE, SIZE, 3), np.uint8)
    for idx, rgb in MAP_COLOR.items():
        color[layer == idx] = rgb
    depth = np.clip(np.float32(water_z) - z, 0, None)
    wet = depth > 0.05
    t = np.clip(depth / 10.0, 0, 1)[wet]
    shallow = np.array([48, 118, 112], np.float32)
    deep = np.array([8, 28, 36], np.float32)
    mix = shallow * (1 - t)[:, None] + deep * t[:, None]
    color[wet] = np.clip(mix, 0, 255).astype(np.uint8)
    # Light hillshade so the map shows the hills without hiding the materials.
    zs = z[::4, ::4].astype(np.float32)
    gy, gx = np.gradient(zs)
    shade = np.clip(0.90 + 0.22 * np.clip((-gx * 0.55 + -gy * 0.25) / 8.0 + 0.5, 0, 1) * 2 - 0.12, 0.82, 1.18)
    shade = np.repeat(np.repeat(shade, 4, axis=0), 4, axis=1)[:SIZE, :SIZE]
    rgb = np.clip(color.astype(np.float32) * shade[:, :, None], 0, 255).astype(np.uint8)
    rgb = rgb[::-1, :, :]
    image = Image.fromarray(rgb, "RGB").resize((2048, 2048), Image.Resampling.BOX)
    image.save(LEVEL / "minimap.jpg", quality=86)
    shot = ROOT / "shots-pass4"
    shot.mkdir(parents=True, exist_ok=True)
    image.save(shot / "pass4_minimap.jpg", quality=86)


def thin_trees(remove: np.ndarray) -> dict:
    removed = 0
    kept = 0
    for path in sorted((LEVEL / "forest").glob("*.forest4.json")):
        tmp = path.with_suffix(".json.pass4tmp")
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
                if 0 <= x < SIZE and 0 <= y < SIZE and remove[iy, ix]:
                    removed += 1
                    continue
                dst.write(json.dumps(row, separators=(",", ":")) + "\n")
                kept += 1
        os.replace(tmp, path)
    return {"removed": removed, "kept": kept}


def update_water(water_z: float) -> None:
    path = LEVEL / "main/MissionGroup/water/items.level.json"
    row = json.loads(path.read_text().strip())
    row["position"][2] = round(water_z, 3)
    row["depthGradientMax"] = 10.0
    row["clarity"] = 0.26
    row["waterFogDensity"] = 0.5
    path.write_text(json.dumps(row, separators=(",", ":")) + "\n")


def update_notes(water_z: float) -> None:
    path = LEVEL / "theTerrain.terrain.json"
    doc = json.loads(path.read_text())
    doc["materials"] = NAMES
    doc["maxHeight"] = MAX_HEIGHT_OUT
    doc["terrainPositionZ"] = TERRAIN_POS_Z
    doc["note"] = (
        "World height zero is 107 m NAVD88. "
        f"The terrain object sits at z={TERRAIN_POS_Z:.0f} and maxHeight is {MAX_HEIGHT_OUT:.0f}. "
        "World z = position z + u16 * maxHeight / 65536. "
        f"Pass 4 water plane is {water_z:.3f} m (354.5 ft). "
        "Land world z is the pass 3 surface, within one sample. "
        "The bank pass 2a had flattened, where lidar is still above the waterline, is restored. "
        "Only the lake bed below the waterline was carved."
    )
    block_path = LEVEL / "main/MissionGroup/terrain/items.level.json"
    block = json.loads(block_path.read_text())
    block["position"][2] = TERRAIN_POS_Z
    block["maxHeight"] = MAX_HEIGHT_OUT
    block_path.write_text(json.dumps(block, separators=(",", ":")) + "\n")
    path.write_text(json.dumps(doc, indent=2) + "\n")
    info_path = LEVEL / "info.json"
    info = json.loads(info_path.read_text())
    info["defaultDate"] = {"year": 2022, "month": 11, "day": 8}
    info_path.write_text(json.dumps(info, indent=2) + "\n")


def pick_shore(z: np.ndarray, layer: np.ndarray, shore: np.ndarray, water_z: float) -> dict:
    wet = z < water_z
    dist_wet = ndimage.distance_transform_edt(~wet)
    upland = ~shore & ~wet
    dist_up = ndimage.distance_transform_edt(~upland)
    gy, gx = np.gradient(z.astype(np.float32))
    slope = np.degrees(np.arctan(np.hypot(gx, gy)))
    band = shore & np.isin(layer, (MAT_SHORE, MAT_CLAY, MAT_MUD))
    width = dist_wet + dist_up
    good = band & (width >= 12.0) & (dist_wet >= 4.0) & (dist_wet <= 28.0) & (slope < 6.0)
    good &= (np.arange(SIZE)[:, None] > 40) & (np.arange(SIZE)[:, None] < SIZE - 40)
    good &= (np.arange(SIZE)[None, :] > 40) & (np.arange(SIZE)[None, :] < SIZE - 80)
    ys, xs = np.nonzero(good)
    if len(xs) == 0:
        good = band & (dist_wet >= 3.0) & (slope < 10.0)
        ys, xs = np.nonzero(good)
    if len(xs) == 0:
        raise SystemExit("no shore drive cell")
    # Prefer a mid-lake stretch, gravel if we have it.
    score = -np.abs(ys - 1800) * 0.01 - slope[ys, xs]
    score = score + np.where(layer[ys, xs] == MAT_SHORE, 8.0, 0.0)
    score = score + np.where(layer[ys, xs] == MAT_CLAY, 4.0, 0.0)
    k = int(np.argmax(score))
    x, y = int(xs[k]), int(ys[k])
    # Tangent follows the shore. Gradient of distance-to-water points inland.
    ix0 = max(1, x - 2)
    ix1 = min(SIZE - 2, x + 2)
    iy0 = max(1, y - 2)
    iy1 = min(SIZE - 2, y + 2)
    ny = float(dist_wet[iy1, x] - dist_wet[iy0, x])
    nx = float(dist_wet[y, ix1] - dist_wet[y, ix0])
    length = math.hypot(nx, ny) or 1.0
    nx, ny = nx / length, ny / length
    tx, ty = -ny, nx
    # Pick the direction that stays on the band.
    def stay(sx, sy) -> float:
        ok = 0.0
        for m in range(4, 36, 4):
            xx = int(round(x + sx * m))
            yy = int(round(y + sy * m))
            if 0 <= xx < SIZE and 0 <= yy < SIZE and band[yy, xx]:
                ok += 1
        return ok

    if stay(tx, ty) < stay(-tx, -ty):
        tx, ty = -tx, -ty
    names = {MAT_SHORE: "tb_shore_gravel", MAT_CLAY: "tb_clay", MAT_MUD: "tb_mud"}
    expect = {MAT_SHORE: "GRAVEL", MAT_CLAY: "DIRT", MAT_MUD: "MUD"}
    mat = int(layer[y, x])
    return {
        "x": float(x),
        "y": float(y),
        "z": float(z[y, x]),
        "tx": tx,
        "ty": ty,
        "mat": names.get(mat, str(mat)),
        "expect": expect.get(mat, "DIRT"),
        "dist_wet": float(dist_wet[y, x]),
        "width": float(width[y, x]),
    }


def pick_grass(z: np.ndarray, layer: np.ndarray) -> dict:
    grass = layer == MAT_GRASS
    # Open cell with grass neighbors, inland of the shore.
    ys, xs = np.nonzero(grass[::8, ::8])
    best = None
    for iy, ix in zip(ys, xs):
        y, x = int(iy * 8), int(ix * 8)
        if x < 800 or y < 200 or z[y, x] < 4.0:
            continue
        patch = grass[y - 2 : y + 3, x - 2 : x + 3]
        if patch.size < 25 or int(patch.sum()) < 20:
            continue
        # A normal hillside, in from the berm. The tallest grass is the north ridge.
        score = -abs(float(z[y, x]) - 16.0)
        if 1200 <= x <= 3400 and 600 <= y <= 3200:
            score += 5.0
        if best is None or score > best[0]:
            best = (score, x, y)
    if best is None:
        y, x = 1200, 2200
    else:
        _, x, y = best
    return {"x": float(x), "y": float(y), "z": float(z[y, x])}


def write_test_lua(z: np.ndarray, shore: dict, grass: dict, water_z: float) -> None:
    overview_ez = round(float(z[700, 2500]) + 520.0, 2)
    sx, sy, sz = shore["x"], shore["y"], shore["z"]
    tx, ty = shore["tx"], shore["ty"]
    # Driving camera sits behind the truck.
    ex, ey = sx - tx * 9.0, sy - ty * 9.0
    lx, ly = sx + tx * 18.0, sy + ty * 18.0
    eix = min(SIZE - 1, max(0, int(round(ex))))
    eiy = min(SIZE - 1, max(0, int(round(ey))))
    ez = round(float(z[eiy, eix]) + 1.7, 2)
    lz = round(sz + 0.6, 2)
    # Higher view along the shore, water on the left of the tangent.
    ox, oy = sx - ty * 70.0, sy + tx * 70.0
    ox = min(SIZE - 20, max(20, ox))
    oy = min(SIZE - 20, max(20, oy))
    oz = round(float(z[int(oy), int(ox)]) + 28.0, 2)
    look_z = round(water_z + 0.2, 2)
    gx, gy, gz = grass["x"], grass["y"], grass["z"]
    woods_z = float(z[int(round(WOODS_A[1])), int(round(WOODS_A[0]))])
    edge_z = float(z[10, 2504])
    body = f"""-- Temporary pass 4 load test. Removed after the run.
local M = {{}}
local logTag = 'pass4'
local state = 'wait_vehicle'
local acc = 0
local clock = 0
local samples = {{}}
local shot_wait = 0
local armed = false
local drive_min_y = 9999
local drive_start_y = nil
local shore_x0, shore_y0 = nil, nil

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

local function put_yaw(x, y, z, dx, dy)
  local veh = vehicle()
  if not veh then return end
  local dir = vec3(dx, dy, 0)
  dir:normalize()
  local q = quatFromDir(dir, vec3(0, 0, 1))
  veh:setPosRot(x, y, z + 1.4, q.x, q.y, q.z, q.w)
  commands.setGameCamera()
end

local function put_south(x, y, z)
  local veh = vehicle()
  if not veh then return end
  veh:setPosRot(x, y, z + 1.4, 0, 0, 1, 0)
  commands.setGameCamera()
end

local function shoot(name, ex, ey, ez, lx, ly, lz)
  face(ex, ey, ez, lx, ly, lz)
  logf('SHOT ' .. name)
  screenshot.doScreenshot(nil, nil, 'screenshots/pass4_' .. name, 'jpg')
end

local function hold_park()
  local veh = vehicle()
  if not veh then return end
  veh:queueLuaCommand("input.event('throttle', 0, 2)")
  veh:queueLuaCommand("input.event('brake', 1, 2)")
  veh:queueLuaCommand("input.event('parkingbrake', 1, 2)")
end

local function ground_dump(tag)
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
obj:queueGameEngineLua('log("I","pass4","GROUND shore ' .. table.concat(parts, ' ') .. '")')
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
  if clock > 300 then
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

  if state == 'sample_spawn' or state == 'sample_woods' or state == 'sample_shore' then
    samples[#samples + 1] = dt * 1000
    if acc > 4 then
      if state == 'sample_spawn' then
        dump_frame('spawn')
        put_yaw({WOODS_A[0]:.3f}, {WOODS_A[1]:.3f}, {woods_z:.2f}, 0, 1)
        hold_park()
        state = 'settle_woods'
        acc = 0
      elseif state == 'sample_woods' then
        dump_frame('woods_a')
        log_vehicle('woods_a')
        -- quatFromDir aims the nose opposite the given vector.
        put_yaw({sx:.2f}, {sy:.2f}, {sz:.2f}, {-tx:.4f}, {-ty:.4f})
        hold_park()
        state = 'settle_shore'
        acc = 0
      else
        dump_frame('shore')
        ground_dump('shore')
        log_vehicle('shore')
        logf('SHORE mat={shore["mat"]} expect={shore["expect"]}')
        state = 'shot_shore'
        shot_wait = 0
        shoot('shore_ground', {ex:.2f}, {ey:.2f}, {ez:.2f}, {lx:.2f}, {ly:.2f}, {lz:.2f})
      end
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

  if state == 'settle_shore' then
    if acc > 6 then
      hold_park()
      state = 'sample_shore'
      acc = 0
      samples = {{}}
    end
    return
  end

  if state == 'shot_shore' or state == 'shot_overview_shore' or state == 'shot_lake' or state == 'shot_grass' or state == 'shot_overview' then
    shot_wait = shot_wait + dt
    if shot_wait < 3.2 then return end
    if state == 'shot_shore' then
      state = 'shot_overview_shore'
      shot_wait = 0
      shoot('shoreline', {ox:.2f}, {oy:.2f}, {oz:.2f}, {sx:.2f}, {sy:.2f}, {look_z:.2f})
    elseif state == 'shot_overview_shore' then
      local pos = veh and veh:getPosition()
      shore_x0 = pos and pos.x or {sx:.2f}
      shore_y0 = pos and pos.y or {sy:.2f}
      logf(string.format('SHORE drive_start x=%.2f y=%.2f', shore_x0, shore_y0))
      if veh then
        veh:queueLuaCommand("electrics.setIgnitionLevel(2)")
        veh:queueLuaCommand("drivetrain.shiftToGear(2)")
        veh:queueLuaCommand("input.event('parkingbrake', 0, 2)")
        veh:queueLuaCommand("input.event('brake', 0, 2)")
      end
      state = 'drive_shore'
      acc = 0
    elseif state == 'shot_lake' then
      state = 'shot_grass'
      shot_wait = 0
      shoot('grass', {gx - 8:.2f}, {gy - 8:.2f}, {gz + 2.4:.2f}, {gx:.2f}, {gy:.2f}, {gz:.2f})
    elseif state == 'shot_grass' then
      state = 'shot_overview'
      shot_wait = 0
      shoot('overview', 2500, 700, {overview_ez:.2f}, 1600, 2100, 20)
    else
      put_south(2504, 10, {edge_z:.2f})
      state = 'settle_edge'
      acc = 0
    end
    return
  end

  if state == 'drive_shore' then
    if veh then
      veh:queueLuaCommand("input.event('parkingbrake', 0, 2)")
      veh:queueLuaCommand("input.event('brake', 0, 2)")
      veh:queueLuaCommand("input.event('throttle', 0.65, 2)")
      if acc > 5 then
        local pos = veh:getPosition()
        local moved = math.sqrt((pos.x - shore_x0) ^ 2 + (pos.y - shore_y0) ^ 2)
        local tz = core_terrain.getTerrainHeight(pos) or 0
        logf(string.format('SHORE drive_end x=%.2f y=%.2f z=%.2f terrain=%.2f moved=%.1f',
          pos.x, pos.y, pos.z, tz, moved))
        if moved > 12 and tz > 1.05 then
          logf('SHORE drive ok')
        elseif tz <= 1.05 then
          logf('SHORE drive wet')
        else
          logf('SHORE drive short')
        end
        hold_park()
        state = 'shot_lake'
        shot_wait = 0
        shoot('lake', {sx - ty * 24:.2f}, {sy + tx * 24:.2f}, {sz + 6:.2f}, {sx - ty * 90:.2f}, {sy + tx * 90:.2f}, {water_z - 1:.2f})
      end
    end
    return
  end

  if state == 'settle_edge' then
    if acc > 2 then
      local pos = veh and veh:getPosition()
      drive_start_y = pos and pos.y or 10
      drive_min_y = drive_start_y
      logf(string.format('EDGE start x=%.2f y=%.2f z=%.2f', pos and pos.x or 0, drive_start_y, pos and pos.z or 0))
      local ray = castRay(vec3(2504, 12, {edge_z + 1.5:.2f}), vec3(2504, -2, {edge_z + 1.5:.2f}), false, false)
      if ray and ray.pt then
        logf(string.format('RAY hit x=%.2f y=%.2f z=%.2f', ray.pt.x, ray.pt.y, ray.pt.z))
      else
        logf('RAY miss')
      end
      state = 'push_edge'
      acc = 0
    end
    return
  end

  if state == 'push_edge' then
    if veh then
      veh:queueLuaCommand("input.event('parkingbrake', 0, 2)")
      veh:queueLuaCommand("input.event('brake', 0, 2)")
      veh:queueLuaCommand("input.event('throttle', 0, 2)")
      veh:queueLuaCommand("thrusters.applyVelocity(vec3(0, -7, 0), 0.25)")
      local pos = veh:getPosition()
      if pos.y < drive_min_y then drive_min_y = pos.y end
    end
    if acc > 4 then
      local pos = veh and veh:getPosition()
      logf(string.format('EDGE push_end x=%.2f y=%.2f z=%.2f min_y=%.2f',
        pos and pos.x or 0, pos and pos.y or 0, pos and pos.z or 0, drive_min_y))
      hold_park()
      state = 'hold_edge'
      acc = 0
    end
    return
  end

  if state == 'hold_edge' then
    if veh then
      local pos = veh:getPosition()
      if pos.y < drive_min_y then drive_min_y = pos.y end
      if acc > 2.5 then
        logf(string.format('EDGE end x=%.2f y=%.2f z=%.2f min_y=%.2f start_y=%.2f',
          pos.x, pos.y, pos.z, drive_min_y, drive_start_y or -1))
        local reached = (drive_start_y or 99) - drive_min_y > 3
        local held = drive_min_y > 0.9 and pos.y > 0.9
        logf((reached and held) and 'EDGE stop ok' or 'EDGE stop fail')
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
    if "{tag}" in body or "GROUND {" in body:
        raise SystemExit("test lua still has an unsubstituted placeholder")
    out = ROOT / "src/pass4_mainLevel.lua"
    out.write_text(body)
    print("wrote", out, flush=True)


def main() -> None:
    water_z = ft_to_z(354.5)
    summer_z = ft_to_z(359.0)
    tree_z = ft_to_z(357.0)
    print(f"water_z={water_z:.3f} summer_z={summer_z:.3f} tree_z={tree_z:.3f}", flush=True)
    marker = LEVEL / "pass4.applied"
    if marker.exists():
        raise SystemExit(f"pass 4 already applied ({marker}). Restore backups/level-pass3 first.")
    if not (BACKUP_LEVEL / "theTerrain.ter").exists():
        raise SystemExit(f"missing backup {BACKUP_LEVEL}")

    print("read ter", flush=True)
    live_h, old_layer, names = read_ter(LEVEL / "theTerrain.ter")
    backup_h, _, backup_names = read_ter(BACKUP_LEVEL / "theTerrain.ter")
    if names != OLD_NAMES or backup_names != OLD_NAMES:
        raise SystemExit(f"unexpected materials live={names} backup={backup_names}")
    if not np.array_equal(live_h, backup_h):
        raise SystemExit("live heights differ from backups/level-pass3. Restore before running.")
    del backup_h
    before = {OLD_NAMES[i]: int((old_layer == i).sum()) for i in range(len(OLD_NAMES))}
    print("before", before, flush=True)

    orig_h = load_orig_u16()
    orig_z = u16_to_z(orig_h)
    live_z = u16_to_z(live_h)
    # Pass 2a dropped every land-cover water cell below 1.6 m, including the
    # bank that sits above the 354.5 ft line. Put that bank back to lidar.
    # Trail benches and the pass 3 berm stay: they are live ground above this band.
    restore = (orig_z >= water_z) & (orig_z < 1.65) & (live_z + 0.02 < orig_z)
    print(
        f"restore shore cells={int(restore.sum())} live_med={float(np.median(live_z[restore])):.3f} lidar_med={float(np.median(orig_z[restore])):.3f}",
        flush=True,
    )
    live_h = live_h.copy()
    live_h[restore] = orig_h[restore]
    del orig_h
    live_z = u16_to_z(live_h)

    packed = old_layer == MAT_PACKED
    print("carve", flush=True)
    new_h, new_z, carve, bathy = carve_bed(live_h, orig_z, packed, water_z)

    print("narrow roads", flush=True)
    gravel, center, lot_paint = retint_roads(live_z)
    layer, shore, layer_info = paint_layers(
        orig_z, new_z, old_layer, carve, water_z, summer_z, gravel, center, lot_paint
    )
    # Packed cells stay exactly where pass 3 put them.
    if int((layer == MAT_PACKED).sum()) != int(packed.sum()):
        raise SystemExit("packed trail cell count changed")

    print("materials", flush=True)
    retarget_materials()
    print("write ter", flush=True)
    write_ter(LEVEL / "theTerrain.ter", new_h, layer, NAMES)
    check_h, check_l, check_names = read_ter(LEVEL / "theTerrain.ter")
    if check_names != NAMES or not np.array_equal(check_h, new_h) or not np.array_equal(check_l, layer):
        raise SystemExit("ter readback mismatch")
    back = decode_world(check_h)
    err = np.abs(back.astype(np.float64) - new_z.astype(np.float64))
    if float(err.max()) > 0.002:
        raise SystemExit(f"readback world z moved {float(err.max()):.4f} m")
    del check_h, check_l, back

    depth_info = write_depth(LEVEL / "theTerrain.ter.depth.png", new_z, water_z)
    update_water(water_z)
    update_notes(water_z)
    write_minimap(new_z, layer, water_z)

    remove = (orig_z < water_z) | (shore & (orig_z < tree_z))
    print("trees", flush=True)
    trees = thin_trees(remove)
    print("trees", trees, flush=True)

    shore_pt = pick_shore(new_z, layer, shore, water_z)
    grass_pt = pick_grass(new_z, layer)
    print("shore point", shore_pt, flush=True)
    print("grass point", grass_pt, flush=True)
    write_test_lua(new_z, shore_pt, grass_pt, water_z)
    stats = {
        "shore_restored_cells": int(restore.sum()),
        "water_z_m": round(water_z, 3),
        "water_ft": 354.5,
        "summer_z_m": round(summer_z, 3),
        "tree_line_ft": 357.0,
        "bathymetry": bathy,
        "layers": layer_info,
        "depth_png": depth_info,
        "trees": trees,
        "shore_test": shore_pt,
        "grass_test": grass_pt,
        "chart": (
            "USACE Nashville small-craft chart 7 (TN7.pdf), Kentucky Lake, "
            "project pool elevation 359 ft. Downloaded from kentuckylake.com. "
            "Georeferenced from the printed graticule. The lidar shore matches the chart shore. "
            "No spot soundings are printed on the east-shore bay between the US 68 bridge and mile 44. "
            "The 335 ft bottom contour is about 27 m offshore. The channel is the mile 41-44 sailing line. "
            "Channel depth is not printed on the chart, so the thalweg depth is an estimate."
        ),
    }
    (ROOT / "src/pass4_build_stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    marker.write_text("pass4\n")
    print("done", flush=True)


if __name__ == "__main__":
    main()

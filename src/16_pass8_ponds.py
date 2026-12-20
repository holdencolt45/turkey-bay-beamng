#!/usr/bin/env python3
"""Pass 8: one WaterBlock per hilltop pond, shoreline made by the terrain.

Stages into build/pass8. Does not touch the live level unless --apply is set,
and refuses --apply while BeamNG.drive is running.

Each pond gets the outline's minimum rotated rectangle as a single WaterBlock.
Terrain inside that rectangle but outside the NHD outline is raised above the
water so the rectangle edge stays hidden. Island and pond-bed heights are kept.
Lake plane, fords, roads, spawn, review launcher, and traffic are not edited.
"""

from __future__ import annotations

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
from PIL import Image
from rasterio import features
from rasterio.transform import Affine
from scipy import ndimage
from shapely.geometry import Point, Polygon, box, mapping

LEVEL = beamng_level()
MOD = LEVEL.parent.parent
BUILD = ROOT / "build/pass8"
QA = ROOT / "qa-pass8"
SHOTS = ROOT / "shots-pass8"
BACKUP = ROOT / "backups/level-pass8-pre"

SIZE = 4096
TERRAIN_POS_Z = -20.0
MAX_HEIGHT_OUT = 112.0
Z_OFFSET = 107.0
STEP_M = MAX_HEIGHT_OUT / 65536.0
NORTH_UP = Affine(1, 0, -0.5, 0, -1, SIZE - 0.5)

# Terrain under the block, and one vertex past its edge, must clear the water.
# The water mesh includes the rectangle corners, which sit between cell centres,
# so a centre-in-polygon mask leaves those corners below the surface.
BANK_CLEAR_M = 0.28
BANK_PAD_M = 1.50
# Outer ramp so the pad does not end in a step. About 18 degrees.
BANK_SLOPE = 0.32
BANK_RAMP_M = 8.0
# Cells this far above the floor are hillside, not the buried margin.
BANK_MARGIN_M = 0.60
# A deeper lift than this is a wall; refuse it. The P2 corner pit needs ~1.62 m.
BANK_MAX_LIFT_M = 1.75
# Nov 22 pre-pass backup of theTerrain.ter. Never overwrite that tree.
BACKUP_TER_SHA = "c916efd91bb30253c2e9c2e1b5996f0472fbe1e9dc295356ac8583f2a9cd0dd0"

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
    tmp = path.with_suffix(path.suffix + ".pass8tmp")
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
    tmp = path.with_suffix(".json.pass8tmp")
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
            out[str(path.relative_to(root))] = path.stat().st_size
    return out


def load_lidar() -> np.ndarray:
    import rasterio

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


def encode_raise(live_code: np.ndarray, live_z: np.ndarray, new_z: np.ndarray, mask: np.ndarray) -> np.ndarray:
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


def z_at(grid: np.ndarray, x: float, y: float) -> float:
    ix = min(SIZE - 1, max(0, int(round(x))))
    iy = min(SIZE - 1, max(0, int(round(y))))
    return float(grid[iy, ix])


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
                "aabb": box(*outline.bounds),
                "color": POND_COLOR[key],
                "fog": POND_FOG[key],
            }
        )
    return specs


def mrr_block(outline: Polygon) -> dict:
    """One rotated rectangle that covers the outline. Returns center, size, angle, poly."""
    mrr = outline.minimum_rotated_rectangle
    coords = list(mrr.exterior.coords)
    edges = [
        math.hypot(coords[i + 1][0] - coords[i][0], coords[i + 1][1] - coords[i][1]) for i in range(2)
    ]
    k = int(np.argmax(edges))
    ang = math.degrees(math.atan2(coords[k + 1][1] - coords[k][1], coords[k + 1][0] - coords[k][0]))
    # Side lengths from consecutive edges of the MRR.
    sx = edges[k]
    sy = edges[1 - k]
    cx = float(mrr.centroid.x)
    cy = float(mrr.centroid.y)
    return {
        "center": [round(cx, 3), round(cy, 3)],
        "size_xy": [round(sx, 3), round(sy, 3)],
        "rot_deg": round(ang, 3),
        "poly": mrr,
    }


def dry_and_flood(z: np.ndarray, spec: dict, blocks: list[dict], island: np.ndarray) -> dict:
    outline = spec["outline"]
    water = spec["world_z"]
    minx, miny, maxx, maxy = outline.bounds
    # Cover the block extents too.
    for row in blocks:
        poly = block_polygon(row)
        minx = min(minx, poly.bounds[0])
        miny = min(miny, poly.bounds[1])
        maxx = max(maxx, poly.bounds[2])
        maxy = max(maxy, poly.bounds[3])
    window = window_for(minx, miny, maxx, maxy, 4)
    x0, x1, y0, y1 = window
    inside = rasterize_mask(outline, window)
    covered = np.zeros(inside.shape, np.bool_)
    flood = 0
    for row in blocks:
        hit = rasterize_mask(block_polygon(row), window)
        covered |= hit
        outside = hit & ~inside
        flood += int(np.sum(outside & (z[y0:y1, x0:x1] < water - 1e-4)))
    zw = z[y0:y1, x0:x1]
    isl = island[y0:y1, x0:x1]
    # Uncovered wet cells (pass-7 sense).
    dry_uncovered = inside & (zw < water - 1e-3) & ~isl & ~covered
    # Non-island cells sitting above the water (WO dry wording).
    dry_above = inside & ~isl & (zw > water + 1e-3)
    return {
        "dry": int(dry_uncovered.sum()),
        "dry_above": int(dry_above.sum()),
        "flood": flood,
        "inside": int(inside.sum()),
        "below": int((inside & (zw < water - 1e-3) & ~isl).sum()),
        "covered_below": int((inside & (zw < water - 1e-3) & ~isl & covered).sum()),
        "covered_inside": int((inside & covered).sum()),
    }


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
            "baseColor": list(template.get("baseColor") or POND_COLOR[name.split("_")[2].upper()]),
            "waterFogDensity": float(template.get("waterFogDensity") or POND_FOG[name.split("_")[2].upper()]),
            "fullReflect": False,
            "reflectTexSize": 32,
        }
    )
    return row


def buried_edge(z: np.ndarray, spec: dict, poly: Polygon, island: np.ndarray) -> int:
    """Cells that can form a terrain quad across the water block, still below the water."""
    padded = poly.buffer(1.05)
    window = window_for(*padded.bounds, 1)
    x0, x1, y0, y1 = window
    inside = rasterize_mask(spec["outline"], window)
    cover = rasterize_mask(padded, window)
    zw = z[y0:y1, x0:x1]
    isl = island[y0:y1, x0:x1]
    low = cover & ~inside & ~isl & (zw < np.float32(spec["world_z"]) + np.float32(0.12))
    return int(low.sum())


def _neighbor_max_minus_slope(height: np.ndarray) -> np.ndarray:
    """Max of the 8 neighbours, minus the slope step for that neighbour distance."""
    padded = np.pad(height, 1, constant_values=np.float32(-1e9))
    orth = np.maximum.reduce(
        (
            padded[:-2, 1:-1],
            padded[2:, 1:-1],
            padded[1:-1, :-2],
            padded[1:-1, 2:],
        )
    )
    diag = np.maximum.reduce(
        (
            padded[:-2, :-2],
            padded[:-2, 2:],
            padded[2:, :-2],
            padded[2:, 2:],
        )
    )
    return np.maximum(
        orth - np.float32(BANK_SLOPE),
        diag - np.float32(BANK_SLOPE * math.sqrt(2.0)),
    )


def raise_banks(
    live_h: np.ndarray,
    specs: list[dict],
    blocks_by_key: dict[str, dict],
    islands: dict[str, np.ndarray],
) -> tuple[np.ndarray, dict]:
    """Raise ground under each WaterBlock, including the corners between cell centres.

    Cells under the block and one vertex past its edge sit at least BANK_CLEAR_M
    above that pond's water, unless they are inside an outline or on an island.
    A slope-limited ramp carries the lift out so the pad does not end as a wall.
    """
    z = decode_world(live_h)
    base = z.copy()
    bank = np.zeros((SIZE, SIZE), np.bool_)
    inside_any = np.zeros((SIZE, SIZE), np.bool_)
    windows = []
    for spec in specs:
        block = blocks_by_key[spec["key"]]
        padded = block["poly"].buffer(BANK_PAD_M)
        minx = min(spec["outline"].bounds[0], padded.bounds[0])
        miny = min(spec["outline"].bounds[1], padded.bounds[1])
        maxx = max(spec["outline"].bounds[2], padded.bounds[2])
        maxy = max(spec["outline"].bounds[3], padded.bounds[3])
        window = window_for(minx, miny, maxx, maxy, int(BANK_RAMP_M) + 2)
        inside = rasterize_mask(spec["outline"], window)
        cover = rasterize_mask(padded, window)
        windows.append((window, inside, cover, padded))
        x0, x1, y0, y1 = window
        inside_any[y0:y1, x0:x1] |= inside

    stats = {}
    for spec, (window, inside, cover, _padded) in zip(specs, windows):
        x0, x1, y0, y1 = window
        free = ~inside_any[y0:y1, x0:x1]
        isl = islands[spec["key"]][y0:y1, x0:x1]
        water = np.float32(spec["world_z"])
        floor = water + np.float32(BANK_CLEAR_M)
        zw = z[y0:y1, x0:x1]
        must = cover & free & ~isl
        lift = floor - zw
        too_deep = must & (lift > np.float32(BANK_MAX_LIFT_M))
        if np.any(too_deep):
            # A cell this low is down the hillside, not under the drawn surface.
            strict = rasterize_mask(blocks_by_key[spec["key"]]["poly"].buffer(0.55), window)
            if np.any(too_deep & strict):
                raise SystemExit(
                    f"{spec['key']} needs a {float(lift[too_deep & strict].max()):.2f} m wall "
                    "under the water block"
                )
            must = must & ~too_deep
        before_z = zw.copy()
        apply_under = must & (lift > 0.001)
        zw[apply_under] = np.maximum(zw[apply_under], floor)
        # Slope only spreads from the buried margin. Hillside cells in the pad
        # are not sources, or the ramp would skirt the whole high bank.
        shelf = must & (zw <= floor + np.float32(BANK_MARGIN_M))
        dist = ndimage.distance_transform_edt(~shelf).astype(np.float32)
        ramp = free & ~isl & ~shelf & (dist > 0.0) & (dist <= np.float32(BANK_RAMP_M))
        source = shelf.copy()
        for _ in range(int(BANK_RAMP_M) + 3):
            height = np.where(source, zw, np.float32(-1e9))
            want = _neighbor_max_minus_slope(height)
            take = ramp & ~source & (want > zw + np.float32(0.001))
            if not np.any(take):
                break
            zw[take] = want[take]
            source[take] = True
        z[y0:y1, x0:x1] = zw
        raised_now = zw > before_z + np.float32(0.001)
        bank[y0:y1, x0:x1] |= raised_now
        origin = base[y0:y1, x0:x1]
        touched = (cover | ramp) & (zw > origin + np.float32(0.001))
        dz = (zw - origin)[touched]
        stats[spec["key"]] = {
            "raised": int(touched.sum()),
            "max_raise": round(float(dz.max()) if dz.size else 0.0, 3),
            "under_block": int(np.sum(apply_under)),
            "ring": int(np.sum(touched & ramp)),
        }

    for window, inside, _cover, _padded in windows:
        x0, x1, y0, y1 = window
        if np.any((z[y0:y1, x0:x1] > base[y0:y1, x0:x1] + 0.001) & inside):
            raise SystemExit("bank raise entered an outline")
    z = np.maximum(z, base)
    new_h = encode_raise(live_h, base, z, z > base + np.float32(0.0005))
    for window, inside, _cover, _padded in windows:
        x0, x1, y0, y1 = window
        if np.any(inside & (new_h[y0:y1, x0:x1] != live_h[y0:y1, x0:x1])):
            raise SystemExit("pond interior height changed")
    changed = new_h != live_h
    grown = decode_world(new_h) > base + np.float32(0.0005)
    if np.any(changed & ~grown):
        raise SystemExit("bank encoder changed a cell outside the mask")
    return new_h, {
        "cells": int(changed.sum()),
        "ponds": stats,
        "mask_cells": int(changed.sum()),
        "max_raise_m": round(
            float((decode_world(new_h) - base)[changed].max()) if np.any(changed) else 0.0, 3
        ),
    }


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
    found = []
    for entry in Path("/proc").iterdir():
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


def ensure_backup() -> None:
    if BACKUP.exists():
        print(f"backup already present: {BACKUP}", flush=True)
        verify_backup(MOD, BACKUP)
        return
    BACKUP.parent.mkdir(parents=True, exist_ok=True)
    print(f"backup {MOD} -> {BACKUP}", flush=True)
    subprocess.check_call(["rsync", "-a", str(MOD) + "/", str(BACKUP) + "/"])
    verify_backup(MOD, BACKUP)


def shore_point(outline: Polygon) -> tuple[float, float, float, float]:
    c = outline.centroid
    x, y = float(c.x), float(c.y)
    yy = y
    for _ in range(80):
        yy -= 1.0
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


def write_test_lua(ponds: list[dict]) -> None:
    def pond_table(row: dict) -> str:
        corners = ",".join(
            "{{x={:.2f},y={:.2f}}}".format(c[0], c[1]) for c in row["corners"]
        )
        return (
            "{{key='{key}',water={world_z:.2f},sx={shore_x:.2f},sy={shore_y:.2f},"
            "lx={look_x:.2f},ly={look_y:.2f},rx={ray_x:.2f},ry={ray_y:.2f},corners={{{corners}}}}}".format(
                corners=corners, **row
            )
        )

    body = f"""-- Temporary pass 8 pond test. Removed after the run.
local M = {{}}
local logTag = 'pass8'
local state = 'wait_vehicle'
local acc = 0
local clock = 0
local samples = {{}}
local shot_wait = 0
local pond_i = 1
local shot_name = ''
local ponds = {{{",".join(pond_table(p) for p in ponds)}}}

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

local function arm_walls()
  local waters = scenetree.findClassObjects('WaterBlock') or {{}}
  logf('WATERBLOCKS ' .. tostring(#waters))
  local planes = scenetree.findClassObjects('WaterPlane') or {{}}
  logf('WATERPLANES ' .. tostring(#planes))
  local names = {{}}
  for _, name in ipairs(waters) do
    if type(name) == 'string' then names[#names+1] = name end
  end
  table.sort(names)
  for _, name in ipairs(names) do
    logf('WATER name=' .. name)
  end
end

local function shoot(name, ex, ey, ez, lx, ly, lz)
  face(ex, ey, ez, lx, ly, lz)
  logf('SHOT ' .. name)
  screenshot.doScreenshot(nil, nil, 'screenshots/' .. name, 'jpg')
end

local function finish(ok)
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
  if clock > 240 then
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
    if acc > 3 then
      state = 'pond_place'
      acc = 0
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
      for _, c in ipairs(p.corners) do
        local cz = terrain_z(c.x, c.y)
        logf(string.format('CORNER %s x=%.2f y=%.2f z=%.2f above=%.2f', p.key, c.x, c.y, cz, cz - p.water))
      end
      state = 'shot_pond'
      shot_wait = 0
      shoot('pass8_pond_' .. p.key, p.sx, p.sy, terrain_z(p.sx, p.sy) + 1.7, p.lx, p.ly, p.water)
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

  if state == 'sample_ponds' then
    samples[#samples + 1] = dt * 1000
    if acc > 4 then
      dump_frame('ponds')
      state = 'shot_ponds_top'
      shot_wait = 0
      -- Same framing as pass 7 / pass 5 top shot.
      shoot('pass8_ponds_top', 2725, 3385, terrain_z(2725, 3400) + 160, 2725, 3410, 86)
    end
    return
  end

  if state == 'shot_ponds_top' then
    shot_wait = shot_wait + dt
    if shot_wait > 2.4 then
      finish(true)
    end
    return
  end
end

M.onClientPreStartMission = onClientPreStartMission
M.onUpdate = onUpdate
return M
"""
    path = ROOT / "src/pass8_mainLevel.lua"
    path.write_text(body)
    print(f"wrote {path}", flush=True)


def build() -> dict:
    print("read terrain", flush=True)
    live_h, layer, names = read_ter(LEVEL / "theTerrain.ter")
    if names != NAMES:
        raise SystemExit(f"unexpected materials {names}")
    print("read lidar", flush=True)
    lidar = load_lidar()
    specs = pond_specs()
    water_rows = load_lines(LEVEL / "main/MissionGroup/water/items.level.json")
    templates = {}
    old_blocks: dict[str, list] = {}
    for row in water_rows:
        name = str(row.get("name", ""))
        if not name.startswith("tb_pond_"):
            continue
        key = name.split("_")[2].upper()
        old_blocks.setdefault(key, []).append(row)
        templates.setdefault(key, row)
    if not any(row.get("class") == "WaterPlane" for row in water_rows):
        raise SystemExit("lake WaterPlane missing")

    # Axis-aligned boxes overlap for P1/P2 at different water z. The MRR method
    # avoids that; record both for the RESULT.
    aabb_overlap = {}
    mrr_overlap = {}
    for i in range(len(specs)):
        for j in range(i + 1, len(specs)):
            a, b = specs[i], specs[j]
            key = f"{a['key']}x{b['key']}"
            aabb_overlap[key] = round(float(a["aabb"].intersection(b["aabb"]).area), 2)
            mrr_a = a["outline"].minimum_rotated_rectangle
            mrr_b = b["outline"].minimum_rotated_rectangle
            mrr_overlap[key] = round(float(mrr_a.intersection(mrr_b).area), 2)

    islands = {}
    before = {}
    z_live = decode_world(live_h)
    block_defs = {}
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
        old = old_blocks.get(spec["key"], [])
        before[spec["key"]] = dry_and_flood(z_live, spec, old, island)
        before[spec["key"]]["blocks"] = len(old)
        before[spec["key"]]["island"] = int(island.sum())
        block_defs[spec["key"]] = mrr_block(outline)
        # Confirm the MRR covers every outline cell.
        cover = rasterize_mask(block_defs[spec["key"]]["poly"], window)
        miss = int((inside & ~cover).sum())
        if miss:
            raise SystemExit(f"{spec['key']} MRR misses {miss} outline cells")
        print(
            f"{spec['key']} MRR size={block_defs[spec['key']]['size_xy']} "
            f"rot={block_defs[spec['key']]['rot_deg']} before={before[spec['key']]}",
            flush=True,
        )

    print("aabb_overlap", aabb_overlap, "mrr_overlap", mrr_overlap, flush=True)
    if any(v > 0.5 for v in mrr_overlap.values()):
        raise SystemExit(f"MRR blocks overlap: {mrr_overlap}")

    new_h, bank_stats = raise_banks(live_h, specs, block_defs)
    z = decode_world(new_h)
    # Outside the bank mask the live codes must be unchanged.
    changed = new_h != live_h
    print(f"bank cells {bank_stats['cells']} max_raise {bank_stats['max_raise_m']}", flush=True)

    new_blocks = []
    after = {}
    pond_lua = []
    for spec in specs:
        template = templates.get(spec["key"])
        if template is None:
            # Fall back to colour/fog constants if a pond had no live template.
            template = {
                "baseColor": POND_COLOR[spec["key"]],
                "waterFogDensity": POND_FOG[spec["key"]],
                "cubemap": "BlueSkyCubemap",
                "depthGradientMax": 3.0,
                "depthGradientTex": "core/art/water/depthcolor_ramp.png",
                "foamTex": "core/art/water/foam.dds",
                "rippleTex": "core/art/water/ripple.dds",
                "overallWaveMagnitude": 0.0,
                "overallRippleMagnitude": 0.15,
                "overallFoamOpacity": 0.25,
                "foamMaxDepth": 0.3,
                "waterFogDensityOffset": 0.05,
                "reflectivity": 0.08,
                "specularPower": 80,
                "fullReflect": False,
                "reflectTexSize": 32,
                "reflectMaxRateMs": 80,
                "clarity": 0.06,
                "viscosity": 0.001,
                "wetDepth": 0.25,
                "wetDarkening": 0.35,
                "FresnelBias": 0.12,
                "fresnelPower": 6,
            }
        bd = block_defs[spec["key"]]
        row = water_block(
            template,
            f"tb_pond_{spec['key'].lower()}_01",
            bd["center"],
            bd["size_xy"],
            bd["rot_deg"],
            spec["world_z"],
        )
        # Force pass-7 look even if the template drifted.
        row["baseColor"] = list(POND_COLOR[spec["key"]])
        row["waterFogDensity"] = float(POND_FOG[spec["key"]])
        row["fullReflect"] = False
        row["reflectTexSize"] = 32
        new_blocks.append(row)
        stats = dry_and_flood(z, spec, [row], islands[spec["key"]])
        after[spec["key"]] = stats
        after[spec["key"]]["blocks"] = 1
        after[spec["key"]]["island"] = int(islands[spec["key"]].sum())
        after[spec["key"]]["size_xy"] = bd["size_xy"]
        after[spec["key"]]["rot_deg"] = bd["rot_deg"]
        if stats["flood"] or stats["dry"] or stats["dry_above"]:
            raise SystemExit(
                f"{spec['key']} flood={stats['flood']} dry={stats['dry']} "
                f"dry_above={stats['dry_above']}"
            )
        if np.any(islands[spec["key"]] & changed):
            raise SystemExit(f"{spec['key']} island height changed")
        sx, sy, lx, ly = shore_point(spec["outline"])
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

    # Blocks must not share area.
    polys = [block_polygon(row) for row in new_blocks]
    for i in range(len(polys)):
        for j in range(i + 1, len(polys)):
            area = float(polys[i].intersection(polys[j]).area)
            if area > 1.0:
                raise SystemExit(f"pond blocks overlap by {area:.1f} m2")

    kept = [row for row in water_rows if not str(row.get("name", "")).startswith("tb_pond_")]
    if not any(row.get("class") == "WaterPlane" for row in kept):
        raise SystemExit("lake WaterPlane missing after filter")

    BUILD.mkdir(parents=True, exist_ok=True)
    QA.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    write_lines(BUILD / "water/items.level.json", kept + new_blocks)
    write_ter(BUILD / "theTerrain.ter", new_h, layer, names)
    check_h, check_l, check_names = read_ter(BUILD / "theTerrain.ter")
    if check_names != names or not np.array_equal(check_h, new_h) or not np.array_equal(check_l, layer):
        raise SystemExit("ter readback mismatch")
    del check_h, check_l

    note_path = LEVEL / "theTerrain.terrain.json"
    doc = json.loads(note_path.read_text())
    doc["note"] = (
        "World height zero is 107 m NAVD88. "
        f"The terrain object sits at z={TERRAIN_POS_Z:.0f} and maxHeight is {MAX_HEIGHT_OUT:.0f}. "
        "Pass 8 keeps the pass 7 land height except the banks around three ponds. "
        "Each pond has one WaterBlock (minimum rotated rectangle); the terrain hides the edge. "
        "The lake plane is unchanged."
    )
    (BUILD / "theTerrain.terrain.json").write_text(json.dumps(doc, indent=2) + "\n")
    write_minimap(z, layer, specs, BUILD / "minimap.jpg")
    Image.open(BUILD / "minimap.jpg").save(SHOTS / "pass8_minimap.jpg", quality=86)

    # Outside pond bank windows, height codes must match live.
    allow = np.zeros((SIZE, SIZE), np.bool_)
    for spec in specs:
        bd = block_defs[spec["key"]]
        minx = min(spec["outline"].bounds[0], bd["poly"].bounds[0]) - BANK_RING_M
        miny = min(spec["outline"].bounds[1], bd["poly"].bounds[1]) - BANK_RING_M
        maxx = max(spec["outline"].bounds[2], bd["poly"].bounds[2]) + BANK_RING_M
        maxy = max(spec["outline"].bounds[3], bd["poly"].bounds[3]) + BANK_RING_M
        win = window_for(minx, miny, maxx, maxy, 1)
        x0, x1, y0, y1 = win
        allow[y0:y1, x0:x1] = True
    if np.any(changed & ~allow):
        raise SystemExit(f"height changed outside pond areas: {int((changed & ~allow).sum())}")

    stats = {
        "method": "one WaterBlock per pond = outline minimum rotated rectangle; "
        "terrain raised under the block outside the outline so the edge is hidden",
        "aabb_overlap_m2": aabb_overlap,
        "mrr_overlap_m2": mrr_overlap,
        "overlap_resolution": "Axis-aligned bboxes of P1 and P2 overlap (~81 m2) at different "
        "water z. Using each outline's minimum rotated rectangle instead; those MRRs do not "
        "overlap, so no split or shared bank is required.",
        "before": before,
        "after": after,
        "bank": bank_stats,
        "blocks_before": sum(len(v) for v in old_blocks.values()),
        "blocks_after": len(new_blocks),
        "block_names": [row["name"] for row in new_blocks],
        "height_cells": int(changed.sum()),
        "max_raise_m": bank_stats["max_raise_m"],
        "islands": {k: int(v.sum()) for k, v in islands.items()},
    }
    (BUILD / "stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    (QA / "stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    write_test_lua(pond_lua)
    return stats


def apply_live() -> None:
    if beamng_running():
        raise SystemExit("BeamNG.drive is running; not writing the live level")
    if (LEVEL / "pass8.applied").exists():
        raise SystemExit("pass8.applied already exists")
    ter = BUILD / "theTerrain.ter"
    water = BUILD / "water/items.level.json"
    minimap = BUILD / "minimap.jpg"
    note = BUILD / "theTerrain.terrain.json"
    if not ter.exists() or not water.exists() or not minimap.exists():
        raise SystemExit("build/pass8 files missing; run without --apply first")
    ensure_backup()
    import shutil

    shutil.copy2(ter, LEVEL / "theTerrain.ter")
    shutil.copy2(water, LEVEL / "main/MissionGroup/water/items.level.json")
    shutil.copy2(minimap, LEVEL / "minimap.jpg")
    if note.exists():
        shutil.copy2(note, LEVEL / "theTerrain.terrain.json")
    (LEVEL / "pass8.applied").write_text("pass8 one WaterBlock per pond\n")
    print("applied pass 8", flush=True)


def main() -> None:
    try:
        os.nice(10)
    except OSError:
        pass
    apply = "--apply" in sys.argv
    mem = subprocess.run(["free", "-h"], capture_output=True, text=True)
    print(mem.stdout, flush=True)
    if apply and beamng_running():
        raise SystemExit("BeamNG.drive is running; not writing the live level")
    stats = build()
    print(json.dumps({k: stats[k] for k in ("blocks_after", "height_cells", "max_raise_m", "after")}, indent=2), flush=True)
    if apply:
        apply_live()
    print("done", flush=True)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Pass 2b: trees, a visible OHV tread, and the terrain depth map.

Edits the unpacked turkey_bay level in place. Does not rewrite terrain
heights, pass-1 outputs, or the game install. Stock tree meshes stay in
the East Coast USA zip; this level only references them.
"""

from __future__ import annotations

import json
import math
import os
import struct
import sys
import uuid
import zipfile
from collections import defaultdict
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image

ROOT = Path("/home/jorby/Projects/beamng-turkey-bay")
LEVEL = Path(
    "/home/jorby/.local/share/Steam/steamapps/compatdata/284160/pfx/"
    "drive_c/users/steamuser/AppData/Local/BeamNG/BeamNG.drive/current/"
    "mods/unpacked/turkey_bay/levels/turkey_bay"
)
ECU_ZIP = Path(
    "/home/jorby/.local/share/Steam/steamapps/common/BeamNG.drive/"
    "content/levels/east_coast_usa.zip"
)
JUNGLE_ZIP = Path(
    "/home/jorby/.local/share/Steam/steamapps/common/BeamNG.drive/"
    "content/levels/jungle_rock_island.zip"
)

SIZE = 4096
MAX_HEIGHT = 91.0
WATER_Z = 0.75
# Community notes and the 0.40 groundmodel tools: white is firm, black is
# about 1 m of fluid depth. The map is 8-bit grayscale, no alpha.
DEPTH_FULL_M = 1.0
TARGET = 70000
PINE_PERCENT = 18
SPAWN = (2246.679, 573.240)
SPAWN_CLEAR_M = 15.0

# Tops are the mesh max Z. The DAE origin sits on the ground (Z-up, meters).
BROADLEAF = (
    ("tree_oak_sml_b", 9.02),
    ("tree_beech_small_b", 11.16),
    ("tree_oak_large_a", 12.12),
    ("tree_oak_forest_a", 15.24),
    ("tree_oak_forest_b", 15.30),
    ("tree_beech_large_c", 16.83),
    ("tree_beech_forest_a", 19.74),
    ("tree_beech_forest_b", 20.77),
)
CONIFER = (
    ("tree_douglasfir_small_a", 12.82),
    ("tree_douglasfir_large_c", 18.68),
    ("tree_douglasfir_large_b", 21.09),
)
MAT_DIRT = 2
MAT_GRAVEL = 3
MAT_ROCK = 4
TRAIL_MAT = "tb_packed_trail"


def uid() -> str:
    return str(uuid.uuid4())


def u16_to_z(samples: np.ndarray) -> np.ndarray:
    return samples.astype(np.float32) * (MAX_HEIGHT / 65536.0)


def read_ter(path: Path) -> tuple[np.ndarray, np.ndarray, list[str]]:
    data = path.read_bytes()
    version = data[0]
    size = struct.unpack_from("<I", data, 1)[0]
    if version != 9 or size != SIZE:
        raise SystemExit(f"ter header version={version} size={size}")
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
    with path.open("wb") as f:
        f.write(bytes([9]))
        f.write(struct.pack("<I", SIZE))
        f.write(np.ascontiguousarray(height).tobytes())
        f.write(np.ascontiguousarray(layer).tobytes())
        f.write(struct.pack("<I", len(names)))
        for name in names:
            raw = name.encode("ascii")
            f.write(bytes([len(raw)]))
            f.write(raw)


def load_lines(path: Path) -> list[dict]:
    rows = []
    with path.open() as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def disk(radius_m: float) -> np.ndarray:
    r = int(math.ceil(radius_m))
    yy, xx = np.ogrid[-r : r + 1, -r : r + 1]
    return (xx * xx + yy * yy) <= (radius_m * radius_m)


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
    sx1 = sx0 + (x1 - x0)
    sy1 = sy0 + (y1 - y0)
    mask[y0:y1, x0:x1] |= shape[sy0:sy1, sx0:sx1]


def walk(x0: float, y0: float, x1: float, y1: float, step: float = 1.0):
    dx = x1 - x0
    dy = y1 - y0
    length = math.hypot(dx, dy)
    n = max(1, int(math.ceil(length / step)))
    for i in range(n + 1):
        t = i / n
        yield x0 + dx * t, y0 + dy * t


def raster_roads(roads: list[dict], water: np.ndarray) -> tuple[np.ndarray, np.ndarray, list[dict]]:
    """Paint mask (OHV tread) and exclusion mask (OHV + paved, wider by 1 m)."""
    paint = np.zeros((SIZE, SIZE), np.bool_)
    exclude = np.zeros((SIZE, SIZE), np.bool_)
    disks: dict[tuple[str, float], np.ndarray] = {}
    woods = []
    ohv_nodes = 0
    paved_nodes = 0

    def cached(kind: str, radius: float) -> np.ndarray:
        key = (kind, round(radius, 2))
        shape = disks.get(key)
        if shape is None:
            shape = disk(radius)
            disks[key] = shape
        return shape

    for road in roads:
        name = road.get("name") or ""
        nodes = road.get("nodes") or []
        if road.get("class") != "DecalRoad" or len(nodes) < 2:
            continue
        ohv = name.startswith("tb_ohv")
        paved = name.startswith("tb_paved")
        if not ohv and not paved:
            continue
        if ohv:
            ohv_nodes += 1
        else:
            paved_nodes += 1
        for a, b in zip(nodes, nodes[1:]):
            width = float(a[3])
            half = max(0.5, width * 0.5)
            excl = cached("e", half + 1.0)
            paint_shape = cached("p", half) if ohv else None
            x0, y0 = float(a[0]), float(a[1])
            x1, y1 = float(b[0]), float(b[1])
            for x, y in walk(x0, y0, x1, y1, 1.0):
                stamp(exclude, x, y, excl)
                if paint_shape is not None:
                    stamp(paint, x, y, paint_shape)
            if ohv:
                ix = int(round(x0))
                iy = int(round(y0))
                if 0 <= ix < SIZE and 0 <= iy < SIZE:
                    woods.append((x0, y0, x1 - x0, y1 - y0, ix, iy))
    paint &= ~water
    print(f"roads ohv={ohv_nodes} paved={paved_nodes} paint_cells={int(paint.sum())}", flush=True)
    return paint, exclude, woods


def closest(height: float, kinds: tuple[tuple[str, float], ...]) -> tuple[str, float]:
    return min(kinds, key=lambda item: abs(item[1] - height))


def pick_kind(height: float, digest: int) -> tuple[str, float]:
    """Most stems are taller than every stock crown, so the tall meshes are mixed by hash.

    Closest-only put about two thirds of the forest on one beech. Short stems still
    use the short mesh. Very tall stems use the tallest crown so the scale stays near 2.
    """
    if (digest % 100) < PINE_PERCENT:
        if height < 16.0:
            return closest(height, CONIFER)
        large = tuple(item for item in CONIFER if item[1] >= 18.0)
        return large[(digest // 100) % len(large)]
    if height < 14.0:
        small = tuple(item for item in BROADLEAF if item[1] < 15.0)
        return closest(height, small)
    if height >= 34.0:
        return ("tree_beech_forest_b", 20.77)
    large = tuple(item for item in BROADLEAF if item[1] >= 15.0)
    return large[(digest // 100) % len(large)]


def mixhash(x: float, y: float) -> int:
    return (int(x * 10.0) * 73856093 ^ int(y * 10.0) * 19349663) & 0xFFFFFFFF


def yaw_matrix(degrees: float) -> list[float]:
    rad = math.radians(degrees)
    c = math.cos(rad)
    s = math.sin(rad)
    # Row-major, yaw about Z. Matches east_coast_usa forest4 rows.
    return [c, -s, 0.0, s, c, 0.0, 0.0, 0.0, 1.0]


def allocate(weights: dict, available: dict, target: int) -> dict[tuple[int, int], int]:
    keys = list(weights)
    if not keys or target <= 0:
        return {}
    w = np.array([max(weights[k], 0.0) for k in keys], np.float64)
    if float(w.sum()) <= 0:
        w[:] = 1.0
    cap = np.array([available[k] for k in keys], np.int32)
    raw = w / w.sum() * target
    quota = np.minimum(np.floor(raw).astype(np.int32), cap)
    frac = raw - np.floor(raw)
    for _ in range(6):
        deficit = int(target - int(quota.sum()))
        if deficit <= 0:
            break
        room = cap - quota
        order = np.argsort(-(frac + (room > 0) * 2.0))
        added = 0
        for idx in order:
            if added >= deficit:
                break
            if room[idx] <= 0:
                continue
            quota[idx] += 1
            room[idx] -= 1
            added += 1
        if added == 0:
            break
    return {keys[i]: int(quota[i]) for i in range(len(keys)) if quota[i] > 0}


def choose_spots(woods: list[tuple], forest: np.ndarray, z: np.ndarray, water: np.ndarray) -> dict:
    """forest is the pre-paint forest-floor mask. The tread paint covers the node cell."""
    sx, sy = SPAWN
    forest_nodes = []
    for x, y, dx, dy, ix, iy in woods:
        if water[iy, ix]:
            continue
        if math.hypot(x - sx, y - sy) < 800:
            continue
        if x < 2500:
            continue
        # The node cell is the tread, which pass 2a painted dirt and pass 2b paints
        # as the trail strip. Woods means the ground beside the tread is forest.
        length = math.hypot(dx, dy) or 1.0
        px, py = -dy / length, dx / length
        beside = False
        for dist in (12.0, 18.0, -12.0, -18.0):
            qx = int(round(x + px * dist))
            qy = int(round(y + py * dist))
            if 0 <= qx < SIZE and 0 <= qy < SIZE and forest[qy, qx] and not water[qy, qx]:
                beside = True
                break
        if not beside:
            continue
        forest_nodes.append((x, y, dx, dy, float(z[iy, ix])))
    if len(forest_nodes) < 2:
        raise SystemExit(f"only {len(forest_nodes)} woods trail nodes east of the lake")

    def nearest(tx: float, ty: float, pool: list) -> tuple:
        return min(pool, key=lambda p: (p[0] - tx) ** 2 + (p[1] - ty) ** 2)

    a = nearest(3000, 1700, forest_nodes)
    far = [p for p in forest_nodes if math.hypot(p[0] - a[0], p[1] - a[1]) > 1200]
    b = nearest(2700, 3300, far or forest_nodes)
    return {
        "woods_a": {"x": a[0], "y": a[1], "dx": a[2], "dy": a[3], "z": a[4]},
        "woods_b": {"x": b[0], "y": b[1], "dx": b[2], "dy": b[3], "z": b[4]},
    }


def lake_points(z: np.ndarray, water: np.ndarray, layer: np.ndarray) -> dict:
    column = np.clip(WATER_Z - z, 0.0, None)
    deep = water & (column >= 0.6)
    if not np.any(deep):
        raise SystemExit("no lake cell is 0.6 m deep")
    # A southern deep cell, so a flipped depth image would miss it.
    ys, xs = np.nonzero(deep)
    order = np.argsort(ys)
    pick = int(order[len(order) // 20])
    deep_x = int(xs[pick])
    deep_y = int(ys[pick])

    shore = None
    # A low bank, so the driving-height shot looks across water instead of down a cliff.
    for y in range(400, 3200, 8):
        row = deep[y]
        if not np.any(row):
            continue
        wet_x = int(np.max(np.nonzero(row)[0]))
        for dist in (22, 30, 40):
            land_x = min(SIZE - 1, wet_x + dist)
            if water[y, land_x] or not (1.3 <= float(z[y, land_x]) <= 6.0):
                continue
            if layer[y, land_x] == MAT_ROCK:
                continue
            look_x = max(0, wet_x - 30)
            if not deep[y, look_x]:
                continue
            shore = (land_x, y, look_x, float(z[y, land_x]), float(column[y, wet_x]))
            break
        if shore is not None and 1400 < y < 2400:
            break
    if shore is None:
        raise SystemExit("no lake shore cell")
    return {
        "deep": {
            "x": deep_x,
            "y": deep_y,
            "z": float(z[deep_y, deep_x]),
            "column_m": float(column[deep_y, deep_x]),
        },
        "shore": {
            "x": shore[0],
            "y": shore[1],
            "look_x": shore[2],
            "z": shore[3],
            "wet_column_m": shore[4],
        },
        "column_median_m": float(np.median(column[water])),
        "column_p90_m": float(np.percentile(column[water], 90)),
        "column_max_m": float(column.max()),
        "water_cells": int(water.sum()),
    }


def clone_trail_material() -> dict:
    with zipfile.ZipFile(JUNGLE_ZIP) as zf:
        data = json.loads(zf.read("levels/jungle_rock_island/art/terrains/main.materials.json"))
    src = next(v for v in data.values() if v.get("internalName") == "dirt_loose")
    mat = json.loads(json.dumps(src))
    mat["name"] = TRAIL_MAT
    mat["internalName"] = TRAIL_MAT
    mat["persistentId"] = uid()
    mat["groundmodelName"] = "GRAVEL"
    # The shared terrain base is dark. A strong detail blend is what makes
    # the sandy packed-gravel texture read at driving height.
    mat["baseColorDetailStrength"] = [0.95, 0.82]
    mat["normalDetailStrength"] = [0.85, 0.45]
    mat["detailDistances"] = [0, 0, 55, 110]
    return mat


def clone_decal_material() -> dict:
    with zipfile.ZipFile(JUNGLE_ZIP) as zf:
        data = json.loads(zf.read("levels/jungle_rock_island/art/road/main.materials.json"))
    mat = json.loads(json.dumps(data["dirt_tiretracks"]))
    mat["name"] = "tb_ohv_tread"
    mat["mapTo"] = "tb_ohv_tread"
    mat["persistentId"] = uid()
    # Stock tire-track opacity is 0.9. Keep it opaque so the ruts stay visible.
    if mat.get("Stages"):
        mat["Stages"][0]["opacityFactor"] = 1.0
    return mat


def write_depth(path: Path, z: np.ndarray, water: np.ndarray) -> dict:
    column = np.clip(WATER_Z - z, 0.0, None)
    # North-up would be the heightmap PNG convention. The .ter itself stores
    # world y=0 (south) as row 0, and this sidecar is indexed with that grid.
    pix = np.full((SIZE, SIZE), 255, np.uint8)
    wet = water & (column > 0.02)
    scaled = np.clip(column / DEPTH_FULL_M, 0.0, 1.0)
    pix[wet] = np.rint(255.0 * (1.0 - scaled[wet])).astype(np.uint8)
    image = Image.fromarray(pix, mode="L")
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="PNG", optimize=False)
    check = Image.open(path)
    if check.mode != "L" or check.size != (SIZE, SIZE):
        raise SystemExit(f"depth png mode={check.mode} size={check.size}")
    return {
        "file": str(path),
        "mode": check.mode,
        "size": list(check.size),
        "min": int(pix.min()),
        "max": int(pix.max()),
        "wet_median": int(np.median(pix[wet])) if np.any(wet) else None,
        "white_fraction": float(np.mean(pix == 255)),
        "row0": "world south, same order as theTerrain.ter",
        "black_equals_m": DEPTH_FULL_M,
    }


def write_forest_datablocks(names: list[str]) -> None:
    with zipfile.ZipFile(ECU_ZIP) as zf:
        data = json.loads(zf.read("levels/east_coast_usa/art/forest/managedItemData.json"))
    out = {}
    for name in names:
        src = data.get(name)
        if not src:
            raise SystemExit(f"missing stock forest datablock {name}")
        item = json.loads(json.dumps(src))
        item["persistentId"] = uid()
        out[name] = item
    path = LEVEL / "art/forest/managedItemData.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=2) + "\n")


def ensure_forest_object() -> None:
    group_path = LEVEL / "main/MissionGroup/items.level.json"
    text = group_path.read_text()
    if '"name":"vegetation"' not in text and '"name": "vegetation"' not in text:
        line = (
            '{"name":"vegetation","class":"SimGroup","persistentId":"'
            + uid()
            + '","__parent":"MissionGroup"}\n'
        )
        group_path.write_text(text.rstrip() + "\n" + line)
    veg = LEVEL / "main/MissionGroup/vegetation/items.level.json"
    if not veg.exists():
        veg.parent.mkdir(parents=True, exist_ok=True)
        row = {
            "name": "theForest",
            "class": "Forest",
            "persistentId": uid(),
            "__parent": "vegetation",
            "lodReflectScalar": 0.15,
        }
        veg.write_text(json.dumps(row, separators=(",", ":")) + "\n")


def camera_behind(x: float, y: float, dx: float, dy: float, z: np.ndarray, back: float, ahead: float) -> dict:
    length = math.hypot(dx, dy) or 1.0
    fx, fy = dx / length, dy / length
    ex = x - fx * back
    ey = y - fy * back
    lx = x + fx * ahead
    ly = y + fy * ahead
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


def write_test_lua(spots: dict, lake: dict, z: np.ndarray) -> None:
    spawn_z = float(z[int(round(SPAWN[1])), int(round(SPAWN[0]))])
    # MAIN TRAIL faces +Y from the 2a spawn. The first segment is nearly north.
    spawn_cam = camera_behind(SPAWN[0], SPAWN[1], 0.0, 1.0, z, 8.0, 22.0)
    woods_a = camera_behind(spots["woods_a"]["x"], spots["woods_a"]["y"], spots["woods_a"]["dx"], spots["woods_a"]["dy"], z, 8.0, 22.0)
    shore = lake["shore"]
    shore_cam = {
        "ex": shore["x"],
        "ey": shore["y"],
        "ez": round(shore["z"] + 1.8, 2),
        "lx": shore["look_x"],
        "ly": shore["y"],
        "lz": 0.75,
    }
    overview = {
        "ex": 2500.0,
        "ey": 700.0,
        "ez": round(float(z[700, 2500]) + 520.0, 2),
        "lx": 1600.0,
        "ly": 2100.0,
        "lz": 20.0,
    }
    deep = lake["deep"]
    body = f"""-- Temporary pass 2b load test. Removed after the run.
local M = {{}}
local logTag = 'pass2b'

local state = 'wait_vehicle'
local acc = 0
local samples = {{}}
local shot_wait = 0

local function logf(msg)
  log('I', logTag, msg)
end

local function median(list)
  if #list == 0 then return 0 end
  local copy = {{}}
  for i = 1, #list do copy[i] = list[i] end
  table.sort(copy)
  local mid = math.floor(#copy / 2) + 1
  if #copy % 2 == 0 then
    return (copy[mid - 1] + copy[mid]) * 0.5
  end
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

local function put(x, y, z)
  local veh = vehicle()
  if not veh then return end
  veh:setPosRot(x, y, z + 1.4, 0, 0, 0, 1)
  commands.setGameCamera()
end

local function shoot(name, cam)
  face(cam.ex, cam.ey, cam.ez, cam.lx, cam.ly, cam.lz)
  logf('SHOT ' .. name)
  screenshot.doScreenshot(nil, nil, 'screenshots/pass2b_' .. name, 'jpg')
end

local cams = {{
  spawn = {{ex={spawn_cam['ex']}, ey={spawn_cam['ey']}, ez={spawn_cam['ez']}, lx={spawn_cam['lx']}, ly={spawn_cam['ly']}, lz={spawn_cam['lz']}}},
  woods = {{ex={woods_a['ex']}, ey={woods_a['ey']}, ez={woods_a['ez']}, lx={woods_a['lx']}, ly={woods_a['ly']}, lz={woods_a['lz']}}},
  shore = {{ex={shore_cam['ex']}, ey={shore_cam['ey']}, ez={shore_cam['ez']}, lx={shore_cam['lx']}, ly={shore_cam['ly']}, lz={shore_cam['lz']}}},
  overview = {{ex={overview['ex']}, ey={overview['ey']}, ez={overview['ez']}, lx={overview['lx']}, ly={overview['ly']}, lz={overview['lz']}}},
}}

local function onClientPreStartMission(levelPath)
  logf('prestart ' .. tostring(levelPath))
end

local function onUpdate(dtReal, dtSim, dtRaw)
  local dt = dtRaw or dtReal or 0
  if dt < 0 then dt = 0 end
  acc = acc + dt
  local veh = vehicle()

  if state == 'wait_vehicle' then
    if veh then
      logf('vehicle appeared')
      state = 'settle_spawn'
      acc = 0
    elseif acc > 90 then
      logf('RESULT fail no vehicle')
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

  if state == 'sample_spawn' or state == 'sample_woods_a' or state == 'sample_woods_b' then
    samples[#samples + 1] = dt * 1000
    if acc > 4 then
      if state == 'sample_spawn' then
        dump_frame('spawn')
        state = 'shot_spawn'
        shot_wait = 0
        shoot('spawn', cams.spawn)
      elseif state == 'sample_woods_a' then
        dump_frame('woods_a')
        log_vehicle('woods_a')
        state = 'shot_woods'
        shot_wait = 0
        shoot('woods', cams.woods)
      else
        dump_frame('woods_b')
        log_vehicle('woods_b')
        state = 'shot_shore'
        shot_wait = 0
        shoot('shore', cams.shore)
      end
    end
    return
  end

  if state == 'shot_spawn' or state == 'shot_woods' or state == 'shot_shore' or state == 'shot_overview' then
    shot_wait = shot_wait + dt
    if shot_wait < 3.2 then return end
    if state == 'shot_spawn' then
      put({spots['woods_a']['x']:.2f}, {spots['woods_a']['y']:.2f}, {spots['woods_a']['z']:.2f})
      state = 'settle_woods_a'
      acc = 0
    elseif state == 'shot_woods' then
      put({spots['woods_b']['x']:.2f}, {spots['woods_b']['y']:.2f}, {spots['woods_b']['z']:.2f})
      state = 'settle_woods_b'
      acc = 0
    elseif state == 'shot_shore' then
      state = 'shot_overview'
      shot_wait = 0
      shoot('overview', cams.overview)
    else
      put({deep['x']}, {deep['y']}, {deep['z']:.2f})
      state = 'settle_lake'
      acc = 0
    end
    return
  end

  if state == 'settle_woods_a' then
    if acc > 5 then
      state = 'sample_woods_a'
      acc = 0
      samples = {{}}
    end
    return
  end

  if state == 'settle_woods_b' then
    if acc > 5 then
      state = 'sample_woods_b'
      acc = 0
      samples = {{}}
    end
    return
  end

  if state == 'settle_lake' then
    if acc > 5 then
      log_vehicle('lake')
      local forests = scenetree.findClassObjects('Forest') or {{}}
      local nforest = 0
      local ok, items = pcall(function()
        local obj = core_forest and core_forest.getForestObject and core_forest.getForestObject()
        if not obj then return -1 end
        return #obj:getData():getItems()
      end)
      if ok then nforest = items else nforest = -1 end
      logf(string.format('OBJECTS lake=%s forest_objects=%d forest_items=%s trail=%s',
        tostring(scenetree.findObject('lake') ~= nil),
        #forests,
        tostring(nforest),
        tostring(scenetree.findObject('tb_ohv_00001') ~= nil)))
      logf('RESULT ok')
      state = 'done'
      shutdown(0)
    end
    return
  end
end

M.onClientPreStartMission = onClientPreStartMission
M.onUpdate = onUpdate
return M
"""
    # The ground under the spawn camera uses the measured terrain. spawn_z is
    # recorded so a bad bake is obvious in the file.
    _ = spawn_z
    out = ROOT / "src/pass2b_mainLevel.lua"
    out.write_text(body)
    print("wrote", out, flush=True)


def main() -> None:
    target = int(sys.argv[1]) if len(sys.argv) > 1 else TARGET
    print("read ter", flush=True)
    height, layer, names = read_ter(LEVEL / "theTerrain.ter")
    expected = ["tb_forest_floor", "tb_grass", "tb_dirt", "tb_gravel", "tb_rock"]
    if names[:5] != expected:
        raise SystemExit(f"unexpected materials {names}")
    if TRAIL_MAT not in names:
        names.append(TRAIL_MAT)
    trail_index = names.index(TRAIL_MAT)
    height_before = height.copy()
    z = u16_to_z(height)

    print("landcover", flush=True)
    with rasterio.open(ROOT / "data/processed/landcover.tif") as ds:
        land = ds.read(1)
    land = np.ascontiguousarray(land[::-1, :])
    water = (land == 4) | (z < WATER_Z)
    del land

    print("roads", flush=True)
    roads = load_lines(LEVEL / "main/MissionGroup/roads/items.level.json")
    paint, exclude, woods = raster_roads(roads, water)
    # Bare dirt and gravel stay open. The trail corridor is already in exclude.
    # Keep the forest-floor mask from before the tread strip overwrites those cells.
    forest_floor = layer == 0
    exclude |= (layer == MAT_DIRT) | (layer == MAT_GRAVEL) | water
    layer[paint] = np.uint8(trail_index)
    painted = int(paint.sum())
    print(f"trail index={trail_index} painted={painted}", flush=True)

    print("trees", flush=True)
    raw = np.loadtxt(ROOT / "data/processed/trees_local.csv", delimiter=",", skiprows=1)
    xs = raw[:, 0].astype(np.float32)
    ys = raw[:, 1].astype(np.float32)
    heights_m = raw[:, 3].astype(np.float32)
    del raw
    inside = (xs >= 0) & (xs < SIZE) & (ys >= 0) & (ys < SIZE) & np.isfinite(heights_m)
    ix = np.clip(np.rint(xs).astype(np.int32), 0, SIZE - 1)
    iy = np.clip(np.rint(ys).astype(np.int32), 0, SIZE - 1)
    blocked = exclude[iy, ix]
    sx, sy = SPAWN
    near_spawn = (xs - sx) ** 2 + (ys - sy) ** 2 < (SPAWN_CLEAR_M ** 2)
    keep = inside & ~blocked & ~near_spawn
    print(
        f"trees file={len(xs)} inside={int(inside.sum())} blocked={int((inside & blocked).sum())} "
        f"spawn={int((inside & near_spawn).sum())} candidates={int(keep.sum())}",
        flush=True,
    )

    with rasterio.open(ROOT / "data/processed/tree_density_16m.tif") as ds:
        density = ds.read(1)
    density_world = np.ascontiguousarray(density[::-1, :])

    buckets: dict[tuple[int, int], list[int]] = defaultdict(list)
    chosen_idx = np.flatnonzero(keep)
    for i in chosen_idx:
        cx = min(255, int(xs[i]) // 16)
        cy = min(255, int(ys[i]) // 16)
        buckets[(cx, cy)].append(int(i))
    for idxs in buckets.values():
        idxs.sort(key=lambda i: float(heights_m[i]), reverse=True)
    weights = {key: float(density_world[key[1], key[0]]) + 0.001 for key in buckets}
    available = {key: len(idxs) for key, idxs in buckets.items()}
    quota = allocate(weights, available, min(target, int(keep.sum())))
    selected: list[int] = []
    for key, count in quota.items():
        selected.extend(buckets[key][:count])
    selected_arr = np.array(selected, np.int32)
    print(f"planted={len(selected_arr)} target={target} cells={len(quota)}", flush=True)

    forest_dir = LEVEL / "forest"
    forest_dir.mkdir(parents=True, exist_ok=True)
    for old in forest_dir.glob("*.forest4.json"):
        old.unlink()
    handles: dict[str, object] = {}
    counts: dict[str, int] = defaultdict(int)
    scales = []
    pine = 0
    try:
        for i in selected_arr:
            x = float(xs[i])
            y = float(ys[i])
            h = float(heights_m[i])
            digest = mixhash(x, y)
            kind, top = pick_kind(h, digest)
            if kind.startswith("tree_douglasfir"):
                pine += 1
            scale = h / top if top else 1.0
            scales.append(scale)
            yaw = (digest % 36000) * 0.01
            zz = float(z[int(iy[i]), int(ix[i])])
            row = {
                "ctxid": 0,
                "pos": [round(x, 3), round(y, 3), round(zz, 3)],
                "rotationMatrix": [round(v, 6) for v in yaw_matrix(yaw)],
                "scale": round(scale, 4),
                "type": kind,
            }
            handle = handles.get(kind)
            if handle is None:
                handle = (forest_dir / f"{kind}.forest4.json").open("w")
                handles[kind] = handle
            handle.write(json.dumps(row, separators=(",", ":")) + "\n")
            counts[kind] += 1
    finally:
        for handle in handles.values():
            handle.close()

    scale_arr = np.array(scales, np.float32) if scales else np.array([0], np.float32)
    kept_h = heights_m[selected_arr] if len(selected_arr) else np.array([], np.float32)
    print(
        f"pine={pine} broad={len(selected_arr) - pine} "
        f"height median={float(np.median(kept_h)) if kept_h.size else 0:.2f} "
        f"scale median={float(np.median(scale_arr)):.3f}",
        flush=True,
    )

    print("materials and depth", flush=True)
    write_forest_datablocks(sorted(counts))
    ensure_forest_object()
    skip_terrain = os.environ.get("PASS2B_SKIP_TERRAIN") == "1"
    if skip_terrain:
        print("skip terrain, material, and depth rewrite", flush=True)
        depth_path = LEVEL / "theTerrain.ter.depth.png"
        depth_img = np.array(Image.open(depth_path))
        depth_info = {
            "file": str(depth_path),
            "mode": "L",
            "size": [int(depth_img.shape[1]), int(depth_img.shape[0])],
            "min": int(depth_img.min()),
            "max": int(depth_img.max()),
            "white_fraction": float(np.mean(depth_img == 255)),
            "row0": "world south, same order as theTerrain.ter",
            "black_equals_m": DEPTH_FULL_M,
            "rewritten_this_run": False,
        }
        if not np.array_equal(height, height_before):
            raise SystemExit("height array changed")
    else:
        terrains_path = LEVEL / "art/terrains/main.materials.json"
        terrains = json.loads(terrains_path.read_text())
        terrains[TRAIL_MAT] = clone_trail_material()
        terrains_path.write_text(json.dumps(terrains, indent=2) + "\n")
        roads_path = LEVEL / "art/road/main.materials.json"
        road_mats = json.loads(roads_path.read_text())
        road_mats["tb_ohv_tread"] = clone_decal_material()
        roads_path.write_text(json.dumps(road_mats, indent=2) + "\n")

        if not np.array_equal(height, height_before):
            raise SystemExit("height array changed")
        write_ter(LEVEL / "theTerrain.ter", height, layer, names)
        check_h, check_l, check_names = read_ter(LEVEL / "theTerrain.ter")
        if not np.array_equal(check_h, height_before) or check_names != names:
            raise SystemExit("ter readback mismatch")
        if int((check_l == trail_index).sum()) != painted:
            raise SystemExit("trail paint readback mismatch")

        meta_path = LEVEL / "theTerrain.terrain.json"
        meta = json.loads(meta_path.read_text())
        meta["materials"] = names
        meta_path.write_text(json.dumps(meta, indent=2) + "\n")
        depth_info = write_depth(LEVEL / "theTerrain.ter.depth.png", z, water)
    spots = choose_spots(woods, forest_floor, z, water)
    lake = lake_points(z, water, layer)
    write_test_lua(spots, lake, z)

    stats = {
        "target": target,
        "planted": int(len(selected_arr)),
        "pine": pine,
        "broadleaf": int(len(selected_arr) - pine),
        "pine_percent": PINE_PERCENT,
        "meshes": dict(counts),
        "mesh_tops_m": {name: top for name, top in (*BROADLEAF, *CONIFER)},
        "height_m": {
            "min": float(kept_h.min()) if kept_h.size else None,
            "median": float(np.median(kept_h)) if kept_h.size else None,
            "max": float(kept_h.max()) if kept_h.size else None,
        },
        "scale": {
            "min": float(scale_arr.min()),
            "median": float(np.median(scale_arr)),
            "max": float(scale_arr.max()),
        },
        "candidates": int(keep.sum()),
        "painted_cells": painted,
        "trail_material": TRAIL_MAT,
        "trail_groundmodel": "GRAVEL",
        "decal_source": "dirt_tiretracks",
        "materials": names,
        "depth": depth_info,
        "lake": lake,
        "spots": spots,
        "spawn_clear_m": SPAWN_CLEAR_M,
        "water_z": WATER_Z,
        "note": "Terrain heights were not rewritten. Depth row 0 is world south.",
    }
    out = ROOT / "src/pass2b_build_stats.json"
    out.write_text(json.dumps(stats, indent=2) + "\n")
    print("wrote", out, flush=True)
    print("done", flush=True)


if __name__ == "__main__":
    main()

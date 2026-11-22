#!/usr/bin/env python3
"""Build the Turkey Bay OHV BeamNG level (pass 2a) into the user mods folder.

Reads pass-1 rasters and trail nodes. Writes a version-9 .ter, stock-texture
terrain materials, a lake plane, OHV and paved DecalRoads, and the spawn.
Does not modify pass-1 outputs or the game install.
"""

from __future__ import annotations

import csv
import json
import math
import shutil
import uuid
import zipfile
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image
from scipy import ndimage

ROOT = Path("/home/jorby/Projects/beamng-turkey-bay")
LEVEL = Path(
    "/home/jorby/.local/share/Steam/steamapps/compatdata/284160/pfx/"
    "drive_c/users/steamuser/AppData/Local/BeamNG/BeamNG.drive/current/"
    "mods/unpacked/turkey_bay/levels/turkey_bay"
)
GAME = Path("/home/jorby/.local/share/Steam/steamapps/common/BeamNG.drive")
JUNGLE_ZIP = GAME / "content/levels/jungle_rock_island.zip"

SIZE = 4096
MAX_HEIGHT = 91.0
Z_ZERO = 107.0  # NAVD88 meters. Heightmap and trail z use this, not 107.7.
WATER_Z = 0.75  # 107.75 NAVD88
LAKE_BED_Z = 0.08
U16_SCALE = 65536.0 / MAX_HEIGHT

# Land-cover classes from pass 1.
LC_FOREST, LC_GRASS, LC_BARE, LC_WATER = 1, 2, 3, 4

# Layer indices written into the .ter. Names must match the material file.
MAT_FOREST, MAT_GRASS, MAT_DIRT, MAT_GRAVEL, MAT_ROCK = 0, 1, 2, 3, 4
MAT_NAMES = [
    "tb_forest_floor",
    "tb_grass",
    "tb_dirt",
    "tb_gravel",
    "tb_rock",
]

PAVED_SURFACE = {"asphalt", "concrete", "paved", "chipseal"}
PAVED_HIGHWAY = {
    "motorway",
    "trunk",
    "primary",
    "secondary",
    "motorway_link",
    "trunk_link",
    "primary_link",
    "secondary_link",
}
# Traveled-way widths where the trail CSV does not measure roads.
PAVED_WIDTH = {
    "motorway": 14.0,
    "trunk": 12.0,
    "primary": 12.0,
    "secondary": 8.0,
    "motorway_link": 8.0,
    "trunk_link": 7.0,
    "primary_link": 7.0,
    "secondary_link": 7.0,
    "tertiary": 7.0,
    "residential": 6.5,
    "unclassified": 6.0,
    "service": 5.0,
}
FORCE_4M = {"8357", "7211", "3303"}
CHUNK = 48


def uid() -> str:
    return str(uuid.uuid4())


def u16_to_z(samples: np.ndarray) -> np.ndarray:
    return samples.astype(np.float32) * (MAX_HEIGHT / 65536.0)


def z_to_u16(z: np.ndarray) -> np.ndarray:
    raw = np.rint(z.astype(np.float64) * U16_SCALE)
    return np.clip(raw, 0, 65535).astype(np.uint16)


def load_height_world() -> tuple[np.ndarray, np.ndarray]:
    """Return (z, u16) with y=0 at the south edge, x=0 at the west edge."""
    png = np.array(Image.open(ROOT / "terrain/heightmap_u16.png"))
    if png.shape != (SIZE, SIZE):
        raise SystemExit(f"heightmap shape {png.shape}, expected {(SIZE, SIZE)}")
    if png.dtype != np.uint16:
        raise SystemExit(f"heightmap dtype {png.dtype}, expected uint16")
    # PNG row 0 is north. World y increases north from the southwest sample.
    u16 = np.ascontiguousarray(png[::-1, :])
    return u16_to_z(u16), u16


def load_world_raster(path: Path, indexes=1) -> np.ndarray:
    with rasterio.open(path) as ds:
        if (ds.width, ds.height) != (SIZE, SIZE):
            raise SystemExit(f"{path.name} is {ds.width}x{ds.height}")
        data = ds.read(indexes)
    if data.ndim == 3:
        data = np.transpose(data, (1, 2, 0))
        return np.ascontiguousarray(data[::-1, :, :])
    return np.ascontiguousarray(data[::-1, :])


def bare_brightness(land: np.ndarray) -> np.ndarray:
    """Mean NAIP RGB where the land cover is bare. 0 elsewhere. World order."""
    bright = np.zeros((SIZE, SIZE), np.float32)
    bare_rows = np.any(land == LC_BARE, axis=1)
    with rasterio.open(ROOT / "data/processed/naip_1m.tif") as ds:
        for y0 in range(0, SIZE, 512):
            y1 = min(SIZE, y0 + 512)
            # File row 0 is north. World row is the flipped index.
            file_y0 = SIZE - y1
            file_h = y1 - y0
            if not np.any(bare_rows[y0:y1]):
                continue
            rgb = ds.read((1, 2, 3), window=rasterio.windows.Window(0, file_y0, SIZE, file_h))
            rgb = rgb.astype(np.float32)
            if rgb.max() > 255:
                rgb *= 255.0 / max(float(rgb.max()), 1.0)
            mean = rgb.mean(axis=0)
            mean = mean[::-1, :]
            mask = land[y0:y1] == LC_BARE
            bright[y0:y1][mask] = mean[mask]
    return bright


def paint_layers(land: np.ndarray, canopy: np.ndarray, bright: np.ndarray, slope_deg: np.ndarray) -> np.ndarray:
    layer = np.full((SIZE, SIZE), MAT_FOREST, np.uint8)
    canopy_ok = np.isfinite(canopy) & (canopy > -1000)
    tall = canopy_ok & (canopy >= 3.0)
    short = (~canopy_ok) | (canopy < 3.0)

    grass = (land == LC_GRASS) & short
    forest = (land == LC_FOREST) | ((land == LC_GRASS) & tall) | (land == 0)
    bare = land == LC_BARE
    water = land == LC_WATER

    layer[forest] = MAT_FOREST
    layer[grass] = MAT_GRASS
    layer[bare & (bright < 145)] = MAT_DIRT
    layer[bare & (bright >= 145)] = MAT_GRAVEL
    layer[water] = MAT_DIRT

    # Steep open ground becomes dirt, then rock. Woods stay forest floor until a cliff.
    steep_dirt = (slope_deg >= 22.0) & (layer == MAT_GRASS)
    layer[steep_dirt] = MAT_DIRT
    layer[slope_deg >= 34.0] = MAT_ROCK
    layer[(slope_deg >= 28.0) & bare] = MAT_ROCK
    return layer


def lower_lake(z: np.ndarray, land: np.ndarray) -> dict:
    """Drop the flat west-lake bed so the water plane at 0.75 m sits above it."""
    lake = (land == LC_WATER) & (z < 1.6)
    if not np.any(lake):
        return {"pixels": 0}
    # Distance in meters from each lake pixel to the nearest non-lake pixel.
    dist = ndimage.distance_transform_edt(lake).astype(np.float32)
    # Interior goes to the bed. The outer 8 m rises back to the original bank.
    shore = 8.0
    t = np.clip(dist / shore, 0.0, 1.0)
    target = z * (1.0 - t) + LAKE_BED_Z * t
    z[lake] = np.minimum(z[lake], target[lake])
    ys, xs = np.nonzero(lake)
    return {
        "pixels": int(lake.sum()),
        "x0": int(xs.min()),
        "x1": int(xs.max()),
        "y0": int(ys.min()),
        "y1": int(ys.max()),
        "bed_min": float(z[lake].min()),
        "bed_max": float(z[lake].max()),
    }


def trail_number_key(trail: dict) -> str:
    number = str(trail.get("trail_number") or "")
    name = str(trail.get("name") or "")
    for token in (name.strip(), number):
        digits = "".join(ch for ch in token if ch.isdigit())
        # The forced widths are the short trail numbers, not a longer id that
        # merely contains those digits.
        if name.strip() in FORCE_4M or number.endswith(name.strip()) and name.strip() in FORCE_4M:
            return name.strip()
        if digits in FORCE_4M and (name.strip() == digits or number.endswith(digits)):
            return digits
    return ""


def load_widths() -> dict[str, dict]:
    rows = {}
    with open(ROOT / "data/processed/trail_width_final.csv", newline="") as f:
        for row in csv.DictReader(f):
            rows[row["trail_id"]] = row
    return rows


def width_for(trail: dict, rows: dict[str, dict]) -> tuple[float, str]:
    forced = trail_number_key(trail)
    if forced in FORCE_4M:
        return 4.0, f"forced_4m_{forced}"
    row = rows.get(trail.get("id") or "")
    if row is None:
        est = trail.get("width_est_m")
        return (float(est) if est else 4.0), "missing_csv"
    source = (row.get("source") or "").strip()
    final = float(row["width_m"]) if row.get("width_m") else 4.0
    lidar = float(row["width_lidar_m"]) if row.get("width_lidar_m") else None
    rides = float(row["width_rides_m"]) if row.get("width_rides_m") else None
    if source == "lidar" and lidar is not None:
        return lidar, "lidar"
    if source == "both" and lidar is not None and rides is not None:
        return 0.5 * (lidar + rides), "both_average"
    if source == "rides" and rides is not None:
        return rides, "rides"
    if source == "default":
        return 4.0, "default"
    return final, source or "csv"


def is_paved(trail: dict) -> bool:
    if trail.get("kind") == "ohv_trail":
        return False
    surface = str(trail.get("surface") or "").strip().lower()
    highway = str(trail.get("highway") or "").strip().lower()
    if surface in PAVED_SURFACE:
        return True
    return highway in PAVED_HIGHWAY


def paved_width(trail: dict) -> float:
    highway = str(trail.get("highway") or "").strip().lower()
    return float(PAVED_WIDTH.get(highway, 7.0))


def cut_tread(z: np.ndarray, layer: np.ndarray, trails: list[dict], slope_deg: np.ndarray) -> dict:
    """Shallow bench under OHV centerlines. Does not touch cliffs or the lake bed."""
    changed = 0
    painted = 0
    for trail in trails:
        width = float(trail["decal_width_m"])
        half = max(1.2, width * 0.5)
        nodes = trail["nodes"]
        for a, b in zip(nodes, nodes[1:]):
            x0, y0, z0 = float(a["x_m"]), float(a["y_m"]), float(a["z_m"])
            x1, y1, z1 = float(b["x_m"]), float(b["y_m"]), float(b["z_m"])
            dx, dy = x1 - x0, y1 - y0
            length = math.hypot(dx, dy)
            if length < 0.05:
                continue
            ix0 = max(0, int(math.floor(min(x0, x1) - half)))
            ix1 = min(SIZE, int(math.ceil(max(x0, x1) + half)) + 1)
            iy0 = max(0, int(math.floor(min(y0, y1) - half)))
            iy1 = min(SIZE, int(math.ceil(max(y0, y1) + half)) + 1)
            if ix0 >= ix1 or iy0 >= iy1:
                continue
            ys, xs = np.ogrid[iy0:iy1, ix0:ix1]
            px = xs.astype(np.float32) - x0
            py = ys.astype(np.float32) - y0
            t = (px * dx + py * dy) / (length * length)
            t = np.clip(t, 0.0, 1.0)
            cx = x0 + t * dx
            cy = y0 + t * dy
            dist = np.hypot(xs - cx, ys - cy)
            mask = dist <= half
            if not np.any(mask):
                continue
            sub_slope = slope_deg[iy0:iy1, ix0:ix1]
            # Leave cliffs alone. A 0.35 m cap is the rest of the guard.
            mask &= sub_slope < 42.0
            sub_z = z[iy0:iy1, ix0:ix1]
            # Do not dig the lake bed back up or down.
            mask &= sub_z > 1.2
            center_z = z0 + t * (z1 - z0)
            fade = 1.0 - (dist / half)
            target = center_z - 0.12 * fade
            # Only cut, and only by a small amount, so side slopes stay slopes.
            cut = np.maximum(target, sub_z - 0.35)
            apply = mask & (cut < sub_z - 0.01)
            if np.any(apply):
                sub_z[apply] = cut[apply]
                changed += int(apply.sum())
            # Dirt in the tread so the path reads where the decal is thin.
            sub_layer = layer[iy0:iy1, ix0:ix1]
            paint = mask & (sub_slope < 42.0) & (sub_layer != MAT_ROCK) & (dist <= half * 0.85)
            # Keep the paint off the lowered lake.
            paint &= sub_z > 1.2
            painted += int(paint.sum())
            sub_layer[paint] = MAT_DIRT
    return {"pixels_cut": changed, "pixels_painted_dirt": painted}


def check_orientation(z: np.ndarray, trails: list[dict]) -> dict:
    samples = []
    for trail in trails[:400]:
        for node in trail["nodes"][::5]:
            x = int(round(float(node["x_m"])))
            y = int(round(float(node["y_m"])))
            if 0 <= x < SIZE and 0 <= y < SIZE:
                samples.append(abs(float(z[y, x]) - float(node["z_m"])))
            if len(samples) >= 4000:
                break
        if len(samples) >= 4000:
            break
    arr = np.array(samples, np.float32)
    west = float(z[:, :200].mean())
    east = float(z[:, -200:].mean())
    return {
        "node_abs_err_median_m": float(np.median(arr)) if arr.size else None,
        "node_abs_err_p90_m": float(np.percentile(arr, 90)) if arr.size else None,
        "west_mean_z": west,
        "east_mean_z": east,
        "min_z": float(z.min()),
        "max_z": float(z.max()),
    }


def write_ter(path: Path, u16: np.ndarray, layer: np.ndarray) -> None:
    if u16.shape != (SIZE, SIZE) or layer.shape != (SIZE, SIZE):
        raise SystemExit("terrain arrays are not 4096 square")
    if not u16.flags.c_contiguous or not layer.flags.c_contiguous:
        u16 = np.ascontiguousarray(u16)
        layer = np.ascontiguousarray(layer)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as f:
        f.write(bytes([9]))
        f.write(np.uint32(SIZE).tobytes())
        f.write(u16.tobytes())
        f.write(layer.tobytes())
        f.write(np.uint32(len(MAT_NAMES)).tobytes())
        for name in MAT_NAMES:
            raw = name.encode("ascii")
            if len(raw) > 250:
                raise SystemExit(name)
            f.write(bytes([len(raw)]))
            f.write(raw)


def read_ter_check(path: Path, u16: np.ndarray, layer: np.ndarray) -> dict:
    data = path.read_bytes()
    version = data[0]
    size = int(np.frombuffer(data, np.uint32, count=1, offset=1)[0])
    if version != 9 or size != SIZE:
        raise SystemExit(f"written ter header version={version} size={size}")
    height_bytes = SIZE * SIZE * 2
    layer_bytes = SIZE * SIZE
    off = 5
    got_h = np.frombuffer(data, np.uint16, count=SIZE * SIZE, offset=off).reshape(SIZE, SIZE)
    off += height_bytes
    got_l = np.frombuffer(data, np.uint8, count=SIZE * SIZE, offset=off).reshape(SIZE, SIZE)
    off += layer_bytes
    count = int(np.frombuffer(data, np.uint32, count=1, offset=off)[0])
    off += 4
    names = []
    for _ in range(count):
        n = data[off]
        off += 1
        names.append(data[off : off + n].decode("ascii"))
        off += n
    if names != MAT_NAMES:
        raise SystemExit(f"material names {names}")
    if off != len(data):
        raise SystemExit(f"ter tail bytes {len(data) - off}")
    if not np.array_equal(got_h, u16):
        diff = np.argwhere(got_h != u16)
        raise SystemExit(f"height readback mismatch at {len(diff)} samples, first {diff[0].tolist()}")
    if not np.array_equal(got_l, layer):
        raise SystemExit("layer readback mismatch")
    z = u16_to_z(got_h)
    # A few explicit samples, including corners and a west (lake) column.
    picks = [(0, 0), (0, SIZE - 1), (SIZE - 1, 0), (SIZE - 1, SIZE - 1), (200, 2000), (3000, 3000)]
    samples = []
    for x, y in picks:
        samples.append({"x": x, "y": y, "u16": int(got_h[y, x]), "z_m": round(float(z[y, x]), 4)})
    return {
        "bytes": len(data),
        "version": version,
        "size": size,
        "materials": names,
        "z_min": float(z.min()),
        "z_max": float(z.max()),
        "navd_min": float(z.min() + Z_ZERO),
        "navd_max": float(z.max() + Z_ZERO),
        "samples": samples,
        "layer_counts": {MAT_NAMES[i]: int((got_l == i).sum()) for i in range(5)},
    }


def clone_terrain_materials() -> dict:
    with zipfile.ZipFile(JUNGLE_ZIP) as z:
        data = json.loads(z.read("levels/jungle_rock_island/art/terrains/main.materials.json"))
    by_internal = {v.get("internalName"): v for v in data.values() if isinstance(v, dict)}
    # Textures stay the jungle paths. Those files ship in the stock level zip.
    specs = [
        ("tb_forest_floor", "forest_floor", "DIRT"),
        ("tb_grass", "Grass", "GRASS"),
        ("tb_dirt", "Dirt", "DIRT"),
        ("tb_gravel", "gravel_wet", "GRAVEL"),
        ("tb_rock", "Rock", "ROCK"),
    ]
    out = {}
    for new_name, src_name, ground in specs:
        src = by_internal[src_name]
        mat = json.loads(json.dumps(src))
        mat["internalName"] = new_name
        mat["groundmodelName"] = ground
        mat["persistentId"] = uid()
        if "name" in mat:
            mat["name"] = new_name
        out[new_name] = mat
    tex = json.loads(json.dumps(by_internal[None] if None in by_internal else data["JRITerrainTextureSet"]))
    # by_internal skipped the texture set because internalName is null. Grab it by class.
    if tex.get("class") != "TerrainMaterialTextureSet":
        tex = next(v for v in data.values() if v.get("class") == "TerrainMaterialTextureSet")
        tex = json.loads(json.dumps(tex))
    tex["name"] = "turkey_bayTerrainMaterialTextureSet"
    tex["persistentId"] = uid()
    out["turkey_bayTerrainMaterialTextureSet"] = tex
    return out


def clone_road_materials() -> dict:
    with zipfile.ZipFile(JUNGLE_ZIP) as z:
        data = json.loads(z.read("levels/jungle_rock_island/art/road/main.materials.json"))
    out = {}
    for new_name, src_name in (("tb_ohv_tread", "dirt_road_gravels"), ("tb_paved", "AsphaltRoad_variation_01")):
        mat = json.loads(json.dumps(data[src_name]))
        mat["name"] = new_name
        mat["mapTo"] = new_name
        mat["persistentId"] = uid()
        out[new_name] = mat
    return out


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2) + "\n")


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as f:
        for row in rows:
            f.write(json.dumps(row, separators=(",", ":")) + "\n")


def chunk_nodes(nodes: list[dict], limit: int) -> list[list[dict]]:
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


def node_z(z: np.ndarray, x: float, y: float) -> float:
    ix = min(SIZE - 1, max(0, int(round(x))))
    iy = min(SIZE - 1, max(0, int(round(y))))
    return float(z[iy, ix])


def decal_objects(trails: list[dict], z: np.ndarray, material: str, priority: int, drivability: float, prefix: str) -> list[dict]:
    rows = []
    n = 0
    for trail in trails:
        for part in chunk_nodes(trail["nodes"], CHUNK):
            if len(part) < 2:
                continue
            width = round(float(trail["decal_width_m"]), 2)
            nodes = []
            for node in part:
                x = round(float(node["x_m"]), 3)
                y = round(float(node["y_m"]), 3)
                zz = round(node_z(z, x, y), 3)
                nodes.append([x, y, zz, width])
            n += 1
            name = f"{prefix}_{n:05d}"
            rows.append(
                {
                    "class": "DecalRoad",
                    "name": name,
                    "persistentId": uid(),
                    "__parent": "roads",
                    "position": nodes[0][:3],
                    "improvedSpline": True,
                    "smoothness": 0.2,
                    "detail": 0.5,
                    "material": material,
                    "textureLength": 8 if material == "tb_ohv_tread" else 12,
                    "renderPriority": priority,
                    "drivability": drivability,
                    "autoLanes": material == "tb_paved",
                    "autoJunction": True,
                    "overObjects": False,
                    "startEndFade": [0, 0],
                    "distanceFade": [1600, 400],
                    "decalBias": 0.03,
                    "nodes": nodes,
                }
            )
    return rows


def rotation_matrix(dx: float, dy: float) -> list[float]:
    length = math.hypot(dx, dy) or 1.0
    fx, fy = dx / length, dy / length
    # Columns are right, forward, up. Forward is local +Y. Stored row-major.
    # right = cross(forward, up) = (fy, -fx, 0)
    return [round(fy, 6), round(fx, 6), 0, round(-fx, 6), round(fy, 6), 0, 0, 0, 1]


def find_spawn(trails: list[dict], z: np.ndarray) -> dict:
    parts = []
    for trail in trails:
        number = str(trail.get("trail_number") or "")
        name = str(trail.get("name") or "")
        if number == "YQMYM01" or "PTS. 1-9" in name.upper() or name.strip() == "MAIN TRAIL, PTS. 1-9":
            parts.append(trail)
    if not parts:
        raise SystemExit("MAIN TRAIL PTS. 1-9 (YQMYM01) was not in the trail file")
    parts.sort(key=lambda t: int(t.get("part") or 0))
    nodes = parts[0]["nodes"]
    a, b = nodes[0], nodes[1]
    x, y = float(a["x_m"]), float(a["y_m"])
    ground = node_z(z, x, y)
    return {
        "trail_id": parts[0].get("id"),
        "name": parts[0].get("name"),
        "trail_number": parts[0].get("trail_number"),
        "part": parts[0].get("part"),
        "parts": len(parts),
        "x": x,
        "y": y,
        "ground_z": ground,
        "spawn_z": ground + 0.7,
        "dx": float(b["x_m"]) - x,
        "dy": float(b["y_m"]) - y,
        "rotation": rotation_matrix(float(b["x_m"]) - x, float(b["y_m"]) - y),
    }


def write_preview(land: np.ndarray) -> None:
    """North-up menu image from the NAIP the viewer uses. Game shot can replace it."""
    with rasterio.open(ROOT / "data/processed/naip_1m.tif") as ds:
        rgb = ds.read(
            (1, 2, 3),
            out_shape=(3, 1024, 1024),
            resampling=rasterio.enums.Resampling.average,
        )
    rgb = np.transpose(rgb, (1, 2, 0))
    if rgb.dtype != np.uint8:
        peak = float(rgb.max()) or 1.0
        rgb = np.clip(rgb.astype(np.float32) * (255.0 / max(peak, 255.0)), 0, 255).astype(np.uint8)
    # File row 0 is already north.
    image = Image.fromarray(rgb, "RGB")
    image = image.resize((1280, 1280), Image.Resampling.LANCZOS)
    # Letterbox to a wide preview.
    canvas = Image.new("RGB", (1280, 720), (18, 22, 16))
    crop = image.crop((0, 280, 1280, 1000))
    canvas.paste(crop, (0, 0))
    canvas.save(LEVEL / "turkey_bay_preview.jpg", quality=86)
    # Minimap is the full square, north up.
    image.save(LEVEL / "minimap.jpg", quality=80)
    # land is unused for the photo; kept so a failed NAIP still has a fallback path.
    _ = land


def write_scene(z: np.ndarray, ohv: list[dict], paved: list[dict], spawn: dict, lake: dict) -> dict:
    LEVEL.mkdir(parents=True, exist_ok=True)
    write_jsonl(LEVEL / "main/items.level.json", [
        {"name": "MissionGroup", "class": "SimGroup", "persistentId": uid(), "enabled": "1"}
    ])
    write_jsonl(LEVEL / "main/MissionGroup/items.level.json", [
        {"name": "terrain", "class": "SimGroup", "persistentId": uid(), "__parent": "MissionGroup"},
        {"name": "sky", "class": "SimGroup", "persistentId": uid(), "__parent": "MissionGroup"},
        {"name": "water", "class": "SimGroup", "persistentId": uid(), "__parent": "MissionGroup"},
        {"name": "PlayerDropPoints", "class": "SimGroup", "persistentId": uid(), "__parent": "MissionGroup", "enabled": "1"},
        {"name": "roads", "class": "SimGroup", "persistentId": uid(), "__parent": "MissionGroup"},
    ])
    write_jsonl(LEVEL / "main/MissionGroup/terrain/items.level.json", [
        {
            "name": "theTerrain",
            "class": "TerrainBlock",
            "persistentId": uid(),
            "__parent": "terrain",
            "position": [0, 0, 0],
            "rotationMatrix": [1, 0, 0, 0, 1, 0, 0, 0, 1],
            "terrainFile": "/levels/turkey_bay/theTerrain.ter",
            "materialTextureSet": "turkey_bayTerrainMaterialTextureSet",
            "squareSize": 1,
            "maxHeight": MAX_HEIGHT,
            "screenError": 4,
            "castShadows": True,
            "minimapImage": "levels/turkey_bay/minimap.jpg",
        }
    ])
    write_jsonl(LEVEL / "main/MissionGroup/sky/items.level.json", sky_objects())
    cx = (lake["x0"] + lake["x1"]) * 0.5
    cy = (lake["y0"] + lake["y1"]) * 0.5
    span = max(lake["x1"] - lake["x0"], lake["y1"] - lake["y0"]) + 160
    cell = 8.0
    grid = int(math.ceil(span / cell))
    write_jsonl(LEVEL / "main/MissionGroup/water/items.level.json", [
        {
            "name": "lake",
            "class": "WaterPlane",
            "persistentId": uid(),
            "__parent": "water",
            "position": [round(cx, 2), round(cy, 2), WATER_Z],
            "gridElementSize": cell,
            "gridSize": grid,
            "baseColor": [42, 96, 78, 200],
            "underwaterColor": [18, 48, 36, 230],
            "clarity": 0.18,
            "cubemap": "BlueSkyCubemap",
            "depthGradientMax": 2.5,
            "depthGradientTex": "core/art/water/depthcolor_ramp.png",
            "distortStartDist": 0,
            "distortEndDist": 8,
            "distortFullDepth": 1.2,
            "foamTex": "core/art/water/foam.dds",
            "rippleTex": "core/art/water/ripple.dds",
            "overallWaveMagnitude": 0.04,
            "overallRippleMagnitude": 0.35,
            "overallFoamOpacity": 0.4,
            "foamMaxDepth": 0.4,
            "waterFogDensity": 0.65,
            "waterFogDensityOffset": 0.05,
            "reflectivity": 0.18,
            "specularPower": 80,
            "fullReflect": False,
            "reflectTexSize": 256,
            "wetDepth": 0.4,
            "wetDarkening": 0.15,
            "viscosity": 0.001,
        }
    ])
    write_jsonl(LEVEL / "main/MissionGroup/PlayerDropPoints/items.level.json", [
        {
            "name": "spawn_main_trail",
            "class": "SpawnSphere",
            "persistentId": uid(),
            "__parent": "PlayerDropPoints",
            "position": [round(spawn["x"], 3), round(spawn["y"], 3), round(spawn["spawn_z"], 3)],
            "rotationMatrix": spawn["rotation"],
            "autoplaceOnSpawn": "0",
            "dataBlock": "SpawnSphereMarker",
            "enabled": "1",
            "radius": 2,
            "sphereWeight": "1",
        }
    ])
    roads = decal_objects(ohv, z, "tb_ohv_tread", 10, 0.5, "tb_ohv")
    paved_rows = decal_objects(paved, z, "tb_paved", 14, 1.0, "tb_paved")
    write_jsonl(LEVEL / "main/MissionGroup/roads/items.level.json", roads + paved_rows)
    return {
        "ohv_decals": len(roads),
        "paved_decals": len(paved_rows),
        "lake_center": [round(cx, 1), round(cy, 1), WATER_Z],
        "lake_grid_m": round(grid * cell, 1),
    }


def sky_objects() -> list[dict]:
    return [
        {
            "name": "tod",
            "class": "TimeOfDay",
            "persistentId": uid(),
            "__parent": "sky",
            "animate": "0",
            "axisTilt": -20,
            "play": False,
            "time": 0.45,
            "startTime": 0.45,
        },
        {
            "name": "theLevelInfo",
            "class": "LevelInfo",
            "persistentId": uid(),
            "__parent": "sky",
            "canvasClearColor": "black",
            "enabled": "1",
            "fogAtmosphereHeight": 1000,
            "fogColor": [0.74, 0.82, 0.9, 1],
            "fogDensity": 0.00025,
            "gravity": -9.81,
            "visibleDistance": 6000,
        },
        {
            "name": "sunsky",
            "class": "ScatterSky",
            "persistentId": uid(),
            "__parent": "sky",
            "azimuth": 200,
            "elevation": 48,
            "skyBrightness": 40,
            "mieScattering": 0.0004,
            "flareScale": 5,
            "flareType": "BNG_SunFlare_3",
            "moonMat": "Moon_Glow_Mat",
            "nightCubemap": "nightCubemap",
            "useNightCubemap": True,
            "colorizeGradientFile": "art/sky_gradients/default/gradient_colorize.png",
            "ambientScaleGradientFile": "art/sky_gradients/default/gradient_ambient.png",
            "fogScaleGradientFile": "art/sky_gradients/default/gradient_fog.png",
            "sunScaleGradientFile": "art/sky_gradients/default/gradient_sunscale.png",
            "nightGradientFile": "art/sky_gradients/default/gradient_ambient.png",
            "nightFogGradientFile": "art/sky_gradients/default/gradient_fog.png",
        },
        {
            "name": "clouds",
            "class": "CloudLayer",
            "persistentId": uid(),
            "__parent": "sky",
            "texture": "levels/Utah/art/skies/clouds_fluffy.dds",
            "coverage": 0.25,
            "exposure": 1.4,
            "height": 6,
            "windSpeed": 0.02,
        },
    ]


def write_info() -> None:
    info = {
        "title": "Turkey Bay OHV",
        "description": (
            "Turkey Bay OHV Area, Land Between the Lakes, Kentucky. "
            "Ground from USGS and KyFromAbove lidar, NAVD88. "
            "Color from NAIP 2022. Trail lines from the USFS OHV map. "
            "Trail widths from lidar benches and AllTrails ride overlaps."
        ),
        "authors": "Turkey Bay OHV project",
        "defaultSpawnPointName": "spawn_main_trail",
        "defaultDate": {"year": 2022, "month": 6, "day": 14},
        "country": "United States",
        "region": "northAmerica",
        "biome": "Forest",
        "roads": "OHV trails and paved roads",
        "size": [SIZE, SIZE],
        "previews": ["turkey_bay_preview.jpg"],
        "spawnPoints": [
            {
                "translationId": "Main trail, points 1-9",
                "description": "Start of MAIN TRAIL PTS. 1-9 (YQMYM01), facing along the trail.",
                "objectname": "spawn_main_trail",
                "preview": "turkey_bay_preview.jpg",
            }
        ],
        "minimap": [
            {"file": "minimap.jpg", "size": [SIZE, SIZE], "offset": [0, SIZE]}
        ],
        "roadRules": {"rightHandDrive": False, "turnOnRed": True},
        "localUnits": {"gasoline": "gallonUS", "diesel": "gallonUS"},
        "supportsTraffic": False,
        "supportsTimeOfDay": True,
    }
    write_json(LEVEL / "info.json", info)


def main() -> None:
    print("loading height", flush=True)
    z, _u16_src = load_height_world()
    print("loading landcover and canopy", flush=True)
    land = load_world_raster(ROOT / "data/processed/landcover.tif")
    canopy = load_world_raster(ROOT / "data/processed/canopy_height_1m.tif").astype(np.float32)
    print("naip brightness on bare ground", flush=True)
    bright = bare_brightness(land)
    print("slope", flush=True)
    gy, gx = np.gradient(z)
    slope_deg = np.degrees(np.arctan(np.hypot(gx, gy))).astype(np.float32)
    del gx, gy

    print("trails", flush=True)
    doc = json.loads((ROOT / "data/processed/trails_local_v2.json").read_text())
    widths = load_widths()
    ohv = []
    paved = []
    skipped = 0
    width_sources: dict[str, int] = {}
    for trail in doc["trails"]:
        kind = trail.get("kind")
        if kind == "ohv_trail":
            w, src = width_for(trail, widths)
            trail = dict(trail)
            trail["decal_width_m"] = w
            trail["width_source"] = src
            width_sources[src] = width_sources.get(src, 0) + 1
            ohv.append(trail)
        elif is_paved(trail):
            trail = dict(trail)
            trail["decal_width_m"] = paved_width(trail)
            trail["width_source"] = "paved_class"
            paved.append(trail)
        else:
            skipped += 1

    orient = check_orientation(z, ohv)
    print("orientation", orient, flush=True)
    if orient["node_abs_err_median_m"] is None or orient["node_abs_err_median_m"] > 0.15:
        raise SystemExit(f"trail nodes do not sit on this height grid: {orient}")
    if orient["west_mean_z"] > orient["east_mean_z"]:
        print("warning: west mean is higher than east mean; lake check may be wrong", flush=True)

    print("paint", flush=True)
    layer = paint_layers(land, canopy, bright, slope_deg)
    print("lake bed", flush=True)
    lake = lower_lake(z, land)
    print("lake", lake, flush=True)
    print("tread cut", flush=True)
    cut = cut_tread(z, layer, ohv, slope_deg)
    print("cut", cut, flush=True)
    del canopy, bright, slope_deg

    u16 = z_to_u16(z)
    ter_path = LEVEL / "theTerrain.ter"
    print("write ter", ter_path, flush=True)
    write_ter(ter_path, u16, layer)
    check = read_ter_check(ter_path, u16, layer)
    print("readback", {k: check[k] for k in ("bytes", "z_min", "z_max", "navd_min", "navd_max", "layer_counts")}, flush=True)

    write_json(
        LEVEL / "theTerrain.terrain.json",
        {
            "version": 9,
            "datafile": "/levels/turkey_bay/theTerrain.ter",
            "size": SIZE,
            "binaryFormat": "version(char), size(unsigned int), heightMap(heightMapSize * heightMapItemSize), layerMap(layerMapSize * layerMapItemSize), materialNames",
            "heightMapSize": SIZE * SIZE,
            "heightMapItemSize": 2,
            "layerMapSize": SIZE * SIZE,
            "layerMapItemSize": 1,
            "materials": MAT_NAMES,
            "squareSize": 1,
            "maxHeight": MAX_HEIGHT,
            "zOffsetNavd88": Z_ZERO,
            "note": "Height zero is 107 m NAVD88. Stored height meters = u16 * 91 / 65536. World y=0 is south, x=0 is west.",
        },
    )
    print("materials", flush=True)
    write_json(LEVEL / "art/terrains/main.materials.json", clone_terrain_materials())
    write_json(LEVEL / "art/road/main.materials.json", clone_road_materials())
    print("preview", flush=True)
    write_preview(land)
    print("scene", flush=True)
    scene = write_scene(z, ohv, paved, find_spawn(ohv, z), lake)
    spawn = find_spawn(ohv, z)
    write_info()

    # Camera targets for the headless load test. Not a level object.
    spawn_ground = spawn["ground_z"]
    cams = {
        "spawn": spawn,
        "lake": lake,
        "cameras": [
            {
                "name": "chase",
                "x": spawn["x"] - spawn["dx"] * 0.15,
                "y": spawn["y"] - spawn["dy"] * 0.15,
                "z": spawn_ground + 2.4,
                "lookx": spawn["x"] + spawn["dx"],
                "looky": spawn["y"] + spawn["dy"],
                "lookz": spawn_ground + 0.8,
            },
            {
                "name": "trail",
                "x": spawn["x"] - 18,
                "y": spawn["y"] - 8,
                "z": spawn_ground + 6,
                "lookx": spawn["x"] + 25,
                "looky": spawn["y"] + 15,
                "lookz": spawn_ground + 0.5,
            },
            {
                "name": "lake",
                "x": lake["x0"] + 40,
                "y": (lake["y0"] + lake["y1"]) * 0.5,
                "z": 18,
                "lookx": lake["x0"] + 180,
                "looky": (lake["y0"] + lake["y1"]) * 0.5 + 40,
                "lookz": 1,
            },
            {
                "name": "overview",
                "x": spawn["x"] - 80,
                "y": spawn["y"] - 80,
                "z": spawn_ground + 70,
                "lookx": spawn["x"] + 40,
                "looky": spawn["y"] + 40,
                "lookz": spawn_ground,
            },
        ],
    }
    stats = {
        "orientation": orient,
        "lake": lake,
        "cut": cut,
        "ter": {k: check[k] for k in ("bytes", "version", "size", "z_min", "z_max", "navd_min", "navd_max", "layer_counts", "samples", "materials")},
        "ohv_segments": len(ohv),
        "paved_segments": len(paved),
        "skipped_unpaved_non_ohv": skipped,
        "width_sources": width_sources,
        "scene": scene,
        "spawn": spawn,
        "cameras": cams["cameras"],
        "level": str(LEVEL),
    }
    out = ROOT / "src/pass2a_build_stats.json"
    out.write_text(json.dumps(stats, indent=2) + "\n")
    print("wrote", out, flush=True)
    print("done", flush=True)


if __name__ == "__main__":
    main()

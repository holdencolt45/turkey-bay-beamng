#!/usr/bin/env python3
"""Build the web viewer's terrain, photos, and layer files.

Reads whatever is in terrain/ and data/processed/ right now.
Writes viewer/assets/ and viewer/layers.json. Does not change pass-1 outputs.

Height samples are a 1025 by 1025 grid (1024 cells, 4 m). That is the
low end of the 1024–2048 range, so a browser on this machine can hold the
mesh. Pass --samples 2049 for a 2 m grid.

The height bin is little-endian uint16, row-major, row 0 = south.
Images stay north-up, the same way the source rasters are stored.
"""

import csv
import json
import math
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image
from pyproj import Transformer
from rasterio.enums import Resampling
from scipy.ndimage import map_coordinates

ROOT = Path(__file__).resolve().parents[1]
PROCESSED = ROOT / "data" / "processed"
TERRAIN = ROOT / "terrain"
OUT = Path(__file__).resolve().parent
ASSETS = OUT / "assets"

ORIGIN_E = 400793.0
ORIGIN_N = 4066575.0
GRID = 4096
SPAN = 4095.0
MAX_HEIGHT = 91.0
Z_OFFSET = 107.0
LAKE_Z = 0.75

# One tallest crown per cell. 24 m keeps the web list near 20–30k.
TREE_CELL_M = 24.0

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

LAND_COLORS = {
    1: (30, 90, 46),
    2: (176, 190, 92),
    3: (186, 154, 104),
    4: (48, 110, 168),
}


def samples_from_argv():
    n = 1025
    if len(sys.argv) > 1:
        n = int(sys.argv[1])
    if n < 64 or n > 4096:
        raise SystemExit("samples must be between 64 and 4096")
    return n


def load_height():
    path = TERRAIN / "heightmap_u16.png"
    if not path.exists():
        raise SystemExit(f"missing {path}")
    with rasterio.open(path) as src:
        height = src.read(1)
    if height.shape != (GRID, GRID) or height.dtype != np.uint16:
        raise SystemExit(f"unexpected heightmap {height.shape} {height.dtype}")
    return height


def write_height_bin(height, n):
    # Output row 0 is south, so the viewer can use the row as northing.
    src_rows = np.linspace(GRID - 1, 0, n)
    src_cols = np.linspace(0, GRID - 1, n)
    rr, cc = np.meshgrid(src_rows, src_cols, indexing="ij")
    sampled = map_coordinates(height.astype(np.float32), [rr, cc], order=1, mode="nearest")
    out = np.clip(np.rint(sampled), 0, 65535).astype("<u2")
    path = ASSETS / "height_u16.bin"
    out.tofile(path)
    # Corners land on source pixels, so bilinear is an exact copy there.
    checks = [
        ("SW", out[0, 0], height[GRID - 1, 0]),
        ("SE", out[0, -1], height[GRID - 1, -1]),
        ("NW", out[-1, 0], height[0, 0]),
        ("NE", out[-1, -1], height[0, -1]),
    ]
    for name, got, expect in checks:
        if int(got) != int(expect):
            raise SystemExit(f"height corner {name} {got} != {expect}")
    z = out.astype(np.float32) * MAX_HEIGHT / 65536.0
    west = float(z[:, : n // 10].mean())
    east = float(z[:, -n // 10 :].mean())
    print(f"height {n}x{n}  z west {west:.1f} m  east {east:.1f} m  file {path.name}")
    if west >= east:
        raise SystemExit("west side should be the lake and sit lower than the east")
    return path


def write_naip():
    src_path = PROCESSED / "naip_1m.tif"
    preview = TERRAIN / "naip_preview.jpg"
    dest = ASSETS / "naip.jpg"
    if src_path.exists():
        with rasterio.open(src_path) as src:
            rgb = src.read([1, 2, 3], out_shape=(3, 2048, 2048), resampling=Resampling.bilinear)
        image = Image.fromarray(np.transpose(rgb, (1, 2, 0)), "RGB")
        image.save(dest, quality=82, optimize=True)
        print(f"naip 2048 from {src_path.name}  {dest.stat().st_size / 1e6:.1f} MB")
        return "assets/naip.jpg", 2048
    if preview.exists():
        image = Image.open(preview).convert("RGB")
        image.save(dest, quality=82, optimize=True)
        print(f"naip fallback {preview.name} {image.size}")
        return "assets/naip.jpg", image.size[0]
    print("naip missing")
    return None, 0


def write_landcover():
    path = PROCESSED / "landcover.tif"
    dest = ASSETS / "landcover.png"
    if not path.exists():
        print("landcover missing")
        return None
    with rasterio.open(path) as src:
        lc = src.read(1)
    if lc.shape != (GRID, GRID):
        raise SystemExit(f"unexpected landcover {lc.shape}")
    rows = np.linspace(0, GRID - 1, 2048).astype(np.int32)
    cols = np.linspace(0, GRID - 1, 2048).astype(np.int32)
    classes = lc[rows][:, cols]
    rgb = np.full((2048, 2048, 3), 90, np.uint8)
    for value, color in LAND_COLORS.items():
        rgb[classes == value] = color
    Image.fromarray(rgb, "RGB").save(dest, optimize=True)
    west = float((classes[:, :80] == 4).mean())
    east = float((classes[:, -80:] == 4).mean())
    print(f"landcover water frac west {west:.2f} east {east:.2f}")
    if west <= east:
        raise SystemExit("landcover west edge should be water")
    return "assets/landcover.png"


def sample_z(height, east, north):
    col = min(max(east, 0.0), GRID - 1)
    row = min(max((GRID - 1) - north, 0.0), GRID - 1)
    c0 = int(math.floor(col))
    r0 = int(math.floor(row))
    c1 = min(c0 + 1, GRID - 1)
    r1 = min(r0 + 1, GRID - 1)
    wc = col - c0
    wr = row - r0
    value = (
        height[r0, c0] * (1 - wc) * (1 - wr)
        + height[r0, c1] * wc * (1 - wr)
        + height[r1, c0] * (1 - wc) * wr
        + height[r1, c1] * wc * wr
    )
    return float(value) * MAX_HEIGHT / 65536.0


def load_trails():
    v2 = PROCESSED / "trails_local_v2.json"
    v1 = PROCESSED / "trails_local.json"
    path = v2 if v2.exists() else v1 if v1.exists() else None
    if path is None:
        print("no trails_local json")
        return []
    data = json.loads(path.read_text())
    print(f"trails source {path.name}  {len(data.get('trails') or [])}")
    return data.get("trails") or []


def pack_line(trail):
    nodes = trail.get("nodes") or []
    if len(nodes) < 2:
        return None
    xyz = []
    for node in nodes:
        xyz.append(round(float(node["x_m"]), 2))
        xyz.append(round(float(node["y_m"]), 2))
        xyz.append(round(float(node["z_m"]), 2))
    feature = {
        "id": trail.get("id") or "",
        "trail_number": trail.get("trail_number") or "",
        "name": trail.get("name") or "",
        "kind": trail.get("kind") or "",
        "source": trail.get("source") or "",
        "surface": trail.get("surface") or "",
        "highway": trail.get("highway") or "",
        "trail_class": trail.get("trail_class") or "",
        "length_m": round(float(nodes[-1].get("distance_m") or 0), 1),
        "xyz": xyz,
    }
    if "width_est_m" in trail and trail["width_est_m"] is not None:
        feature["width_est_m"] = round(float(trail["width_est_m"]), 2)
        feature["width_method"] = trail.get("width_method") or ""
    if trail.get("max_grade_pct") is not None:
        feature["max_grade_pct"] = round(float(trail["max_grade_pct"]), 1)
    return feature


def is_paved(trail):
    if trail.get("kind") == "ohv_trail":
        return False
    surface = (trail.get("surface") or "").strip().lower()
    highway = (trail.get("highway") or "").strip().lower()
    if surface in PAVED_SURFACE:
        return True
    if highway in PAVED_HIGHWAY:
        return True
    return False


def write_lines(name, features):
    path = ASSETS / name
    path.write_text(json.dumps({"frame": "east, north, up", "features": features}, separators=(",", ":")))
    print(f"{name}  {len(features)} features  {path.stat().st_size / 1e6:.2f} MB")
    return f"assets/{name}"


def write_trees():
    path = PROCESSED / "trees_local.csv"
    if not path.exists():
        print("trees csv missing")
        return None, 0
    best = {}
    total = 0
    with path.open(newline="") as handle:
        for row in csv.DictReader(handle):
            total += 1
            east = float(row["x_m"])
            north = float(row["y_m"])
            ground = float(row["z_m"])
            height = float(row["height_m"])
            if height < 3 or not (0 <= east <= SPAN and 0 <= north <= SPAN):
                continue
            key = (int(east // TREE_CELL_M), int(north // TREE_CELL_M))
            prev = best.get(key)
            if prev is None or height > prev[3]:
                best[key] = (east, north, ground, height)
    trees = list(best.values())
    arr = np.asarray(trees, dtype="<f4")
    dest = ASSETS / "trees.bin"
    dest.write_bytes(arr.tobytes())
    print(f"trees kept {len(trees)} of {total}  cell {TREE_CELL_M:.0f} m  {dest.stat().st_size / 1e6:.2f} MB")
    return "assets/trees.bin", len(trees)


def to_local(transformer, coord):
    x = float(coord[0])
    y = float(coord[1])
    if -180 <= x <= 180 and -90 <= y <= 90:
        easting, northing = transformer.transform(x, y)
        return easting - ORIGIN_E, northing - ORIGIN_N
    if abs(x) > 100000 or abs(y) > 100000:
        return x - ORIGIN_E, y - ORIGIN_N
    return x, y


def thin_xy(points, step):
    if not points:
        return []
    kept = [points[0]]
    for point in points[1:]:
        if math.hypot(point[0] - kept[-1][0], point[1] - kept[-1][1]) >= step:
            kept.append(point)
    if points[-1] != kept[-1]:
        kept.append(points[-1])
    return kept


def exterior_rings(geom):
    kind = geom.get("type")
    coords = geom.get("coordinates") or []
    if kind == "Polygon" and coords:
        return [coords[0]]
    if kind == "MultiPolygon":
        return [poly[0] for poly in coords if poly]
    if kind == "LineString":
        return [coords]
    if kind == "MultiLineString":
        return list(coords)
    return []


def write_boundary(height):
    path = PROCESSED / "turkey_bay_ohv_boundary.geojson"
    if not path.exists():
        print("boundary missing")
        return None, 0
    data = json.loads(path.read_text())
    transformer = Transformer.from_crs(4326, 26916, always_xy=True)
    features = []
    for feature in data.get("features") or []:
        props = feature.get("properties") or {}
        label = str(props.get("LABEL") or props.get("site") or "OHV boundary")
        role = "campground" if "camp" in label.lower() else "ohv"
        for ring in exterior_rings(feature.get("geometry") or {}):
            local = []
            for coord in ring:
                east, north = to_local(transformer, coord)
                local.append((east, north))
            local = thin_xy(local, 6.0)
            if len(local) >= 2 and local[0] == local[-1]:
                local = local[:-1]
            if len(local) < 3:
                continue
            xyz = []
            for east, north in local:
                xyz.extend((round(east, 2), round(north, 2), round(sample_z(height, east, north), 2)))
            features.append(
                {
                    "id": f"boundary-{role}-{len(features)}",
                    "name": label,
                    "role": role,
                    "acres": props.get("ACRES"),
                    "xyz": xyz,
                }
            )
    rel = write_lines("boundary.json", features)
    return rel, len(features)


def find_offtrail():
    names = [
        "offtrail_reference.geojson",
        "rides_offtrail.geojson",
        "rides_off_trail.geojson",
        "off_trail.geojson",
        "offtrail.geojson",
    ]
    for name in names:
        path = PROCESSED / name
        if path.exists():
            return path
    hits = []
    for path in sorted(PROCESSED.glob("*.geojson")):
        low = path.name.lower()
        if path.name == "rides_clipped.geojson":
            continue
        if "offtrail" in low or ("off" in low and "trail" in low):
            hits.append(path)
    if len(hits) == 1:
        return hits[0]
    return None


def write_geojson_lines(path, height, dest_name):
    data = json.loads(Path(path).read_text())
    transformer = Transformer.from_crs(4326, 26916, always_xy=True)
    features = []
    for index, feature in enumerate(data.get("features") or []):
        props = feature.get("properties") or {}
        for part, ring in enumerate(exterior_rings(feature.get("geometry") or {})):
            local = [to_local(transformer, coord) for coord in ring]
            local = [(x, y) for x, y in local if -100 <= x <= SPAN + 100 and -100 <= y <= SPAN + 100]
            local = thin_xy(local, 8.0)
            if len(local) < 2:
                continue
            xyz = []
            length = 0.0
            prev = None
            for east, north in local:
                if prev is not None:
                    length += math.hypot(east - prev[0], north - prev[1])
                prev = (east, north)
                xyz.extend((round(east, 2), round(north, 2), round(sample_z(height, east, north), 2)))
            item = {
                "id": f"{Path(path).stem}-{index}-{part}",
                "name": str(props.get("name") or props.get("Name") or ""),
                "trail_number": str(props.get("ref") or props.get("trail_number") or ""),
                "kind": str(props.get("kind") or Path(path).stem),
                "source": str(props.get("source") or ""),
                "length_m": round(length, 1),
                "xyz": xyz,
            }
            for key, value in props.items():
                if key in item or isinstance(value, (dict, list)):
                    continue
                if isinstance(value, (str, int, float)) and value != "":
                    item[str(key)] = value
            features.append(item)
    rel = write_lines(dest_name, features)
    return rel, len(features)


def layer(layer_id, label, available, kind, on, color, file=None, count=None, note="", extra=None):
    item = {
        "id": layer_id,
        "label": label if count is None or not available else f"{label} ({count})",
        "available": available,
        "kind": kind,
        "on": bool(on) if available else False,
        "color": color,
        "note": note,
    }
    if file:
        item["file"] = file
    if count is not None:
        item["count"] = count
    if extra:
        item.update(extra)
    return item


def main():
    ASSETS.mkdir(parents=True, exist_ok=True)
    n = samples_from_argv()
    height = load_height()
    write_height_bin(height, n)
    naip, naip_px = write_naip()
    landcover = write_landcover()

    trails = load_trails()
    ohv = []
    paved = []
    width_ok = False
    for trail in trails:
        feature = pack_line(trail)
        if feature is None:
            continue
        if trail.get("kind") == "ohv_trail":
            ohv.append(feature)
            if feature.get("width_est_m"):
                width_ok = True
        elif is_paved(trail):
            paved.append(feature)
    ohv_file = write_lines("ohv.json", ohv) if ohv else None
    paved_file = write_lines("paved.json", paved) if paved else None

    boundary_file, boundary_count = write_boundary(height)
    tree_file, tree_count = write_trees()

    rides_path = PROCESSED / "rides_clipped.geojson"
    if rides_path.exists():
        rides_file, rides_count = write_geojson_lines(rides_path, height, "rides.json")
        rides_note = ""
    else:
        rides_file, rides_count = None, 0
        rides_note = "data/processed/rides_clipped.geojson is not here yet"

    off_path = find_offtrail()
    if off_path is not None:
        off_file, off_count = write_geojson_lines(off_path, height, "offtrail.json")
        off_note = ""
    else:
        off_file, off_count = None, 0
        off_note = "no off-trail geojson in data/processed yet"

    measured = sum(1 for feature in ohv if feature.get("width_method") == "cross_section")
    manifest = {
        "name": "Turkey Bay OHV",
        "generated": datetime.now().isoformat(timespec="seconds"),
        "frame": {
            "crs": "EPSG:26916",
            "origin_sw_easting": ORIGIN_E,
            "origin_sw_northing": ORIGIN_N,
            "samples": n,
            "span_m": SPAN,
            "spacing_m": SPAN / (n - 1),
            "z_offset_navd88_m": Z_OFFSET,
            "max_height_m": MAX_HEIGHT,
            "lake_z_m": LAKE_Z,
            "row0_of_height_bin": "south",
            "image_row0": "north",
            "three": "x east, y up, z = -north",
        },
        "terrain": {
            "height": "assets/height_u16.bin",
            "height_encoding": "uint16 le, row-major, row 0 south, z_m = u16 * max_height_m / 65536",
            "naip": naip,
            "landcover": landcover,
            "naip_px": naip_px,
            "landcover_px": 2048 if landcover else 0,
        },
        "layers": [
            layer("ohv", "Official OHV trails", bool(ohv_file), "lines", True, "#e37b1a", ohv_file, len(ohv)),
            layer("paved", "Paved roads", bool(paved_file), "lines", True, "#d5d8de", paved_file, len(paved)),
            layer(
                "boundary",
                "OHV boundary",
                bool(boundary_file),
                "lines",
                True,
                "#ffffff",
                boundary_file,
                boundary_count,
            ),
            layer(
                "water",
                "Lake water",
                True,
                "water",
                True,
                "#2f6f9a",
                extra={"z_m": LAKE_Z},
            ),
            layer(
                "trees",
                "Trees",
                bool(tree_file),
                "trees",
                False,
                "#1f6b32",
                tree_file,
                tree_count,
                note="" if tree_file else "data/processed/trees_local.csv is not here yet",
                extra={"cell_m": TREE_CELL_M, "record": "float32 le x, north, ground_z, height"},
            ),
            layer(
                "widths",
                "Trail widths",
                bool(ohv_file) and width_ok,
                "widths",
                False,
                "#ffb000",
                ohv_file,
                measured,
                note="" if width_ok else "no width_est_m on the trail file yet",
            ),
            layer(
                "rides",
                "Holden's rides",
                bool(rides_file),
                "lines",
                True,
                "#3dff8a",
                rides_file,
                rides_count if rides_file else None,
                note=rides_note,
            ),
            layer(
                "offtrail",
                "Off-trail reference",
                bool(off_file),
                "lines",
                False,
                "#ff4ad8",
                off_file,
                off_count if off_file else None,
                note=off_note,
            ),
        ],
    }
    dest = OUT / "layers.json"
    dest.write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"wrote {dest}")
    print(f"ohv {len(ohv)}  paved {len(paved)}  widths measured {measured}  trees {tree_count}")


if __name__ == "__main__":
    main()

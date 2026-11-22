"""Sample trails onto local terrain coordinates with heightmap elevation."""

import csv
import json
import math
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import EPSG, ORIGIN_E, ORIGIN_N, PROCESSED, SIZE, SQUARE_SIZE_M, TERRAIN

STEP_M = 5.0


def densify(coords, step):
    points = [coords[0]]
    for (x0, y0), (x1, y1) in zip(coords, coords[1:]):
        dist = math.hypot(x1 - x0, y1 - y0)
        if dist == 0:
            continue
        n = int(dist // step)
        for i in range(1, n + 1):
            t = (i * step) / dist
            if t >= 1:
                break
            points.append((x0 + t * (x1 - x0), y0 + t * (y1 - y0)))
        points.append((x1, y1))
    return points


def sample(q, max_height, z_offset, x, y):
    col = min(max(x / SQUARE_SIZE_M, 0.0), SIZE - 1)
    row = min(max((SIZE - 1) - (y / SQUARE_SIZE_M), 0.0), SIZE - 1)
    c0 = int(math.floor(col))
    r0 = int(math.floor(row))
    c1 = min(c0 + 1, SIZE - 1)
    r1 = min(r0 + 1, SIZE - 1)
    wc = col - c0
    wr = row - r0
    value = (
        q[r0, c0] * (1 - wc) * (1 - wr)
        + q[r0, c1] * wc * (1 - wr)
        + q[r1, c0] * (1 - wc) * wr
        + q[r1, c1] * wc * wr
    )
    z_m = float(value) * max_height / 65536.0
    return z_m, z_m + z_offset


def parts(geom):
    if geom.geom_type == "LineString":
        return [geom]
    if geom.geom_type == "MultiLineString":
        return list(geom.geoms)
    if geom.geom_type == "GeometryCollection":
        lines = []
        for g in geom.geoms:
            lines.extend(parts(g))
        return lines
    return []


def main():
    grid = json.loads((TERRAIN / "grid.json").read_text())
    max_height = grid["max_height_m"]
    z_offset = grid["z_offset_navd88_m"]
    with rasterio.open(TERRAIN / "heightmap_u16.png") as src:
        q = src.read(1)
    if q.shape != (SIZE, SIZE) or q.dtype != np.uint16:
        raise SystemExit(f"unexpected heightmap {q.shape} {q.dtype}")

    gdf = gpd.read_file(PROCESSED / "trails_and_roads.geojson").to_crs(EPSG)
    trails = []
    csv_rows = []
    for feat_i, row in gdf.iterrows():
        for part_i, line in enumerate(parts(row.geometry)):
            coords = list(line.coords)
            if len(coords) < 2:
                continue
            local = [(x - ORIGIN_E, y - ORIGIN_N) for x, y, *rest in coords]
            samples = densify(local, STEP_M)
            nodes = []
            distance = 0.0
            prev = None
            for x, y in samples:
                if prev is not None:
                    distance += math.hypot(x - prev[0], y - prev[1])
                prev = (x, y)
                z_m, z_navd = sample(q, max_height, z_offset, x, y)
                nodes.append(
                    {
                        "x_m": round(x, 3),
                        "y_m": round(y, 3),
                        "z_m": round(z_m, 3),
                        "z_navd88_m": round(z_navd, 3),
                        "distance_m": round(distance, 3),
                    }
                )
            if len(nodes) < 2:
                continue
            trail_id = f"{row.get('source','')}-{row.get('kind','')}-{feat_i}-{part_i}"
            item = {
                "id": trail_id,
                "source": row.get("source", ""),
                "kind": row.get("kind", ""),
                "name": row.get("name", ""),
                "trail_number": row.get("trail_number", ""),
                "surface": row.get("surface", ""),
                "highway": row.get("highway", ""),
                "trail_class": row.get("trail_class", ""),
                "part": part_i,
                "nodes": nodes,
            }
            trails.append(item)
            for n_i, node in enumerate(nodes):
                csv_rows.append(
                    {
                        "trail_id": trail_id,
                        "source": item["source"],
                        "kind": item["kind"],
                        "name": item["name"],
                        "trail_number": item["trail_number"],
                        "surface": item["surface"],
                        "highway": item["highway"],
                        "node_index": n_i,
                        **node,
                    }
                )

    payload = {
        "description": "Trail and road nodes in local terrain meters, ready for BeamNG DecalRoad or MeshRoad. No level files are included.",
        "origin": "southwest heightmap sample",
        "terrain_position": "Set TerrainBlock position to (0, 0, 0) so these x,y match world x,y. x is east, y is north, z is up.",
        "crs_horizontal": "EPSG:26916 NAD83 / UTM zone 16N",
        "origin_sw_easting": ORIGIN_E,
        "origin_sw_northing": ORIGIN_N,
        "square_size_m": SQUARE_SIZE_M,
        "grid_size": SIZE,
        "z_offset_navd88_m": z_offset,
        "max_height_m": max_height,
        "z_formula": "z_m = bilinear(u16) * max_height_m / 65536; z_navd88_m = z_m + z_offset_navd88_m",
        "sample_spacing_m": STEP_M,
        "suggested_decal_width_m": 4.0,
        "suggested_width_note": "4 m is a starting DecalRoad width for an ATV trail, not a surveyed width.",
        "trail_count": len(trails),
        "node_count": len(csv_rows),
        "trails": trails,
    }
    json_path = PROCESSED / "trails_local.json"
    csv_path = PROCESSED / "trails_local.csv"
    json_path.write_text(json.dumps(payload, separators=(",", ":")))
    with csv_path.open("w", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "trail_id",
                "source",
                "kind",
                "name",
                "trail_number",
                "surface",
                "highway",
                "node_index",
                "x_m",
                "y_m",
                "z_m",
                "z_navd88_m",
                "distance_m",
            ],
        )
        writer.writeheader()
        writer.writerows(csv_rows)
    print(f"trails {len(trails)} nodes {len(csv_rows)}", flush=True)
    print(f"wrote {json_path} and {csv_path}", flush=True)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""One connected Turkey Bay showcase loop on the mapped trail network.

Writes the phone map, waypoint JSON, GE Lua ground-marker path, and the
one-page result note. Does not start or talk to BeamNG.

  nice -n 10 .venv/bin/python src/19_showcase_route.py
"""

from __future__ import annotations

import csv
import heapq
import json
import math
import struct
from collections import defaultdict
from pathlib import Path

from common import ROOT, beamng_level

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import rasterio
from matplotlib.path import Path as MplPath
from rasterio.enums import Resampling
from rasterio.windows import Window
from scipy.ndimage import distance_transform_edt

PROC = ROOT / "data/processed"
OUT = ROOT / "review" / "out"
TER = beamng_level() / "theTerrain.ter"

SIZE = 4096
TERRAIN_POS_Z = -20.0
MAX_HEIGHT_OUT = 112.0
STEP_M = MAX_HEIGHT_OUT / 65536.0
Z_OFFSET = 107.0  # world z = NAVD88 m - 107
LAKE_NAVD = 354.5 * 0.304800609601219  # 354.5 ft, Kentucky Lake pool
SNAP_M = 12.0
SPAWN = (2246.679, 573.240)

# Ordered targets. Return legs (after the ridge) pay extra to reuse the way up.
STOPS = [
    ("trailhead", "USFS-ohv_trail-158-0", 2246.679, 573.240),
    ("climb_8357", "USFS-ohv_trail-49-0", 2607.7, 2200.4),
    ("climb_6302", "USFS-ohv_trail-78-0", 2821.3, 2873.4),
    ("ponds", "USFS-ohv_trail-108-0", 2755.0, 3416.1),
    ("ridge", "USFS-ohv_trail-158-0", 2627.6, 3296.3),
    ("climb_3301", "USFS-ohv_trail-133-1", 648.6, 2709.9),
    ("trailhead", "USFS-ohv_trail-158-0", 2246.679, 573.240),
]
CLIMB_META = {
    "climb_8357": (47.0, "8357", "USFS-ohv_trail-49-0"),
    "climb_6302": (42.1, "6302", "USFS-ohv_trail-78-0"),
    "climb_3301": (40.8, "3301", "USFS-ohv_trail-133-1"),
}


def load_trails():
    doc = json.loads((PROC / "trails_local_v2.json").read_text())
    trails = doc["trails"]
    width = {}
    with (PROC / "trail_width_final.csv").open(newline="") as handle:
        for row in csv.DictReader(handle):
            width[row["trail_id"]] = (float(row["width_m"]), row["source"])
    passes = {}
    with (PROC / "trail_usage.csv").open(newline="") as handle:
        for row in csv.DictReader(handle):
            passes[row["trail_id"]] = int(row["n_passes"] or 0)
    return trails, width, passes


def load_boundary():
    raw = json.loads((PROC / "turkey_bay_ohv_boundary.geojson").read_text())
    ring = raw["features"][0]["geometry"]["coordinates"][0]
    from pyproj import Transformer

    tf = Transformer.from_crs("EPSG:4326", "EPSG:26916", always_xy=True)
    xy = []
    for lon, lat in ring:
        east, north = tf.transform(lon, lat)
        xy.append((east - 400793.0, north - 4066575.0))
    return np.asarray(xy, dtype=np.float64)


def width_factor(trail, width) -> float:
    spec = width.get(trail["id"])
    if spec is None:
        factor = 1.05
    else:
        meters = spec[0]
        if meters < 2.8:
            factor = 1.45
        elif meters < 3.4:
            factor = 1.15
        elif meters >= 6.5:
            factor = 0.96
        else:
            factor = 1.0
    if trail.get("source") != "USFS":
        factor *= 1.04
    if trail.get("highway") in ("trunk", "secondary"):
        factor *= 4.0
    return factor


def build_graph(trails, width, boundary):
    xs, ys, zs, ti = [], [], [], []
    offsets = []
    for index, trail in enumerate(trails):
        offsets.append(len(xs))
        for node in trail["nodes"]:
            xs.append(node["x_m"])
            ys.append(node["y_m"])
            zs.append(node["z_navd88_m"])
            ti.append(index)
        trail.pop("nodes", None)
    offsets.append(len(xs))
    x = np.asarray(xs, dtype=np.float64)
    y = np.asarray(ys, dtype=np.float64)
    z = np.asarray(zs, dtype=np.float64)
    ti = np.asarray(ti, dtype=np.int32)
    inside = MplPath(boundary).contains_points(np.column_stack([x, y]))

    factors = np.array([width_factor(trail, width) for trail in trails], dtype=np.float64)
    adj = [[] for _ in range(len(x))]

    def add(a, b, dist, trail_index):
        grade = abs(z[a] - z[b]) / dist * 100.0 if dist > 0.4 else 0.0
        cost = dist * (factors[trail_index] if trail_index >= 0 else 1.0)
        if not (inside[a] and inside[b]):
            cost *= 6.0
        adj[a].append((b, dist, cost, trail_index))
        adj[b].append((a, dist, cost, trail_index))

    for index, _trail in enumerate(trails):
        base = offsets[index]
        count = offsets[index + 1] - base
        for step in range(count - 1):
            dist = math.hypot(x[base + step + 1] - x[base + step], y[base + step + 1] - y[base + step])
            # A repeated sample is a 0 m gap. Keep the trail connected.
            add(base + step, base + step + 1, max(dist, 0.01), index)

    cell = SNAP_M
    grid = defaultdict(list)
    for i in range(len(x)):
        grid[(int(x[i] // cell), int(y[i] // cell))].append(i)
    snaps = 0
    for index in range(len(trails)):
        base = offsets[index]
        count = offsets[index + 1] - base
        if count < 1:
            continue
        for end in (0, count - 1):
            i = base + end
            cx, cy = int(x[i] // cell), int(y[i] // cell)
            best = None
            for ox in (-1, 0, 1):
                for oy in (-1, 0, 1):
                    for j in grid.get((cx + ox, cy + oy), ()):
                        if ti[j] == index:
                            continue
                        dist = math.hypot(x[j] - x[i], y[j] - y[i])
                        # Distance 0 is a shared vertex, not a jump. Keep it.
                        if dist <= SNAP_M and (best is None or dist < best[0]):
                            best = (dist, j)
            if best:
                add(i, best[1], max(best[0], 0.01), -1)
                snaps += 1
    print(f"graph nodes {len(x)} endpoint snaps {snaps}")
    return x, y, z, ti, offsets, adj, inside


def nearest_on(x, y, ti, trails, trail_id, tx, ty):
    best = None
    for index, trail in enumerate(trails):
        if trail["id"] != trail_id:
            continue
        # offsets recovered from ti runs
    ids = np.where(np.array([t["id"] for t in trails]) == trail_id)[0]
    if len(ids) != 1:
        raise SystemExit(f"trail id {trail_id} count {len(ids)}")
    nodes = np.where(ti == ids[0])[0]
    dist2 = (x[nodes] - tx) ** 2 + (y[nodes] - ty) ** 2
    pick = nodes[int(np.argmin(dist2))]
    return int(pick), float(math.sqrt(dist2.min()))


def shortest(adj, src, goal, used, mult):
    count = len(adj)
    dist = [1e18] * count
    prev = [-1] * count
    dist[src] = 0.0
    heap = [(0.0, src)]
    while heap:
        cur, node = heapq.heappop(heap)
        if cur != dist[node]:
            continue
        if node == goal:
            break
        for nxt, _length, cost, _trail in adj[node]:
            penalty = mult if used and (node < nxt and (node, nxt) in used or node > nxt and (nxt, node) in used) else 1.0
            nd = cur + cost * penalty
            if nd < dist[nxt]:
                dist[nxt] = nd
                prev[nxt] = node
                heapq.heappush(heap, (nd, nxt))
    if dist[goal] >= 1e17:
        return None
    path = []
    node = goal
    while node != src:
        path.append(node)
        node = prev[node]
        if node < 0:
            return None
    path.append(src)
    path.reverse()
    return path


def geom_length(x, y, path):
    total = 0.0
    for a, b in zip(path, path[1:]):
        total += math.hypot(x[b] - x[a], y[b] - y[a])
    return total


def route_stops(x, y, adj, stop_nodes, return_at):
    """stop_nodes are graph indices. return_at is the first stop index of the way back."""
    full = []
    used = set()
    for leg_i, (src, goal) in enumerate(zip(stop_nodes, stop_nodes[1:])):
        if src == goal:
            continue
        penalize = leg_i >= return_at
        plain = shortest(adj, src, goal, None, 1.0)
        path = shortest(adj, src, goal, used if penalize else None, 3.0) if penalize else plain
        if path is None:
            path = plain
        if path is None:
            raise SystemExit(f"no path on leg {leg_i}")
        if plain is not None:
            stretched = geom_length(x, y, path)
            base = geom_length(x, y, plain)
            # Prefer the alternate return, but do not add kilometers for it.
            if stretched > base + 700:
                path = plain
            print(f"leg {leg_i} {base / 1000:.2f} km used {geom_length(x, y, path) / 1000:.2f} km")
        if full:
            path = path[1:]
        full.extend(path)
        # Only the outbound is protected, so the way back can still use a junction.
        if leg_i + 1 <= return_at:
            for a, b in zip(path, path[1:]):
                used.add((a, b) if a < b else (b, a))
    return full


def load_height():
    with TER.open("rb") as handle:
        version = handle.read(1)[0]
        size = struct.unpack("<I", handle.read(4))[0]
        if version != 9 or size != SIZE:
            raise SystemExit(f"unexpected ter version={version} size={size}")
        raw = handle.read(SIZE * SIZE * 2)
    grid = np.frombuffer(raw, dtype="<u2").reshape(SIZE, SIZE).copy()
    return grid


def world_z(height, px, py):
    ix = min(SIZE - 1, max(0, int(round(px))))
    iy = min(SIZE - 1, max(0, int(round(py))))
    return float(height[iy, ix]) * STEP_M + TERRAIN_POS_Z


def overview(path, bands, shape):
    with rasterio.open(path) as src:
        data = src.read(
            bands,
            out_shape=(len(bands), shape, shape) if bands != 1 else (shape, shape),
            resampling=Resampling.average,
            masked=True,
        )
        transform = src.transform
    if bands == 1:
        arr = np.ma.filled(data, np.nan).astype(np.float32)
    else:
        arr = np.ma.filled(data, np.nan).astype(np.float32)
    return arr, transform


def cell_of(px, py, n):
    col = min(n - 1, max(0, int(px / SIZE * n)))
    row = min(n - 1, max(0, int((SIZE - py) / SIZE * n)))
    return row, col


def decimate(x, y, path, keep, step):
    if not path:
        return []
    kept = [path[0]]
    acc = 0.0
    prev_heading = None
    for a, b in zip(path, path[1:]):
        dx, dy = x[b] - x[a], y[b] - y[a]
        dist = math.hypot(dx, dy)
        acc += dist
        heading = math.atan2(dx, dy) if dist > 0.2 else prev_heading
        turn = 0.0
        if prev_heading is not None and heading is not None:
            turn = abs((heading - prev_heading + math.pi) % (2 * math.pi) - math.pi)
        prev_heading = heading
        if b in keep or acc >= step or turn > math.radians(28):
            if kept[-1] != b:
                kept.append(b)
            acc = 0.0
    if kept[-1] != path[-1]:
        kept.append(path[-1])
    return kept


def window_stats(cum, values, i, span):
    target = cum[i] + span
    j = i
    while j + 1 < len(cum) and cum[j] < target:
        j += 1
    if cum[j] - cum[i] < span * 0.75:
        return None
    chunk = values[i : j + 1]
    return j, chunk


def choose_fast(cum, x, y, width_m, grade):
    best = None
    span = 650.0
    for i in range(len(cum) - 5):
        found = window_stats(cum, width_m, i, span)
        if not found:
            continue
        j, _w = found
        dist = cum[j] - cum[i]
        chord = math.hypot(x[j] - x[i], y[j] - y[i])
        straight = chord / dist if dist else 0.0
        mean_w = float(np.mean(width_m[i : j + 1]))
        mean_g = float(np.mean(np.abs(grade[i:j])))
        if mean_w < 4.3 or mean_g > 11.0 or straight < 0.62:
            continue
        score = straight * mean_w - 0.06 * mean_g
        if best is None or score > best[0]:
            best = (score, i, j, mean_w, mean_g, straight)
    if best:
        return best
    for i in range(len(cum) - 5):
        found = window_stats(cum, width_m, i, 500.0)
        if not found:
            continue
        j, _w = found
        dist = cum[j] - cum[i]
        chord = math.hypot(x[j] - x[i], y[j] - y[i])
        straight = chord / dist if dist else 0.0
        mean_w = float(np.mean(width_m[i : j + 1]))
        mean_g = float(np.mean(np.abs(grade[i:j])))
        if mean_w < 4.0 or mean_g > 14.0 or straight < 0.5:
            continue
        score = straight * mean_w - 0.06 * mean_g
        if best is None or score > best[0]:
            best = (score, i, j, mean_w, mean_g, straight)
    return best


def canopy_window(cum, canopy, span, want):
    best = None
    for i in range(len(cum) - 3):
        target = cum[i] + span
        j = i
        while j + 1 < len(cum) and cum[j] < target:
            j += 1
        if cum[j] - cum[i] < span * 0.7:
            continue
        chunk = canopy[i : j + 1]
        if np.all(np.isnan(chunk)):
            continue
        mean = float(np.nanmean(chunk))
        score = mean if want == "high" else -mean
        if best is None or score > best[0]:
            best = (score, i, j, mean)
    return best


def group_runs(cum, mask, reason_at):
    runs = []
    start = None
    for i, flag in enumerate(mask):
        if flag and start is None:
            start = i
        if start is not None and (not flag or i == len(mask) - 1):
            end = i if flag and i == len(mask) - 1 else i - 1
            if end > start and cum[end] - cum[start] >= 12:
                runs.append((cum[start], cum[end], reason_at(start, end)))
            start = None
    return runs


def draw_map(rgb, bounds, line, highlights, length_m, jpg_path):
    x0, x1, y0, y1 = bounds
    height_px = int(round(2000 * (y1 - y0) / (x1 - x0)))
    height_px = min(2800, max(1400, height_px))
    fig_w = 10.0
    fig_h = fig_w * height_px / 2000.0
    fig, ax = plt.subplots(figsize=(fig_w, fig_h), dpi=200)
    ax.imshow(rgb, extent=(x0, x1, y0, y1), origin="upper")
    lx = [p[0] for p in line]
    ly = [p[1] for p in line]
    ax.plot(lx, ly, color="black", lw=5.2, solid_capstyle="round", solid_joinstyle="round", zorder=3)
    ax.plot(lx, ly, color="#ffe14a", lw=2.8, solid_capstyle="round", solid_joinstyle="round", zorder=4)
    # Start arrow along the first ~80 m.
    acc = 0.0
    tip = line[min(8, len(line) - 1)]
    for a, b in zip(line, line[1:]):
        acc += math.hypot(b[0] - a[0], b[1] - a[1])
        tip = b
        if acc >= 90:
            break
    ax.annotate(
        "",
        xy=tip[:2],
        xytext=line[0][:2],
        arrowprops=dict(arrowstyle="-|>", color="white", lw=2.2, mutation_scale=18),
        zorder=6,
    )
    for stop in highlights:
        ax.scatter(
            [stop["local_x"]],
            [stop["local_y"]],
            s=220,
            c="white",
            edgecolors="black",
            linewidths=1.2,
            zorder=7,
        )
        ax.text(
            stop["local_x"],
            stop["local_y"],
            str(stop["n"]),
            ha="center",
            va="center",
            fontsize=8,
            fontweight="bold",
            color="black",
            zorder=8,
        )
    # North arrow and 500 m bar in the quieter corner.
    corners = {
        "upper left": (0.03, 0.97, x0 + 0.12 * (x1 - x0), y1 - 0.08 * (y1 - y0)),
        "upper right": (0.62, 0.97, x1 - 0.38 * (x1 - x0), y1 - 0.08 * (y1 - y0)),
        "lower left": (0.03, 0.03, x0 + 0.12 * (x1 - x0), y0 + 0.22 * (y1 - y0)),
        "lower right": (0.58, 0.03, x1 - 0.38 * (x1 - x0), y0 + 0.22 * (y1 - y0)),
    }
    best_name, best_score = None, 1e18
    pts = np.column_stack([lx, ly])
    for name, (_fx, _fy, cx, cy) in corners.items():
        d = np.hypot(pts[:, 0] - cx, pts[:, 1] - cy)
        score = float(np.mean(d < 0.22 * max(x1 - x0, y1 - y0)))
        if score < best_score:
            best_name, best_score = name, score
    fx, fy, cx, cy = corners[best_name]
    va = "top" if "upper" in best_name else "bottom"
    lines = [f"Turkey Bay showcase  {length_m / 1000:.1f} km"]
    lines.append("Yellow line. Arrow leaves the trailhead.")
    for stop in highlights:
        lines.append(f"{stop['n']}. {stop['legend']}")
    lines.append("Bar 500 m. Loop ends at 1.")
    ax.text(
        fx,
        fy,
        "\n".join(lines),
        transform=ax.transAxes,
        fontsize=7.5,
        va=va,
        ha="left",
        color="white",
        zorder=9,
        bbox=dict(boxstyle="round,pad=0.35", fc="black", ec="none", alpha=0.62),
    )
    # Scale bar and north arrow sit in the open part of the frame, off the route.
    route_xy = np.column_stack([lx, ly])
    # Keep the bar out of the legend box (lower-left or whichever corner won).
    span_x, span_y = x1 - x0, y1 - y0
    if "right" in best_name:
        avoid = (x1 - 0.46 * span_x, x1, y0, y0 + 0.42 * span_y)
    else:
        avoid = (x0, x0 + 0.46 * span_x, y0, y0 + 0.42 * span_y)
    if "upper" in best_name:
        avoid = (avoid[0], avoid[1], y1 - 0.42 * span_y, y1)
    best_clear = None
    for gx in np.linspace(x0 + 160, x1 - 700, 16):
        for gy in np.linspace(y0 + 200, y1 - 280, 18):
            if avoid[0] <= gx <= avoid[1] and avoid[2] <= gy <= avoid[3]:
                continue
            clear = float(np.min(np.hypot(route_xy[:, 0] - gx, route_xy[:, 1] - gy)))
            if best_clear is None or clear > best_clear[0]:
                best_clear = (clear, gx, gy)
    _clear, bar_x, bar_y = best_clear
    ax.plot([bar_x, bar_x + 500], [bar_y, bar_y], color="white", lw=3, zorder=9)
    ax.plot([bar_x, bar_x], [bar_y - 14, bar_y + 14], color="white", lw=2, zorder=9)
    ax.plot([bar_x + 500, bar_x + 500], [bar_y - 14, bar_y + 14], color="white", lw=2, zorder=9)
    ax.text(bar_x + 250, bar_y + 22, "500 m", color="white", ha="center", va="bottom", fontsize=8, zorder=9)
    north_x = bar_x + 250
    north_y = bar_y + 70
    ax.annotate(
        "",
        xy=(north_x, north_y + 90),
        xytext=(north_x, north_y),
        arrowprops=dict(arrowstyle="-|>", color="white", lw=1.6, mutation_scale=14),
        zorder=9,
    )
    ax.text(north_x, north_y + 96, "N", color="white", ha="center", va="bottom", fontsize=9, zorder=9)
    ax.set_xlim(x0, x1)
    ax.set_ylim(y0, y1)
    ax.set_axis_off()
    fig.subplots_adjust(0, 0, 1, 1)
    fig.savefig(jpg_path, dpi=200, format="jpg", pil_kwargs={"quality": 86})
    plt.close(fig)
    print("wrote", jpg_path)


def write_lua(points, path):
    lines = [
        "-- Clear the path: core_groundMarkers.setPath(nil)",
        "-- GE Lua console, with turkey_bay loaded. Do not run this from outside the game.",
        "-- core_groundMarkers.setPath takes world x,y,z and draws the nav path through them.",
        "-- Numbered stop signs are not placed: groundMarkers / groundMarkerArrows only draw the path.",
        "core_groundMarkers.setPath({",
    ]
    for px, py, pz in points:
        lines.append(f"  {{{px:.2f}, {py:.2f}, {pz:.2f}}},")
    lines.append("}, {step = 4, lockFixedNodes = true})")
    path.write_text("\n".join(lines) + "\n")
    clear = OUT / "showcase_route_clear.lua"
    clear.write_text(
        "-- Clear the showcase path.\ncore_groundMarkers.setPath(nil)\n"
    )


def main():
    trails, width, passes = load_trails()
    boundary = load_boundary()
    x, y, z, ti, _offsets, adj, inside = build_graph(trails, width, boundary)
    id_of = [trail["id"] for trail in trails]
    name_of = [str(trail.get("name") or "") for trail in trails]

    def snap(trail_id, tx, ty):
        node, err = nearest_on(x, y, ti, trails, trail_id, tx, ty)
        print(f"snap {trail_id} {name_of[ti[node]]} err {err:.1f} m at {x[node]:.0f},{y[node]:.0f}")
        # Pond targets are water centroids, so the bank trail can sit ~50 m away.
        if err > 90:
            raise SystemExit(f"snap {trail_id} is {err:.0f} m off the target")
        return node

    stop_nodes = [snap(tid, tx, ty) for _key, tid, tx, ty in STOPS]
    # Way back starts at the leg that leaves the ridge (stop index of ridge).
    ridge_at = next(i for i, stop in enumerate(STOPS) if stop[0] == "ridge")
    path = route_stops(x, y, adj, stop_nodes, return_at=ridge_at)
    raw_len = geom_length(x, y, path)
    print(f"core path {raw_len / 1000:.2f} km nodes {len(path)}")

    dem, _transform = overview(PROC / "dem_1m_utm16n.tif", 1, 512)
    dem = np.squeeze(dem)
    chm, _transform = overview(PROC / "canopy_height_1m.tif", 1, 512)
    chm = np.squeeze(chm)
    chm[chm < 0] = np.nan
    shore_m = distance_transform_edt(~(dem < (LAKE_NAVD + 0.8))) * (SIZE / 512.0)

    def shore_at(px, py):
        row, col = cell_of(px, py, 512)
        return float(shore_m[row, col])

    def canopy_at(px, py):
        row, col = cell_of(px, py, 512)
        value = float(chm[row, col])
        return value

    on_path_shore = min(shore_at(x[i], y[i]) for i in path[::3])
    print(f"closest shore on path {on_path_shore:.0f} m")
    if on_path_shore > 120:
        # Best camera shore on the named shore trail, then one west-side alternate.
        best = None
        for index in range(0, len(x), 2):
            if not inside[index]:
                continue
            if id_of[ti[index]] != "USFS-ohv_trail-242-0":
                continue
            if not (109.0 <= z[index] <= 124.0):
                continue
            dist_s = shore_at(x[index], y[index])
            if dist_s > 50:
                continue
            can = canopy_at(x[index], y[index])
            can = 0.0 if math.isnan(can) else can
            score = dist_s + max(0.0, can - 3.0) * 1.5
            if best is None or score < best[0]:
                best = (score, index, dist_s)
        if best:
            print(f"insert shore node {x[best[1]]:.0f},{y[best[1]]:.0f} shore {best[2]:.0f} m")
            alt_stops = stop_nodes[:-1] + [best[1], stop_nodes[-1]]
            alt = route_stops(x, y, adj, alt_stops, return_at=ridge_at)
            alt_len = geom_length(x, y, alt)
            print(f"with shore {alt_len / 1000:.2f} km")
            if alt_len <= 12000:
                path = alt
                stop_nodes = alt_stops
            else:
                # Drop the sharp 6302 pitch to keep the shore inside the length budget.
                reduced = [stop_nodes[0], stop_nodes[1], stop_nodes[3], stop_nodes[4], stop_nodes[5], best[1], stop_nodes[-1]]
                # ridge is now index 3 in this shorter list
                alt2 = route_stops(x, y, adj, reduced, return_at=3)
                alt2_len = geom_length(x, y, alt2)
                print(f"without 6302, with shore {alt2_len / 1000:.2f} km")
                if 6000 <= alt2_len <= 12500:
                    path = alt2
                    stop_nodes = reduced

    length = geom_length(x, y, path)
    max_step = max(math.hypot(x[b] - x[a], y[b] - y[a]) for a, b in zip(path, path[1:]))
    print(f"length {length / 1000:.2f} km max step {max_step:.1f} m")
    if max_step > SNAP_M + 0.5:
        raise SystemExit("path has a jump")
    if not (6000 <= length <= 12500):
        raise SystemExit(f"length {length:.0f} m is outside 6-12 km")

    reused = 0.0
    seen = set()
    for a, b in zip(path, path[1:]):
        key = (a, b) if a < b else (b, a)
        dist = math.hypot(x[b] - x[a], y[b] - y[a])
        if key in seen:
            reused += dist
        seen.add(key)
    print(f"reused {reused / 1000:.2f} km ({100 * reused / length:.0f}%)")

    height = load_height()
    keep = set(stop_nodes)
    dense = decimate(x, y, path, keep, 20.0)
    wz = [world_z(height, x[i], y[i]) for i in dense]
    del height

    cum = [0.0]
    grades = []
    for a, b, za, zb in zip(dense, dense[1:], wz, wz[1:]):
        dist = math.hypot(x[b] - x[a], y[b] - y[a])
        cum.append(cum[-1] + dist)
        grades.append((zb - za) / dist * 100.0 if dist > 0.4 else 0.0)
    grades.append(0.0)
    width_m = []
    canopy = []
    shore = []
    for index in dense:
        spec = width.get(id_of[ti[index]])
        width_m.append(spec[0] if spec else 4.0)
        canopy.append(canopy_at(x[index], y[index]))
        shore.append(shore_at(x[index], y[index]))
    width_m = np.asarray(width_m)
    canopy = np.asarray(canopy, dtype=np.float64)
    shore = np.asarray(shore)
    cum = np.asarray(cum)
    grades = np.asarray(grades)

    def chain_of(node):
        # First dense sample at this graph node.
        for i, index in enumerate(dense):
            if index == node:
                return i
        best = min(range(len(dense)), key=lambda i: (x[dense[i]] - x[node]) ** 2 + (y[dense[i]] - y[node]) ** 2)
        return best

    highlights = []

    def add_highlight(key, index_dense, legend, camera):
        highlights.append(
            {
                "key": key,
                "i": index_dense,
                "legend": legend,
                "camera": camera,
                "local_x": float(x[dense[index_dense]]),
                "local_y": float(y[dense[index_dense]]),
                "world_z": wz[index_dense],
                "cum_m": float(cum[index_dense]),
                "trail_id": id_of[ti[dense[index_dense]]],
                "trail_name": name_of[ti[dense[index_dense]]],
                "width_m": float(width_m[index_dense]),
                "canopy_m": None if math.isnan(canopy[index_dense]) else round(float(canopy[index_dense]), 1),
                "shore_m": round(float(shore[index_dense]), 0),
                "passes": passes.get(id_of[ti[dense[index_dense]]], 0),
            }
        )

    # Trailhead is the first sample.
    trail_passes = passes.get("USFS-ohv_trail-158-0", 0)
    add_highlight(
        "trailhead",
        0,
        "Trailhead",
        (
            f"Spawn on Main Trail pts 1-9 (spawn_main_trail), {width_m[0]:.1f} m wide, "
            f"the highest pass count in the usage table ({trail_passes}). "
            f"Ground is world z {wz[0]:.1f} m, a few meters above the lake plane "
            f"({LAKE_NAVD - Z_OFFSET:.1f} m). Aim along the white arrow as the loop leaves."
        ),
    )
    for key, grade, number, tid in (
        ("climb_8357", 47.0, "8357", "USFS-ohv_trail-49-0"),
        ("climb_6302", 42.1, "6302", "USFS-ohv_trail-78-0"),
        ("climb_3301", 40.8, "3301", "USFS-ohv_trail-133-1"),
    ):
        if tid not in [id_of[ti[n]] for n in stop_nodes]:
            continue
        node = next(n for n in stop_nodes if id_of[ti[n]] == tid and (key != "trailhead"))
        # climb_3301 and others are unique
        matches = [n for n in stop_nodes if id_of[ti[n]] == tid]
        if key == "climb_8357":
            node = matches[0]
        elif key == "climb_6302":
            node = matches[0]
        else:
            node = matches[0]
        i = chain_of(node)
        spec = width.get(tid, (4.0, "default"))
        measured = "measured" if spec[1] != "default" else "estimated"
        extra = ""
        if key == "climb_6302":
            extra = " The trail's own max grade is about 59%, so expect a sharp lip. Keep speed down."
        elif key == "climb_8357":
            extra = " Short crawl, wide enough to place the vehicle in frame."
        elif key == "climb_3301":
            extra = " The trail's max grade stays near 42%, the least abrupt of the three."
        add_highlight(
            key,
            i,
            f"Climb {number} ({grade:.0f}%)",
            (
                f"Trail {number}, {grade:.0f}% over the steepest 30 m, {spec[0]:.1f} m {measured} width, "
                f"world z {wz[i]:.0f} m.{extra}"
            ),
        )

    pond_nodes = [n for n in stop_nodes if id_of[ti[n]] == "USFS-ohv_trail-108-0"]
    if pond_nodes:
        i = chain_of(pond_nodes[0])
        add_highlight(
            "ponds",
            i,
            "Ponds",
            (
                f"Main trail around the ponds, {width_m[i]:.1f} m wide, world z {wz[i]:.0f} m. "
                "P2 (east, with the island) is the near water; P1 and P3 sit in the same bowl. "
                "Frame the near shore. Water surface is about 86–87 m world z."
            ),
        )
    ridge_nodes = [n for n, stop in zip(stop_nodes, STOPS) if stop[0] == "ridge"]
    # STOPS may not match stop_nodes if we dropped a stop. Use the ridge trail point we snapped,
    # which stays in stop_nodes only if that node is still a stop. Find the high open sample near the ponds.
    if any(id_of[ti[n]] == "USFS-ohv_trail-158-0" and y[n] > 2500 for n in stop_nodes):
        node = next(n for n in stop_nodes if id_of[ti[n]] == "USFS-ohv_trail-158-0" and y[n] > 2500)
        i = chain_of(node)
        can = canopy[i]
        can_txt = "open ground" if (math.isnan(can) or can < 6) else f"canopy about {can:.0f} m"
        add_highlight(
            "ridge",
            i,
            "Ridge view",
            (
                f"High point on the main trail, world z {wz[i]:.0f} m, {width_m[i]:.1f} m wide, {can_txt}. "
                "Turn the camera across the horizon before dropping off the ridge."
            ),
        )

    fast = choose_fast(cum, [x[i] for i in dense], [y[i] for i in dense], width_m, grades)
    if fast:
        _score, i0, i1, mean_w, mean_g, straight = fast
        mid = (i0 + i1) // 2
        add_highlight(
            "fast",
            mid,
            "Fast stretch",
            (
                f"About {cum[i1] - cum[i0]:.0f} m of gentler trail "
                f"(mean grade {mean_g:.0f}%, mean width {mean_w:.1f} m, fairly straight). "
                f"This is the flowing shot. Let the vehicle run and hold a steady hood view. "
                f"Chainage {cum[i0]:.0f}–{cum[i1]:.0f} m."
            ),
        )

    # Lake: closest approach on the driven line.
    lake_i = int(np.argmin(shore))
    if shore[lake_i] <= 80:
        near_other = any(abs(cum[lake_i] - h["cum_m"]) < 180 and h["key"] != "trailhead" for h in highlights)
        can = canopy[lake_i]
        if math.isnan(can) or can < 8:
            can_txt = "Canopy is low, so the water should sit in frame."
        else:
            can_txt = f"Canopy is about {can:.0f} m."
        blurb = (
            f"The bay is about {shore[lake_i]:.0f} m off the trail, "
            f"ground at world z {wz[lake_i]:.1f} m and the lake plane at {LAKE_NAVD - Z_OFFSET:.1f} m. "
            f"{can_txt} Pan toward the shore."
        )
        if near_other or abs(cum[lake_i] - 0) < 160:
            # Fold into the nearest stop's camera line.
            host = min(highlights, key=lambda h: abs(h["cum_m"] - cum[lake_i]))
            host["camera"] += " " + blurb
            host["legend"] = host["legend"] if host["key"] != "trailhead" else "Trailhead / lake"
            if host["key"] == "trailhead":
                host["legend"] = "Trailhead, lake nearby"
        else:
            add_highlight("lake", lake_i, "Lake shore", blurb[0].upper() + blurb[1:])

    wood = canopy_window(cum, canopy, 280.0, "high")
    open_w = canopy_window(cum, canopy, 280.0, "low")
    for kind, picked, legend in (
        ("wooded", wood, "Woods"),
        ("open", open_w, "Open"),
    ):
        if not picked:
            continue
        _score, i0, i1, mean = picked
        mid = (i0 + i1) // 2
        if any(abs(cum[mid] - h["cum_m"]) < 400 for h in highlights):
            host = min(highlights, key=lambda h: abs(h["cum_m"] - cum[mid]))
            if kind == "wooded":
                host["camera"] += f" Woods thicken here (canopy about {mean:.0f} m)."
            else:
                host["camera"] += f" The canopy opens (about {mean:.0f} m)."
            continue
        if kind == "wooded" and mean < 16:
            continue
        if kind == "open" and mean > 6:
            continue
        add_highlight(
            kind,
            mid,
            legend,
            (
                f"{'Under the trees' if kind == 'wooded' else 'Open ground'}, "
                f"canopy about {mean:.0f} m over this {cum[i1] - cum[i0]:.0f} m stretch "
                f"(chainage {cum[i0]:.0f}–{cum[i1]:.0f} m). "
                f"{'A darker, enclosed shot.' if kind == 'wooded' else 'Sky and the far ridge show.'}"
            ),
        )

    for stop in highlights:
        if stop["key"] == "trailhead":
            continue
        if stop["shore_m"] <= 120:
            stop["camera"] += (
                f" The lake is about {stop['shore_m']:.0f} m off the trail "
                f"(ground world z {stop['world_z']:.0f} m, water at {LAKE_NAVD - Z_OFFSET:.1f} m). "
                "This is the cove shot. Pan off the climb toward the water."
            )
            if "lake" not in stop["legend"].lower():
                stop["legend"] += ", lake"

    highlights.sort(key=lambda h: h["cum_m"])
    # Drop a later highlight that landed on the same sample as an earlier one.
    dedup = []
    for stop in highlights:
        if dedup and abs(stop["cum_m"] - dedup[-1]["cum_m"]) < 40 and stop["key"] != "trailhead":
            dedup[-1]["camera"] += " " + stop["camera"]
            continue
        dedup.append(stop)
    highlights = dedup
    for n, stop in enumerate(highlights, start=1):
        stop["n"] = n

    # Shaky: narrow width, or a hard grade step.
    narrow = width_m < 3.0
    steep = np.abs(grades) >= 40.0
    shaky = []
    shaky += group_runs(cum, narrow, lambda a, b: f"narrow, about {float(np.min(width_m[a:b+1])):.1f} m")
    shaky += group_runs(cum, steep, lambda a, b: f"grade reaches {float(np.max(np.abs(grades[a:b+1]))):.0f}%")
    # Snaps wider than 6 m.
    snap_notes = []
    for a, b in zip(path, path[1:]):
        if ti[a] != ti[b]:
            dist = math.hypot(x[b] - x[a], y[b] - y[a])
            if dist >= 6:
                snap_notes.append(
                    f"junction gap {dist:.0f} m near ({x[a]:.0f}, {y[a]:.0f}) between {name_of[ti[a]]} and {name_of[ti[b]]}"
                )

    # JSON waypoints from the 20 m line. Labels only on highlights.
    label_at = {h["i"]: f"{h['n']}. {h['legend']}" for h in highlights}
    waypoints = []
    for i, index in enumerate(dense):
        waypoints.append(
            {
                "local_x": round(float(x[index]), 2),
                "local_y": round(float(y[index]), 2),
                "world_x": round(float(x[index]), 2),
                "world_y": round(float(y[index]), 2),
                "world_z": round(wz[i], 2),
                "cum_m": round(float(cum[i]), 1),
                "label": label_at.get(i),
                "trail_id": id_of[ti[index]],
            }
        )
    payload = {
        "name": "Turkey Bay showcase loop",
        "length_m": round(float(cum[-1]), 1),
        "closes_loop": True,
        "spawn": {
            "name": "spawn_main_trail",
            "local_x": SPAWN[0],
            "local_y": SPAWN[1],
            "note": "Default spawn. First node of Main Trail pts 1-9.",
        },
        "coord_frame": {
            "local_xy": "meters from the southwest corner, x east, y north",
            "world_xy": "same numbers as local x,y",
            "world_z": "theTerrain.ter uint16 * 112/65536 - 20, which is NAVD88 meters minus 107",
            "lake_navd88_m": round(LAKE_NAVD, 2),
            "lake_world_z": round(LAKE_NAVD - Z_OFFSET, 2),
        },
        "max_link_m": round(max_step, 2),
        "reused_m": round(reused, 1),
        "waypoints": waypoints,
        "highlights": [
            {
                "n": h["n"],
                "label": h["legend"],
                "cum_m": round(h["cum_m"], 1),
                "local_x": round(h["local_x"], 2),
                "local_y": round(h["local_y"], 2),
                "world_x": round(h["local_x"], 2),
                "world_y": round(h["local_y"], 2),
                "world_z": round(h["world_z"], 2),
                "trail_id": h["trail_id"],
                "camera": h["camera"],
            }
            for h in highlights
        ],
    }
    json_path = PROC / "showcase_route.json"
    json_path.write_text(json.dumps(payload, indent=2) + "\n")
    print("wrote", json_path, "waypoints", len(waypoints))

    # Lua pins: highlights, corners, and a point at least every 70 m.
    lua_keep = {dense[h["i"]] for h in highlights}
    lua_idx = decimate(x, y, path, lua_keep, 70.0)
    # Reload z for lua nodes. Height was freed; world z matches NAVD88-107 except
    # where the level was edited. Highlights already use ter z. For the thinned
    # line, sample from the dense ter samples by nearest dense point.
    dense_xy = np.column_stack([[x[i] for i in dense], [y[i] for i in dense]])
    lua_pts = []
    for index in lua_idx:
        d2 = (dense_xy[:, 0] - x[index]) ** 2 + (dense_xy[:, 1] - y[index]) ** 2
        lua_pts.append((float(x[index]), float(y[index]), wz[int(np.argmin(d2))]))
    write_lua(lua_pts, OUT / "showcase_route.lua")
    print("lua points", len(lua_pts))

    # Map image. Crop to the route with a margin, north up.
    pad = 180.0
    x0 = max(0.0, min(p[0] for p in lua_pts) - pad)
    x1 = min(4095.0, max(p[0] for p in lua_pts) + pad)
    y0 = max(0.0, min(p[1] for p in lua_pts) - pad)
    y1 = min(4095.0, max(p[1] for p in lua_pts) + pad)
    # Raster row 0 is north. Column is local x.
    col0 = int(math.floor(x0))
    col1 = int(math.ceil(x1))
    row0 = int(math.floor(SIZE - 1 - y1))
    row1 = int(math.ceil(SIZE - 1 - y0))
    col0 = max(0, col0)
    row0 = max(0, row0)
    width_px = min(SIZE - col0, col1 - col0)
    height_px = min(SIZE - row0, row1 - row0)
    out_w = 1600
    out_h = max(1, int(round(out_w * height_px / width_px)))
    window = Window(col0, row0, width_px, height_px)
    with rasterio.open(PROC / "naip_1m.tif") as src:
        naip = src.read((1, 2, 3), window=window, out_shape=(3, out_h, out_w), resampling=Resampling.average)
    with rasterio.open(PROC / "dem_1m_utm16n.tif") as src:
        elev = src.read(1, window=window, out_shape=(out_h, out_w), resampling=Resampling.average).astype(np.float32)
    naip = np.transpose(naip, (1, 2, 0)).astype(np.float32)
    if naip.max() > 255:
        lo, hi = np.percentile(naip, (2, 98))
        naip = np.clip((naip - lo) / max(hi - lo, 1.0), 0, 1) * 255.0
    cell = (x1 - x0) / out_w
    gy, gx = np.gradient(elev, cell, cell)
    slope = np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, gy)
    az, alt = math.radians(315), math.radians(42)
    shade = np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - aspect)
    shade = np.clip(shade, 0, 1)
    rgb = np.clip(naip * (0.42 + 0.58 * shade[..., None]), 0, 255).astype(np.uint8)
    # Extent of the window in local meters. Column col0 center is local x = col0.
    # Row row0 is the north edge: local y = (SIZE - 1 - row0).
    ext_x0 = float(col0)
    ext_x1 = float(col0 + width_px)
    ext_y1 = float(SIZE - 1 - row0)
    ext_y0 = float(ext_y1 - height_px)
    draw_map(
        rgb,
        (ext_x0, ext_x1, ext_y0, ext_y1),
        [(float(x[i]), float(y[i])) for i in dense],
        highlights,
        float(cum[-1]),
        OUT / "showcase_route.jpg",
    )

    # One-page result.
    lines = []
    lines.append("# Turkey Bay showcase loop")
    lines.append("")
    lines.append(
        f"One loop on the mapped trail graph, {cum[-1] / 1000:.2f} km, "
        f"from `spawn_main_trail` (local {SPAWN[0]:.0f}, {SPAWN[1]:.0f}) back to the same point. "
        f"Longest off-trail link on the path is {max_step:.1f} m (endpoint snap, limit {SNAP_M:.0f} m). "
        f"About {reused / 1000:.2f} km ({100 * reused / length:.0f}%) retraces an earlier edge. "
        "Cut-throughs were not used. Lake level is 354.5 ft "
        f"({LAKE_NAVD:.2f} m NAVD88, world z {LAKE_NAVD - Z_OFFSET:.2f})."
    )
    lines.append("")
    lines.append("Drive the yellow line on `review/out/showcase_route.jpg`. "
                 "In the GE console, run `review/out/showcase_route.lua`. "
                 "Clear it with `core_groundMarkers.setPath(nil)` "
                 "(`review/out/showcase_route_clear.lua`).")
    lines.append("")
    lines.append("| # | km | Stop | What the camera should catch |")
    lines.append("|---|----|------|-------------------------------|")
    for stop in highlights:
        camera = stop["camera"].replace("|", "/")
        lines.append(
            f"| {stop['n']} | {stop['cum_m'] / 1000:.2f} | {stop['legend']} | {camera} |"
        )
    lines.append("")
    lines.append("## Shaky sections")
    lines.append("")
    if not shaky and not snap_notes:
        lines.append("No narrow (< 3 m) run and no 40%+ grade run longer than 12 m.")
    else:
        for a, b, why in shaky:
            lines.append(f"- {a / 1000:.2f}–{b / 1000:.2f} km: {why}.")
        for note in snap_notes[:8]:
            lines.append(f"- {note}.")
    lines.append("")
    lines.append(
        "Climb grades are the 30 m windows in `steepest_climbs.csv`. "
        "8357 is 47% but 9.5 m wide. 6302 is 42% on a 4.3 m trail whose recorded max is about 59%. "
        "3301 is 41% and its trail max stays near 42%. "
        "Widths under 3 m and short grade spikes are listed above."
    )
    lines.append("")
    text = "\n".join(lines)
    (ROOT / "RESULT-showcase-route.md").write_text(text)
    print(text)
    (OUT / "SHOWCASE_DONE").write_text("ok\n")
    print("done", length)


if __name__ == "__main__":
    main()

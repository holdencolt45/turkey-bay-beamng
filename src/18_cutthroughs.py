"""Find unofficial cut-through trail candidates from DEM, canopy, NAIP, and rides.

Analysis only. Learns a trail score from official OHV trails plus a train split of
ride_offtrail (hard negatives: non-trail land in the near-trail band and far forest).
Held-out ride_offtrail validates the score. Candidates are ridge-walked from the
score inside the 8–140 m band around mapped trails, then ranked.
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from PIL import Image, ImageDraw, ImageFont
from pyproj import Transformer
from scipy.ndimage import (
    binary_dilation,
    distance_transform_edt,
    gaussian_filter,
    maximum_filter,
)
from shapely.geometry import LineString, mapping

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import EPSG, ORIGIN_E, ORIGIN_N, PROCESSED, RAW, ROOT, SIZE

OUT = PROCESSED / "cutthroughs"
QA = ROOT / "qa-cutthroughs"
RNG = np.random.default_rng(42)

FEATURE_NAMES = [
    "br_contrast",
    "ndvi",
    "greenness",
    "canopy_gap",
    "valley",
    "trough",
    "br_std",
    "bright_vessel",
    "bare",
]

HOLD_FRAC = 0.30
SCORE_THR = 0.50
WALK_STOP = 0.35
MIN_LEN_M = 40.0
MAPPED_BUFFER_M = 8
SEARCH_MAX_M = 140
RIDE_MATCH_M = 10.0
CONNECT_M = 22.0
TOP_N = 10
NBRS = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]


def ensure_dirs():
    OUT.mkdir(parents=True, exist_ok=True)
    QA.mkdir(parents=True, exist_ok=True)


def local_to_rowcol(x, y):
    col = np.clip(np.asarray(x, dtype=np.float64), 0, SIZE - 1)
    row = np.clip((SIZE - 1) - np.asarray(y, dtype=np.float64), 0, SIZE - 1)
    return row, col


def rowcol_to_local(row, col):
    return np.asarray(col, dtype=np.float64), (SIZE - 1) - np.asarray(row, dtype=np.float64)


def bilinear(arr, x, y):
    col = np.clip(np.asarray(x, dtype=np.float64), 0, SIZE - 1.001)
    row = np.clip((SIZE - 1) - np.asarray(y, dtype=np.float64), 0, SIZE - 1.001)
    c0 = np.floor(col).astype(np.int32)
    r0 = np.floor(row).astype(np.int32)
    wc = col - c0
    wr = row - r0
    return (
        arr[r0, c0] * (1 - wc) * (1 - wr)
        + arr[r0, c0 + 1] * wc * (1 - wr)
        + arr[r0 + 1, c0] * (1 - wc) * wr
        + arr[r0 + 1, c0 + 1] * wc * wr
    )


def sample_chain_nodes(nodes, step):
    xs, ys = [], []
    ds = np.array([n["distance_m"] for n in nodes], dtype=np.float64)
    if len(ds) < 2 or ds[-1] < 5:
        return np.array(xs), np.array(ys)
    d = 0.0
    while d <= ds[-1]:
        i = int(np.searchsorted(ds, d, side="right"))
        i = max(1, min(i, len(ds) - 1))
        a, b = nodes[i - 1], nodes[i]
        span = b["distance_m"] - a["distance_m"]
        t = 0.0 if span == 0 else (d - a["distance_m"]) / span
        xs.append(a["x_m"] + t * (b["x_m"] - a["x_m"]))
        ys.append(a["y_m"] + t * (b["y_m"] - a["y_m"]))
        d += step
    return np.array(xs), np.array(ys)


def densify_line_utm(geom, step=8.0):
    xs, ys = [], []
    if geom is None or geom.is_empty:
        return np.array(xs), np.array(ys)
    parts = geom.geoms if geom.geom_type == "MultiLineString" else [geom]
    for part in parts:
        coords = list(part.coords)
        for i in range(len(coords) - 1):
            x0, y0 = coords[i][0] - ORIGIN_E, coords[i][1] - ORIGIN_N
            x1, y1 = coords[i + 1][0] - ORIGIN_E, coords[i + 1][1] - ORIGIN_N
            length = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
            n = max(1, int(length / step))
            for k in range(n + 1):
                t = k / n
                xs.append(x0 + t * (x1 - x0))
                ys.append(y0 + t * (y1 - y0))
    return np.array(xs), np.array(ys)


def frangi_like(img, sigma=2.0, bright_lines=True):
    dxx = gaussian_filter(img, sigma=sigma, order=(0, 2))
    dyy = gaussian_filter(img, sigma=sigma, order=(2, 0))
    dxy = gaussian_filter(img, sigma=sigma, order=(1, 1))
    tmp = np.sqrt(((dxx - dyy) * 0.5) ** 2 + dxy ** 2)
    l1 = 0.5 * (dxx + dyy) + tmp
    l2 = 0.5 * (dxx + dyy) - tmp
    e1 = np.where(np.abs(l1) <= np.abs(l2), l1, l2)
    e2 = np.where(np.abs(l1) <= np.abs(l2), l2, l1)
    rb = np.abs(e1) / (np.abs(e2) + 1e-6)
    s_mag = np.sqrt(e1 ** 2 + e2 ** 2)
    c2 = (0.5 * float(np.percentile(s_mag, 90))) ** 2
    vessel = np.exp(-(rb ** 2) / (2 * 0.25)) * (1.0 - np.exp(-(s_mag ** 2) / (2 * max(c2, 1e-6))))
    if bright_lines:
        vessel = np.where(e2 < 0, vessel, 0.0)
    else:
        vessel = np.where(e2 > 0, vessel, 0.0)
    return vessel.astype(np.float32)


def load_rasters():
    with rasterio.open(PROCESSED / "dem_1m_utm16n.tif") as src:
        dem = src.read(1).astype(np.float32)
    with rasterio.open(PROCESSED / "canopy_height_1m.tif") as src:
        canopy = src.read(1).astype(np.float32)
    canopy = np.where(canopy < -100, np.nan, canopy)
    with rasterio.open(PROCESSED / "naip_1m.tif") as src:
        red = src.read(1).astype(np.float32)
        green = src.read(2).astype(np.float32)
        blue = src.read(3).astype(np.float32)
        nir = src.read(4).astype(np.float32)
    with rasterio.open(PROCESSED / "landcover.tif") as src:
        land = src.read(1)
    return dem, canopy, red, green, blue, nir, land


def build_features(dem, canopy, red, green, blue, nir, land):
    bright = (red + green + blue) / 3.0
    ndvi = (nir - red) / (nir + red + 1e-3)
    greenness = green - red
    br_contrast = bright - gaussian_filter(bright, 8)
    can_f = np.nan_to_num(canopy, nan=20.0)
    canopy_gap = gaussian_filter(can_f, 8) - can_f
    resid = dem - gaussian_filter(dem, 8)
    trough = (-resid).astype(np.float32)
    br2 = gaussian_filter(bright ** 2, 5)
    br_std = np.sqrt(np.maximum(br2 - gaussian_filter(bright, 5) ** 2, 0))
    valley = frangi_like(dem, sigma=2.0, bright_lines=False)
    bright_vessel = np.maximum(
        frangi_like(bright, sigma=1.5, bright_lines=True),
        frangi_like(bright, sigma=3.0, bright_lines=True),
    )
    return {
        "br_contrast": br_contrast.astype(np.float32),
        "ndvi": ndvi.astype(np.float32),
        "greenness": greenness.astype(np.float32),
        "canopy_gap": canopy_gap.astype(np.float32),
        "valley": valley,
        "trough": trough,
        "br_std": br_std.astype(np.float32),
        "bright_vessel": bright_vessel,
        "bare": (land == 3).astype(np.float32),
        "bright": bright.astype(np.float32),
        "canopy_m": np.nan_to_num(canopy, nan=20.0).astype(np.float32),
    }


def gather_feat_matrix(feats, xs, ys):
    row, col = local_to_rowcol(xs, ys)
    r, c = row.astype(np.int32), col.astype(np.int32)
    return np.column_stack([feats[name][r, c] for name in FEATURE_NAMES]).astype(np.float64)


def hillshade(z):
    dzdy, dzdx = np.gradient(z * 1.6, 1.0, 1.0)
    slope = np.arctan(np.hypot(dzdx, dzdy))
    aspect = np.arctan2(-dzdx, dzdy)
    azimuth = np.deg2rad(315.0)
    altitude = np.deg2rad(45.0)
    shaded = np.sin(altitude) * np.cos(slope) + np.cos(altitude) * np.sin(slope) * np.cos(
        azimuth - aspect
    )
    shaded = np.clip(shaded, 0, 1)
    lo, hi = np.percentile(shaded, (2, 98))
    return (np.clip((shaded - lo) / max(hi - lo, 1e-6), 0, 1) * 255).astype(np.uint8)


def cross_section_stats(dem, canopy, bright, xs, ys, half=12.0, step=0.5):
    if len(xs) < 3:
        return {}
    trough_depths, canopy_ctr, canopy_side = [], [], []
    bright_ctr, bright_side, cross_slopes, along_slopes, widths = [], [], [], [], []
    for i in range(1, len(xs) - 1, 2):
        dx, dy = xs[i + 1] - xs[i - 1], ys[i + 1] - ys[i - 1]
        norm = (dx * dx + dy * dy) ** 0.5
        if norm < 0.5:
            continue
        px, py = -dy / norm, dx / norm
        offsets = np.arange(-half, half + 1e-6, step)
        xx, yy = xs[i] + px * offsets, ys[i] + py * offsets
        z = bilinear(dem, xx, yy)
        can = bilinear(np.nan_to_num(canopy, nan=20.0), xx, yy)
        br = bilinear(bright, xx, yy)
        trend = np.polyval(np.polyfit(offsets, z, 1), offsets)
        resid = z - trend
        trough_depths.append(float(-resid[len(resid) // 2]))
        mid = abs(offsets) <= 2.0
        side = (abs(offsets) >= 6.0) & (abs(offsets) <= 10.0)
        if mid.any():
            canopy_ctr.append(float(np.mean(can[mid])))
            bright_ctr.append(float(np.mean(br[mid])))
        if side.any():
            canopy_side.append(float(np.mean(can[side])))
            bright_side.append(float(np.mean(br[side])))
        near = abs(offsets) <= 4.0
        if near.sum() >= 4:
            cross_slopes.append(
                abs(float(z[near][-1] - z[near][0]))
                / max(float(offsets[near][-1] - offsets[near][0]), 1e-3)
            )
        along_slopes.append(
            abs(
                float(bilinear(dem, [xs[i + 1]], [ys[i + 1]])[0])
                - float(bilinear(dem, [xs[i - 1]], [ys[i - 1]])[0])
            )
            / max(norm, 1e-3)
        )
        low = resid < -0.05
        center_i = len(resid) // 2
        if low[center_i]:
            a = center_i
            while a > 0 and low[a - 1]:
                a -= 1
            b = center_i
            while b < len(low) - 1 and low[b + 1]:
                b += 1
            widths.append(float(offsets[b] - offsets[a]))

    def med(a):
        return float(np.median(a)) if a else None

    return {
        "n_profiles": len(trough_depths),
        "trough_depth_m_median": med(trough_depths),
        "trough_depth_m_p75": float(np.percentile(trough_depths, 75)) if trough_depths else None,
        "canopy_center_m_median": med(canopy_ctr),
        "canopy_side_m_median": med(canopy_side),
        "canopy_drop_m_median": med([s - c for c, s in zip(canopy_ctr, canopy_side)])
        if canopy_ctr and canopy_side and len(canopy_ctr) == len(canopy_side)
        else None,
        "bright_center_median": med(bright_ctr),
        "bright_side_median": med(bright_side),
        "bright_lift_median": med([c - s for c, s in zip(bright_ctr, bright_side)])
        if bright_ctr and bright_side and len(bright_ctr) == len(bright_side)
        else None,
        "cross_slope_median": med(cross_slopes),
        "along_slope_median": med(along_slopes),
        "est_width_m_median": med(widths),
        "frac_trough_gt_0.1": float(np.mean(np.array(trough_depths) > 0.1)) if trough_depths else None,
        "frac_trough_gt_0.2": float(np.mean(np.array(trough_depths) > 0.2)) if trough_depths else None,
    }


def sample_lidar_ground(points_xy, n_query=60):
    tiles = sorted((RAW / "lidar").glob("*.copc.laz"))
    if not tiles:
        return {"note": "no COPC tiles"}
    try:
        from laspy import CopcReader
        from laspy.copc import Bounds
    except Exception as exc:
        return {"note": f"CopcReader unavailable: {exc}"}

    to3089 = Transformer.from_crs(26916, 3089, always_xy=True)
    pts = [(x, y) for x, y in points_xy if 20 < x < SIZE - 20 and 20 < y < SIZE - 20]
    if not pts:
        return {"note": "no points"}
    pick = RNG.choice(len(pts), size=min(n_query, len(pts)), replace=False)
    samples = [pts[i] for i in pick]
    samples_3089 = [to3089.transform(ORIGIN_E + x, ORIGIN_N + y) for x, y in samples]
    densities, intensities = [], []
    remaining = set(range(len(samples)))
    for path in tiles:
        if not remaining:
            break
        try:
            with CopcReader.open(path) as reader:
                mins = np.asarray(reader.header.mins, dtype=np.float64)
                maxs = np.asarray(reader.header.maxs, dtype=np.float64)
                for i in list(remaining):
                    e, n = samples_3089[i]
                    if not (mins[0] - 20 <= e <= maxs[0] + 20 and mins[1] - 20 <= n <= maxs[1] + 20):
                        continue
                    rad = 9.84  # ~3 m in US survey feet
                    bounds = Bounds(
                        mins=np.array([e - rad, n - rad, mins[2] - 50.0]),
                        maxs=np.array([e + rad, n + rad, maxs[2] + 50.0]),
                    )
                    pts_q = reader.query(bounds=bounds, resolution=1.0)
                    remaining.discard(i)
                    if pts_q is None or len(pts_q) == 0:
                        densities.append(0.0)
                        continue
                    ground = np.asarray(pts_q.classification) == 2
                    n_g = int(ground.sum())
                    densities.append(n_g / (np.pi * 9.0))
                    if n_g > 0 and hasattr(pts_q, "intensity"):
                        intensities.append(float(np.median(np.asarray(pts_q.intensity)[ground])))
        except Exception:
            continue
    return {
        "n_queried": len(samples) - len(remaining),
        "ground_density_per_m2_median": float(np.median(densities)) if densities else None,
        "ground_density_per_m2_p25": float(np.percentile(densities, 25)) if densities else None,
        "ground_density_per_m2_p75": float(np.percentile(densities, 75)) if densities else None,
        "ground_intensity_median": float(np.median(intensities)) if intensities else None,
        "crs_note": "EPSG:3089 feet queries; density per m^2 in 3 m radius",
    }


def train_logistic(X, y, epochs=700, lr=0.35):
    mu = X.mean(axis=0)
    sd = X.std(axis=0) + 1e-6
    Xs = (X - mu) / sd
    w = np.zeros(X.shape[1], dtype=np.float64)
    b = 0.0
    for _ in range(epochs):
        z = Xs @ w + b
        p = 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))
        g = p - y
        w -= lr * (Xs.T @ g) / len(y)
        b -= lr * float(g.mean())
        w *= 0.999
    return {"mu": mu, "sd": sd, "w": w, "b": b}


def predict_proba(model, X):
    z = ((X - model["mu"]) / model["sd"]) @ model["w"] + model["b"]
    return 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))


def score_raster(feats, model, land, tile=1024):
    score = np.zeros((SIZE, SIZE), dtype=np.float32)
    for r0 in range(0, SIZE, tile):
        r1 = min(SIZE, r0 + tile)
        for c0 in range(0, SIZE, tile):
            c1 = min(SIZE, c0 + tile)
            rr, cc = np.meshgrid(np.arange(r0, r1), np.arange(c0, c1), indexing="ij")
            fr, fc = rr.ravel(), cc.ravel()
            X = np.column_stack([feats[name][fr, fc] for name in FEATURE_NAMES]).astype(np.float64)
            p = predict_proba(model, X).astype(np.float32)
            p[land[fr, fc] == 4] = 0.0
            score[r0:r1, c0:c1] = p.reshape(r1 - r0, c1 - c0)
    return score


def build_mapped_geoms(trails):
    geoms, ids = [], []
    for t in trails:
        nodes = t["nodes"]
        if len(nodes) < 2:
            continue
        line = LineString([(n["x_m"], n["y_m"]) for n in nodes])
        if line.length < 1:
            continue
        geoms.append(line)
        ids.append(str(t.get("trail_number") or t.get("name") or t.get("id")))
    return geoms, ids


def rasterize_lines(geoms, buffer_m=0):
    mask = np.zeros((SIZE, SIZE), dtype=bool)
    for g in geoms:
        if g is None or g.is_empty or g.length < 1:
            continue
        n = max(2, int(g.length))
        xs, ys = [], []
        for i in range(n + 1):
            p = g.interpolate(i / n, normalized=True)
            xs.append(p.x)
            ys.append(p.y)
        r, c = local_to_rowcol(xs, ys)
        mask[r.astype(int), c.astype(int)] = True
    if buffer_m > 0:
        mask = binary_dilation(mask, iterations=int(buffer_m))
    return mask


def connect_trails(geom, trail_geoms, trail_ids, dist_m=CONNECT_M):
    ends = [geom.interpolate(0), geom.interpolate(1, normalized=True)]
    hits = []
    for end in ends:
        best_i, best_d = None, dist_m + 1
        for i, tg in enumerate(trail_geoms):
            d = end.distance(tg)
            if d < best_d:
                best_d, best_i = d, i
        if best_i is not None and best_d <= dist_m:
            hits.append(trail_ids[best_i])
    out = []
    for h in hits:
        if h not in out:
            out.append(h)
    return out


def matches_ride(geom, ride_geoms, dist_m=RIDE_MATCH_M):
    for rg in ride_geoms:
        if geom.distance(rg) <= dist_m:
            return True
    return False


def line_mean_grade(dem, geom, step=5.0):
    if geom.length < step:
        return 0.0
    n = max(2, int(geom.length / step))
    grades, prev_z, prev_d = [], None, 0.0
    for i in range(n + 1):
        d = geom.length * i / n
        pt = geom.interpolate(d)
        z = float(bilinear(dem, [pt.x], [pt.y])[0])
        if prev_z is not None:
            grades.append(abs(z - prev_z) / max(d - prev_d, 1e-3))
        prev_z, prev_d = z, d
    return float(np.mean(grades) * 100.0) if grades else 0.0


def estimate_width(dem, geom, step=12.0):
    if geom.length < 10:
        return None
    widths = []
    n = max(2, int(geom.length / step))
    for i in range(1, n):
        d = geom.length * i / n
        p0 = geom.interpolate(max(0, d - 5))
        p1 = geom.interpolate(min(geom.length, d + 5))
        dx, dy = p1.x - p0.x, p1.y - p0.y
        norm = (dx * dx + dy * dy) ** 0.5
        if norm < 0.3:
            continue
        px, py = -dy / norm, dx / norm
        pt = geom.interpolate(d)
        offsets = np.arange(-8, 8.01, 0.5)
        z = bilinear(dem, pt.x + px * offsets, pt.y + py * offsets)
        resid = z - np.polyval(np.polyfit(offsets, z, 1), offsets)
        center = len(resid) // 2
        if resid[center] >= -0.05:
            continue
        a = center
        while a > 0 and resid[a - 1] < -0.05:
            a -= 1
        b = center
        while b < len(resid) - 1 and resid[b + 1] < -0.05:
            b += 1
        w = float(offsets[b] - offsets[a])
        if 1.0 <= w <= 10.0:
            widths.append(w)
    return float(np.median(widths)) if widths else None


def walk_dir(sm, allow, start, dir0, thr):
    path = [start]
    prev = start
    r, c = start
    best, bestv = None, -1.0
    for dr, dc in NBRS:
        if dr * dir0[0] + dc * dir0[1] <= 0:
            continue
        rr, cc = r + dr, c + dc
        if not (0 <= rr < SIZE and 0 <= cc < SIZE and allow[rr, cc]):
            continue
        if sm[rr, cc] > bestv:
            bestv = sm[rr, cc]
            best = (rr, cc)
    if best is None or bestv < thr * 0.7:
        return path
    cur = best
    path.append(cur)
    for _ in range(500):
        r, c = cur
        pr, pc = prev
        travel = (r - pr, c - pc)
        prp, pcp = -travel[1], travel[0]
        ridge_ok = True
        for s in (-1, 1):
            rr, cc = r + s * prp, c + s * pcp
            if 0 <= rr < SIZE and 0 <= cc < SIZE and sm[rr, cc] > sm[r, c] + 0.03:
                ridge_ok = False
                break
        if not ridge_ok:
            break
        best, bestv = None, -1.0
        for dr, dc in NBRS:
            if dr * travel[0] + dc * travel[1] < 0:
                continue
            rr, cc = r + dr, c + dc
            if not (0 <= rr < SIZE and 0 <= cc < SIZE and allow[rr, cc]):
                continue
            if (rr, cc) in path:
                continue
            if sm[rr, cc] > bestv:
                bestv = sm[rr, cc]
                best = (rr, cc)
        if best is None or bestv < WALK_STOP:
            break
        prev, cur = cur, best
        path.append(cur)
    return path


def ridge_walk_candidates(sm, allow, thr=SCORE_THR):
    local_max = (sm >= maximum_filter(sm, size=9)) & (sm >= thr) & allow
    seeds = list(zip(*np.where(local_max)))
    if len(seeds) > 2500:
        seeds = [seeds[i] for i in RNG.choice(len(seeds), 2500, replace=False)]
    lines = []
    seen = np.zeros((SIZE, SIZE), dtype=bool)
    for s in seeds:
        if seen[s]:
            continue
        r, c = s
        best, bestv = None, -1.0
        for dr, dc in NBRS:
            rr, cc = r + dr, c + dc
            if 0 <= rr < SIZE and 0 <= cc < SIZE and allow[rr, cc] and sm[rr, cc] > bestv:
                bestv = sm[rr, cc]
                best = (dr, dc)
        if best is None:
            continue
        fwd = walk_dir(sm, allow, s, best, thr)
        bwd = walk_dir(sm, allow, s, (-best[0], -best[1]), thr)
        path = list(reversed(bwd[1:])) + fwd
        if len(path) < MIN_LEN_M:
            continue
        for p in path:
            r0, r1 = max(0, p[0] - 1), min(SIZE, p[0] + 2)
            c0, c1 = max(0, p[1] - 1), min(SIZE, p[1] + 2)
            seen[r0:r1, c0:c1] = True
        xs, ys = rowcol_to_local([p[0] for p in path], [p[1] for p in path])
        geom = LineString(np.column_stack([xs, ys]))
        if geom.length < MIN_LEN_M:
            continue
        sc = float(np.mean([sm[p] for p in path]))
        lines.append((geom, sc))
    return lines


def dedupe_lines(lines, sep_m=12.0):
    """Keep higher-score line when midpoints are close and directions similar."""
    if not lines:
        return []
    order = sorted(range(len(lines)), key=lambda i: lines[i][1], reverse=True)
    kept = []
    kept_meta = []
    for i in order:
        geom, sc = lines[i]
        mid = geom.interpolate(0.5, normalized=True)
        # direction
        p0, p1 = geom.coords[0], geom.coords[-1]
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        norm = (dx * dx + dy * dy) ** 0.5 + 1e-9
        dx, dy = dx / norm, dy / norm
        duplicate = False
        for mg, mdx, mdy in kept_meta:
            mm = mg.interpolate(0.5, normalized=True)
            if mid.distance(mm) > sep_m:
                continue
            if abs(dx * mdx + dy * mdy) > 0.7:
                duplicate = True
                break
        if duplicate:
            continue
        kept.append((geom, sc))
        kept_meta.append((geom, dx, dy))
    return kept


def draw_local_line(draw, geom, scale, color, width):
    if geom is None or geom.is_empty:
        return
    parts = geom.geoms if geom.geom_type == "MultiLineString" else [geom]
    for part in parts:
        pts = [(x / scale, ((SIZE - 1) - y) / scale) for x, y in part.coords]
        if len(pts) >= 2:
            draw.line(pts, fill=color, width=width)


def main():
    ensure_dirs()
    print("loading rasters", flush=True)
    dem, canopy, red, green, blue, nir, land = load_rasters()
    feats = build_features(dem, canopy, red, green, blue, nir, land)
    bright = feats["bright"]

    trails_payload = json.loads((PROCESSED / "trails_local_v2.json").read_text())
    ohv = [t for t in trails_payload["trails"] if t.get("kind") == "ohv_trail"]
    roads = [
        t for t in trails_payload["trails"] if t.get("kind") in ("mvum_road", "osm_highway")
    ]
    trail_geoms, trail_ids = build_mapped_geoms(ohv)
    road_geoms, _ = build_mapped_geoms(roads)
    print(f"official OHV {len(ohv)}, roads {len(roads)}", flush=True)

    tm = rasterize_lines(trail_geoms, 0)
    mapped_mask = rasterize_lines(trail_geoms + road_geoms, MAPPED_BUFFER_M)
    road_mask = rasterize_lines(road_geoms, MAPPED_BUFFER_M)
    dist = distance_transform_edt(~tm)
    search = (dist > MAPPED_BUFFER_M) & (dist < SEARCH_MAX_M) & (land != 4) & (~road_mask)

    tx, ty = [], []
    for t in ohv:
        x, y = sample_chain_nodes(t["nodes"], 12.0)
        tx.extend(x)
        ty.extend(y)
    tx, ty = np.array(tx), np.array(ty)

    off = gpd.read_file(PROCESSED / "ride_offtrail.geojson").to_crs(EPSG)
    idx = np.arange(len(off))
    RNG.shuffle(idx)
    n_hold = max(1, int(HOLD_FRAC * len(idx)))
    hold_idx = np.sort(idx[:n_hold])
    train_idx = np.sort(idx[n_hold:])
    off_train, off_hold = off.iloc[train_idx], off.iloc[hold_idx]

    ox_tr, oy_tr = [], []
    for geom in off_train.geometry:
        x, y = densify_line_utm(geom, 8.0)
        ox_tr.extend(x)
        oy_tr.extend(y)
    ox_tr, oy_tr = np.array(ox_tr), np.array(oy_tr)
    ox_ho, oy_ho = [], []
    for geom in off_hold.geometry:
        x, y = densify_line_utm(geom, 4.0)
        ox_ho.extend(x)
        oy_ho.extend(y)
    ox_ho, oy_ho = np.array(ox_ho), np.array(oy_ho)

    # woods / hard negatives for characterization
    paint = binary_dilation(mapped_mask, iterations=7)
    wy, wx = np.where((land == 1) & (~paint))
    pick = RNG.choice(len(wy), size=min(8000, len(wy)), replace=False)
    wx_l = wx[pick].astype(float)
    wy_l = ((SIZE - 1) - wy[pick]).astype(float)

    print("cross-sections", flush=True)
    char = {
        "official_trails": cross_section_stats(dem, canopy, bright, tx, ty),
        "ride_offtrail_train": cross_section_stats(dem, canopy, bright, ox_tr, oy_tr),
        "woods": cross_section_stats(dem, canopy, bright, wx_l[:4000], wy_l[:4000]),
    }

    def pix_summary(xs, ys):
        X = gather_feat_matrix(feats, xs, ys)
        return {
            name: {
                "median": float(np.median(X[:, i])),
                "p25": float(np.percentile(X[:, i], 25)),
                "p75": float(np.percentile(X[:, i], 75)),
            }
            for i, name in enumerate(FEATURE_NAMES)
        }

    char["pixel_features"] = {
        "official": pix_summary(tx, ty),
        "offtrail_train": pix_summary(ox_tr, oy_tr),
        "woods": pix_summary(wx_l, wy_l),
    }

    print("lidar samples", flush=True)
    char["lidar_ground"] = {
        "official": sample_lidar_ground(list(zip(tx, ty)), n_query=60),
        "offtrail_train": sample_lidar_ground(list(zip(ox_tr, oy_tr)), n_query=60),
        "woods": sample_lidar_ground(list(zip(wx_l, wy_l)), n_query=60),
    }

    print("train logistic", flush=True)
    off_paint = np.zeros((SIZE, SIZE), dtype=bool)
    rr, cc = local_to_rowcol(ox_tr, oy_tr)
    off_paint[rr.astype(int), cc.astype(int)] = True
    off_paint = binary_dilation(off_paint, iterations=10)
    neg_band = search & (~off_paint)
    far = (land == 1) & (dist > 40) & (~off_paint) & (~mapped_mask)
    ny, nx = np.where(neg_band)
    fy, fx = np.where(far)
    pickn = RNG.choice(len(ny), size=min(10000, len(ny)), replace=False)
    pickf = RNG.choice(len(fy), size=min(8000, len(fy)), replace=False)
    neg_xy = np.column_stack(
        [
            np.concatenate([nx[pickn], fx[pickf]]).astype(float),
            np.concatenate([(SIZE - 1) - ny[pickn], (SIZE - 1) - fy[pickf]]).astype(float),
        ]
    )
    p_tr = np.column_stack([tx, ty])
    p_tr = p_tr[RNG.choice(len(p_tr), size=min(5000, len(p_tr)), replace=False)]
    p_off = np.column_stack([ox_tr, oy_tr])
    p_off = p_off[RNG.choice(len(p_off), size=min(5000, len(p_off)), replace=False)]
    pos = np.vstack([p_tr, p_off])
    X = np.vstack(
        [
            gather_feat_matrix(feats, pos[:, 0], pos[:, 1]),
            gather_feat_matrix(feats, neg_xy[:, 0], neg_xy[:, 1]),
        ]
    )
    y = np.concatenate([np.ones(len(pos)), np.zeros(len(neg_xy))])
    model = train_logistic(X, y)
    char["model_weights"] = {name: float(w) for name, w in zip(FEATURE_NAMES, model["w"])}
    char["model_bias"] = float(model["b"])
    char["holdout"] = {
        "n_segments_train": int(len(train_idx)),
        "n_segments_hold": int(len(hold_idx)),
        "hold_length_m": float(off_hold["length_m"].sum()),
        "train_length_m": float(off_train["length_m"].sum()),
        "hold_segment_indices": hold_idx.tolist(),
    }
    char["score_threshold"] = SCORE_THR

    print("score grid", flush=True)
    score = score_raster(feats, model, land)
    sm = gaussian_filter(score, 0.9)

    hold_p = score[local_to_rowcol(ox_ho, oy_ho)[0].astype(int), local_to_rowcol(ox_ho, oy_ho)[1].astype(int)]
    woods_p = predict_proba(model, gather_feat_matrix(feats, wx_l, wy_l))
    high = binary_dilation(score >= SCORE_THR, iterations=8)
    rr, cc = local_to_rowcol(ox_ho, oy_ho)
    hit_len = 0.0
    total_len = 0.0
    for geom in off_hold.geometry:
        xs, ys = densify_line_utm(geom, 4.0)
        if len(xs) < 2:
            continue
        steps = np.linalg.norm(np.diff(np.column_stack([xs, ys]), axis=0), axis=1)
        total_len += float(steps.sum())
        r2, c2 = local_to_rowcol(xs, ys)
        inside = high[r2.astype(int), c2.astype(int)]
        hit_len += float(steps[inside[:-1]].sum())
    char["validation"] = {
        "hold_pixel_recall_at_0.5": float((hold_p >= 0.5).mean()),
        "hold_pixel_recall_at_0.6": float((hold_p >= 0.6).mean()),
        "woods_fp_at_0.5": float((woods_p >= 0.5).mean()),
        "hold_length_recall_buffered_8m": float(hit_len / total_len) if total_len else None,
        "hold_length_checked_m": float(total_len),
        "land_pixels_above_0.5_frac": float(((score >= 0.5) & (land != 4)).mean()),
        "search_pixels_above_0.5_frac": float(((score >= 0.5) & search).mean()),
    }
    print("validation", json.dumps(char["validation"]), flush=True)

    print("ridge-walk candidates", flush=True)
    allow = search & (~mapped_mask)
    raw_lines = ridge_walk_candidates(sm, allow, thr=SCORE_THR)
    print(f"raw ridge lines {len(raw_lines)}", flush=True)
    lines = dedupe_lines(raw_lines, sep_m=12.0)
    print(f"after dedupe {len(lines)}", flush=True)

    ride_geoms = []
    for geom in off.geometry:
        if geom is None or geom.is_empty:
            continue
        coords = [((c[0] - ORIGIN_E), (c[1] - ORIGIN_N)) for c in geom.coords]
        if len(coords) >= 2:
            ride_geoms.append(LineString(coords))

    candidates = []
    for geom, sc in lines:
        connects = connect_trails(geom, trail_geoms, trail_ids)
        mid = geom.interpolate(0.5, normalized=True)
        candidates.append(
            {
                "geometry": geom,
                "length_m": float(geom.length),
                "score": float(sc),
                "connects": connects,
                "matches_ride": matches_ride(geom, ride_geoms),
                "mean_grade_pct": line_mean_grade(dem, geom),
                "est_width_m": estimate_width(dem, geom),
                "x_m": float(mid.x),
                "y_m": float(mid.y),
            }
        )

    # candidate-level hold recall
    cm = np.zeros((SIZE, SIZE), dtype=bool)
    for c in candidates:
        n = max(2, int(c["geometry"].length))
        for i in range(n + 1):
            p = c["geometry"].interpolate(i / n, normalized=True)
            r, col = local_to_rowcol(p.x, p.y)
            cm[int(r), int(col)] = True
    cm = binary_dilation(cm, iterations=10)
    char["validation"]["hold_length_near_candidates_10m"] = float(
        cm[rr.astype(int), cc.astype(int)].mean()
    )

    def rank_key(c):
        return (
            1 if len(c["connects"]) >= 2 else 0,
            1 if c["matches_ride"] else 0,
            c["score"],
            c["length_m"],
        )

    candidates.sort(key=rank_key, reverse=True)
    for i, c in enumerate(candidates, start=1):
        c["id"] = f"CT-{i:04d}"

    print(
        f"candidates {len(candidates)} length {sum(c['length_m'] for c in candidates):.0f} m "
        f"connects2 {sum(1 for c in candidates if len(c['connects'])>=2)} "
        f"ride {sum(1 for c in candidates if c['matches_ride'])}",
        flush=True,
    )

    features = []
    for c in candidates:
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "id": c["id"],
                    "length_m": round(c["length_m"], 1),
                    "score": round(c["score"], 4),
                    "connects": ",".join(c["connects"]) if c["connects"] else "none",
                    "matches_ride": "yes" if c["matches_ride"] else "no",
                    "mean_grade_pct": round(c["mean_grade_pct"], 1),
                    "est_width_m": None if c["est_width_m"] is None else round(c["est_width_m"], 1),
                    "x_m": round(c["x_m"], 1),
                    "y_m": round(c["y_m"], 1),
                },
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[round(x, 2), round(y, 2)] for x, y in c["geometry"].coords],
                },
            }
        )
    geojson = {
        "type": "FeatureCollection",
        "name": "cutthrough_candidates",
        "properties": {
            "coordinates": "local meters from southwest sample, x east, y north",
            "origin_sw_easting": ORIGIN_E,
            "origin_sw_northing": ORIGIN_N,
            "horizontal_crs_of_origin": f"EPSG:{EPSG}",
            "score_threshold": SCORE_THR,
        },
        "features": features,
    }
    (OUT / "candidates.geojson").write_text(json.dumps(geojson))
    with (OUT / "candidates.csv").open("w", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "id",
                "length_m",
                "score",
                "connects",
                "matches_ride",
                "mean_grade",
                "est_width",
                "x_m",
                "y_m",
            ],
        )
        writer.writeheader()
        for c in candidates:
            writer.writerow(
                {
                    "id": c["id"],
                    "length_m": round(c["length_m"], 1),
                    "score": round(c["score"], 4),
                    "connects": ",".join(c["connects"]) if c["connects"] else "none",
                    "matches_ride": "yes" if c["matches_ride"] else "no",
                    "mean_grade": round(c["mean_grade_pct"], 1),
                    "est_width": "" if c["est_width_m"] is None else round(c["est_width_m"], 1),
                    "x_m": round(c["x_m"], 1),
                    "y_m": round(c["y_m"], 1),
                }
            )

    np.save(OUT / "score.npy", score.astype(np.float16))
    (OUT / "characteristics.json").write_text(json.dumps(char, indent=2))

    print("QA images", flush=True)
    shade = hillshade(dem)
    scale = SIZE / 1600.0
    ov_w = int(round(SIZE / scale))
    ov_h = int(round(SIZE / scale))
    shade_s = np.array(Image.fromarray(shade).resize((ov_w, ov_h), Image.BILINEAR))
    img = Image.fromarray(np.stack([shade_s, shade_s, shade_s], axis=-1).astype(np.uint8))
    draw = ImageDraw.Draw(img)
    for g in trail_geoms:
        draw_local_line(draw, g, scale, (255, 140, 30), 2)
    for c in candidates:
        draw_local_line(draw, c["geometry"], scale, (0, 255, 255), 2)
    try:
        font = ImageFont.truetype("/usr/share/fonts/dejavu/DejaVuSans.ttf", 14)
    except Exception:
        font = ImageFont.load_default()
    for c in candidates[:TOP_N]:
        draw.text(
            (c["x_m"] / scale + 3, ((SIZE - 1) - c["y_m"]) / scale + 3),
            c["id"],
            fill=(255, 255, 0),
            font=font,
        )
    img.save(QA / "overview.jpg", quality=90)

    naip_rgb = np.stack(
        [red.astype(np.uint8), green.astype(np.uint8), blue.astype(np.uint8)], axis=-1
    )
    for i, c in enumerate(candidates[:TOP_N], start=1):
        half = 120
        cx, cy = int(round(c["x_m"])), int(round(c["y_m"]))
        x0, x1 = max(0, cx - half), min(SIZE, cx + half)
        y0, y1 = max(0, cy - half), min(SIZE, cy + half)
        r1 = int((SIZE - 1) - y1)
        r0 = int((SIZE - 1) - y0)
        r0, r1 = max(0, min(r0, r1)), min(SIZE, max(r0, r1))
        hs = shade[r0:r1, x0:x1]
        left = Image.fromarray(np.stack([hs, hs, hs], axis=-1))
        right = Image.fromarray(naip_rgb[r0:r1, x0:x1])
        for im in (left, right):
            d = ImageDraw.Draw(im)
            pts = [(x - x0, ((SIZE - 1) - y) - r0) for x, y in c["geometry"].coords]
            if len(pts) >= 2:
                d.line(pts, fill=(0, 255, 255), width=2)
            for g in trail_geoms:
                if g.distance(c["geometry"]) > half + 30:
                    continue
                pts = []
                for x, y in g.coords:
                    col = x - x0
                    row = ((SIZE - 1) - y) - r0
                    if -20 <= col <= (x1 - x0) + 20 and -20 <= row <= (r1 - r0) + 20:
                        pts.append((col, row))
                if len(pts) >= 2:
                    d.line(pts, fill=(255, 140, 30), width=2)
        combo = Image.new("RGB", (left.width + right.width, max(left.height, right.height)))
        combo.paste(left, (0, 0))
        combo.paste(right, (left.width, 0))
        ImageDraw.Draw(combo).text(
            (8, 8),
            f"{c['id']} len={c['length_m']:.0f}m score={c['score']:.2f}",
            fill=(255, 255, 0),
            font=font,
        )
        combo.save(QA / f"top_{i:02d}.jpg", quality=92)

    score_u8 = (np.clip(score, 0, 1) * 255).astype(np.uint8)
    sc_s = np.array(Image.fromarray(score_u8).resize((ov_w, ov_h), Image.BILINEAR))
    val = np.zeros((ov_h, ov_w, 3), dtype=np.uint8)
    val[..., 0] = sc_s
    val[..., 1] = (sc_s.astype(np.uint16) * 180 // 255).astype(np.uint8)
    val[..., 2] = 255 - sc_s
    blend = np.clip(0.45 * val.astype(np.float32) + 0.55 * shade_s[:, :, None], 0, 255).astype(
        np.uint8
    )
    vimg = Image.fromarray(blend)
    vd = ImageDraw.Draw(vimg)
    for geom in off_hold.geometry:
        coords = [((c[0] - ORIGIN_E), (c[1] - ORIGIN_N)) for c in geom.coords]
        if len(coords) >= 2:
            draw_local_line(vd, LineString(coords), scale, (255, 40, 40), 2)
    vimg.save(QA / "validation.jpg", quality=90)

    summary = {
        "n_candidates": len(candidates),
        "total_length_m": float(sum(c["length_m"] for c in candidates)),
        "n_connects_ge_2": int(sum(1 for c in candidates if len(c["connects"]) >= 2)),
        "n_matches_ride": int(sum(1 for c in candidates if c["matches_ride"])),
        "score_threshold": SCORE_THR,
        "top10": [
            {
                "id": c["id"],
                "x_m": round(c["x_m"], 1),
                "y_m": round(c["y_m"], 1),
                "length_m": round(c["length_m"], 1),
                "score": round(c["score"], 4),
                "connects": ",".join(c["connects"]) if c["connects"] else "none",
                "matches_ride": "yes" if c["matches_ride"] else "no",
            }
            for c in candidates[:TOP_N]
        ],
        "characteristics": char,
    }
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2))
    print("done", flush=True)
    print(json.dumps({k: summary[k] for k in summary if k != "characteristics"}, indent=2)[:2000])


if __name__ == "__main__":
    main()

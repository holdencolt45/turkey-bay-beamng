"""Canopy height, tree density, and tree candidates from KyFromAbove Phase 2 lidar.

The point cloud is streamed one tile at a time. Only first returns are kept,
and only long enough to update a 1 m maximum-elevation grid.
"""

import csv
import gc
import json
import sys
import time
from pathlib import Path

import laspy
import numpy as np
import rasterio
import requests
from affine import Affine
from pyproj import Transformer
from rasterio.features import rasterize
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (
    EPSG,
    ORIGIN_E,
    ORIGIN_N,
    PROCESSED,
    RAW,
    SIZE,
    TRANSFORM,
    US_SURVEY_FOOT_M,
)

LIDAR = RAW / "lidar"
STAC_TILES = [
    "N182E090",
    "N182E091",
    "N182E092",
    "N182E093",
    "N183E090",
    "N183E091",
    "N183E092",
    "N183E093",
    "N184E090",
    "N184E091",
    "N184E092",
    "N184E093",
    "N185E090",
    "N185E091",
    "N185E092",
    "N185E093",
]
URL = (
    "https://kyfromabove.s3.us-west-2.amazonaws.com/elevation/PointCloud/Phase2/"
    "{name}_LAS_Phase2.copc.laz"
)
# Phase 2 for this site classifies ground (2) and leaves everything else
# unclassified (1), plus a few noise points (7, 18) and lake water (9).
SURFACE_CLASSES = np.array([1, 2], dtype=np.uint8)
NODATA = np.float32(-9999.0)
Z_OFFSET = 107.0
MIN_TREE_M = 3.0
# Odd window so the peak pixel is the center of the neighborhood.
TREE_WINDOW_M = 5
DENSITY_CELL_M = 16
CHUNK = 300_000


def available_gb():
    with open("/proc/meminfo") as f:
        for line in f:
            if line.startswith("MemAvailable"):
                return int(line.split()[1]) / (1024 * 1024)
    return 0.0


def rss_gb():
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith("VmRSS"):
                return int(line.split()[1]) / (1024 * 1024)
    return 0.0


def wait_for_memory(min_gb=2.0):
    for attempt in range(40):
        free = available_gb()
        print(f"mem available {free:.2f} GB rss {rss_gb():.2f} GB", flush=True)
        if free >= min_gb:
            return free
        print(f"waiting for memory, attempt {attempt + 1}", flush=True)
        time.sleep(30)
    raise SystemExit(f"available memory stayed under {min_gb} GB")


def ensure_tiles():
    LIDAR.mkdir(parents=True, exist_ok=True)
    manifest = []
    for name in STAC_TILES:
        dest = LIDAR / f"{name}_LAS_Phase2.copc.laz"
        url = URL.format(name=name)
        if not dest.exists() or dest.stat().st_size < 1000:
            wait_for_memory()
            print(f"download {name}", flush=True)
            part = dest.with_suffix(".laz.part")
            with requests.get(url, stream=True, timeout=120) as resp:
                resp.raise_for_status()
                with part.open("wb") as f:
                    for block in resp.iter_content(8 * 1024 * 1024):
                        if block:
                            f.write(block)
            part.rename(dest)
        manifest.append({"name": name, "href": url, "bytes": dest.stat().st_size})
        print(f"tile {name} {dest.stat().st_size / 1e6:.1f} MB", flush=True)
    (LIDAR / "tiles.json").write_text(json.dumps(manifest, indent=2))
    return manifest


def surface_mask(pts):
    cls = np.asarray(pts.classification)
    rn = np.asarray(pts.return_number)
    keep = rn == 1
    keep &= np.isin(cls, SURFACE_CLASSES)
    names = set(pts.point_format.dimension_names)
    if "withheld" in names:
        keep &= ~np.asarray(pts.withheld).astype(bool)
    if "synthetic" in names:
        keep &= ~np.asarray(pts.synthetic).astype(bool)
    return keep


def bin_tile(path, zgrid, transformer, class_counts):
    kept = 0
    seen = 0
    with laspy.open(path) as src:
        print(f"open {path.name} points {src.header.point_count}", flush=True)
        for pts in src.chunk_iterator(CHUNK):
            cls = np.asarray(pts.classification)
            class_counts += np.bincount(cls, minlength=256)
            seen += int(cls.size)
            if seen % (CHUNK * 8) < CHUNK:
                print(f"  {path.name} {seen}", flush=True)
            keep = surface_mask(pts)
            n = int(keep.sum())
            if n == 0:
                del pts
                continue
            x = np.asarray(pts.x[keep], dtype=np.float64)
            y = np.asarray(pts.y[keep], dtype=np.float64)
            z = np.asarray(pts.z[keep], dtype=np.float32) * np.float32(US_SURVEY_FOOT_M)
            del pts
            e, ncoord = transformer.transform(x, y)
            del x, y
            col = np.floor(e - ORIGIN_E + 0.5).astype(np.int32)
            local_y = np.floor(ncoord - ORIGIN_N + 0.5).astype(np.int32)
            del e, ncoord
            valid = (col >= 0) & (col < SIZE) & (local_y >= 0) & (local_y < SIZE)
            if not np.any(valid):
                del col, local_y, z
                continue
            row = (SIZE - 1) - local_y[valid]
            np.maximum.at(zgrid, (row, col[valid]), z[valid])
            kept += int(valid.sum())
            del col, local_y, z, row
        gc.collect()
    print(f"  binned {kept} first returns of {seen}  rss {rss_gb():.2f} GB", flush=True)
    return kept


def write_tif(path, data, transform, description, nodata):
    profile = {
        "driver": "GTiff",
        "dtype": "float32",
        "width": data.shape[1],
        "height": data.shape[0],
        "count": 1,
        "crs": f"EPSG:{EPSG}",
        "transform": transform,
        "compress": "deflate",
        "predictor": 3,
        "tiled": True,
        "blockxsize": 256,
        "blockysize": 256,
    }
    if nodata is not None:
        profile["nodata"] = float(nodata)
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(data.astype(np.float32), 1)
        dst.set_band_description(1, description)
        dst.update_tags(
            source="KyFromAbove Phase 2 COPC lidar, first returns minus bare-earth DEM",
            vertical_unit="meters",
        )


def build_chm(zgrid, dem, landcover):
    chm = np.full((SIZE, SIZE), NODATA, dtype=np.float32)
    has = zgrid > -1.0e8
    chm[has] = zgrid[has] - dem[has]
    below = has & (chm < 0)
    chm[below] = np.float32(0)
    # Classified water and the pass-1 lake mask are not canopy.
    chm[landcover == 4] = np.float32(0)
    tall = (chm > 45) & (chm != NODATA)
    n_tall = int(tall.sum())
    if n_tall:
        # Taller than a western Kentucky tree. Keep the cells out of the tree list.
        print(f"cells above 45 m set aside: {n_tall}", flush=True)
    return chm, n_tall, int(has.sum()), int(below.sum())


def tree_peaks(chm, window):
    work = np.where(np.isfinite(chm) & (chm != NODATA) & (chm <= 45), chm, np.float32(0))
    mx = ndimage.maximum_filter(work, size=window, mode="constant", cval=0)
    peaks = (work >= MIN_TREE_M) & (work == mx)
    edge = window
    peaks[:edge, :] = False
    peaks[-edge:, :] = False
    peaks[:, :edge] = False
    peaks[:, -edge:] = False
    labels, n = ndimage.label(peaks)
    if n == 0:
        return np.zeros(0, dtype=np.int32), np.zeros(0, dtype=np.int32)
    ys, xs = np.nonzero(peaks)
    labs = labels[ys, xs]
    order = np.argsort(labs, kind="mergesort")
    ys, xs, labs = ys[order], xs[order], labs[order]
    cuts = np.flatnonzero(np.diff(labs)) + 1
    starts = np.r_[0, cuts]
    ends = np.r_[cuts, len(labs)]
    counts = ends - starts
    single = counts == 1
    keep_y = [ys[starts[single]]]
    keep_x = [xs[starts[single]]]
    for a, b in zip(starts[~single], ends[~single]):
        yy = ys[a:b]
        xx = xs[a:b]
        cy = yy.mean()
        cx = xx.mean()
        j = int(np.argmin((yy - cy) ** 2 + (xx - cx) ** 2))
        keep_y.append(np.array([yy[j]], dtype=np.int32))
        keep_x.append(np.array([xx[j]], dtype=np.int32))
    return np.concatenate(keep_y).astype(np.int32), np.concatenate(keep_x).astype(np.int32)


def ohv_mask():
    import geopandas as gpd

    boundary = gpd.read_file(PROCESSED / "turkey_bay_ohv_boundary.geojson").to_crs(EPSG)
    ohv = boundary[boundary["LABEL"] == "Turkey Bay OHV Area"]
    shapes = [(geom, 1) for geom in ohv.geometry]
    mask = rasterize(
        shapes,
        out_shape=(SIZE, SIZE),
        transform=TRANSFORM,
        fill=0,
        dtype=np.uint8,
    )
    return mask


def write_trees(chm, dem, rows, cols, inside):
    z_navd = dem[rows, cols]
    height = chm[rows, cols]
    x = cols.astype(np.float64)
    y = (SIZE - 1 - rows).astype(np.float64)
    z = z_navd - Z_OFFSET
    order = np.lexsort((x, -y))
    path = PROCESSED / "trees_local.csv"
    with path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["x_m", "y_m", "z_m", "height_m", "z_navd88_m"])
        for i in order:
            writer.writerow(
                [
                    f"{x[i]:.1f}",
                    f"{y[i]:.1f}",
                    f"{z[i]:.2f}",
                    f"{float(height[i]):.2f}",
                    f"{float(z_navd[i]):.2f}",
                ]
            )
    return path, height, inside[rows, cols]


def height_report(height):
    qs = [0, 5, 10, 25, 50, 75, 90, 95, 100]
    pct = np.percentile(height, qs)
    bins = [3, 5, 8, 12, 16, 20, 25, 30, 40, 46]
    hist, edges = np.histogram(height, bins=bins)
    print("tree height percentiles", flush=True)
    for q, v in zip(qs, pct):
        print(f"  p{q:02d} {v:.2f} m", flush=True)
    print("tree height bins", flush=True)
    for count, a, b in zip(hist, edges[:-1], edges[1:]):
        print(f"  {a:.0f}-{b:.0f} m  {int(count)}", flush=True)
    return {f"p{q:02d}": round(float(v), 2) for q, v in zip(qs, pct)}


def main():
    wait_for_memory()
    ensure_tiles()
    transformer = Transformer.from_crs(3089, 26916, always_xy=True)
    with rasterio.open(PROCESSED / "dem_1m_utm16n.tif") as src:
        if src.transform != TRANSFORM or src.width != SIZE or src.height != SIZE:
            raise SystemExit(f"DEM grid does not match the terrain square {src.transform}")
        dem = src.read(1).astype(np.float32)
    with rasterio.open(PROCESSED / "landcover.tif") as src:
        if src.transform != TRANSFORM or src.read(1).shape != (SIZE, SIZE):
            raise SystemExit("landcover grid does not match the terrain square")
        landcover = src.read(1)
    zgrid = np.full((SIZE, SIZE), np.float32(-1.0e9), dtype=np.float32)
    class_counts = np.zeros(256, dtype=np.int64)
    total_kept = 0
    for name in STAC_TILES:
        wait_for_memory()
        path = LIDAR / f"{name}_LAS_Phase2.copc.laz"
        total_kept += bin_tile(path, zgrid, transformer, class_counts)
        gc.collect()
    print("class counts", {i: int(c) for i, c in enumerate(class_counts) if c}, flush=True)
    print(f"first-return samples inside the square {total_kept}", flush=True)
    chm, n_tall, n_has, n_below = build_chm(zgrid, dem, landcover)
    del zgrid
    gc.collect()
    chm_path = PROCESSED / "canopy_height_1m.tif"
    write_tif(
        chm_path,
        chm,
        TRANSFORM,
        "canopy height meters, first return minus bare earth",
        NODATA,
    )
    finite = (chm != NODATA) & np.isfinite(chm)
    positive = finite & (chm >= 0.5)
    print(
        f"chm cells {int(finite.sum())} nodata {int((~finite).sum())} "
        f"below_ground_clamped {n_below} above_45m {n_tall}",
        flush=True,
    )
    if positive.any():
        vals = chm[positive]
        print(
            f"chm where >=0.5 m: n={vals.size} median {np.median(vals):.2f} "
            f"p90 {np.percentile(vals, 90):.2f} max {vals.max():.2f}",
            flush=True,
        )
    for window in (5, 7, 9):
        rows, cols = tree_peaks(chm, window)
        print(f"local maxima window {window} m  count {len(rows)}", flush=True)
        del rows, cols
    rows, cols = tree_peaks(chm, TREE_WINDOW_M)
    inside = ohv_mask()
    n_inside = int(inside[rows, cols].sum()) if len(rows) else 0
    print(f"trees {len(rows)} inside OHV polygon {n_inside}", flush=True)
    tree_path, height, inside_flags = write_trees(chm, dem, rows, cols, inside)
    if len(height):
        height_report(height)
        hin = height[inside_flags.astype(bool)]
        if hin.size:
            print(
                f"inside OHV height median {np.median(hin):.2f} p90 {np.percentile(hin, 90):.2f} n={hin.size}",
                flush=True,
            )
    ncell = SIZE // DENSITY_CELL_M
    density = np.zeros((ncell, ncell), dtype=np.float32)
    if len(rows):
        np.add.at(density, (rows // DENSITY_CELL_M, cols // DENSITY_CELL_M), 1)
    # 16 m cell is 0.0256 ha. Stems per hectare = count / 0.0256.
    density *= np.float32(10000.0 / (DENSITY_CELL_M * DENSITY_CELL_M))
    dens_transform = Affine(
        DENSITY_CELL_M,
        0.0,
        ORIGIN_E - 0.5,
        0.0,
        -DENSITY_CELL_M,
        ORIGIN_N + (SIZE - 1) + 0.5,
    )
    dens_path = PROCESSED / "tree_density_16m.tif"
    write_tif(
        dens_path,
        density,
        dens_transform,
        "detected trees per hectare in each 16 m cell",
        None,
    )
    forest = landcover == 1
    if forest.any():
        cover = finite & (chm >= MIN_TREE_M) & forest
        print(
            f"forest cells {int(forest.sum())} with canopy >=3 m {int(cover.sum())} "
            f"({100.0 * cover.sum() / forest.sum():.1f}%)",
            flush=True,
        )
    stats = {
        "source": "KyFromAbove Phase 2 COPC first returns, classes 1 and 2",
        "tree_window_m": TREE_WINDOW_M,
        "min_height_m": MIN_TREE_M,
        "tree_count": int(len(rows)),
        "trees_inside_ohv": n_inside,
        "first_returns_binned": int(total_kept),
        "chm_cells": int(finite.sum()),
        "cells_above_45m_excluded_from_trees": n_tall,
        "density_cell_m": DENSITY_CELL_M,
        "density_max_per_ha": float(density.max()) if density.size else 0,
        "density_mean_per_ha": float(density.mean()) if density.size else 0,
    }
    (PROCESSED / "canopy_stats.json").write_text(json.dumps(stats, indent=2))
    print(f"wrote {chm_path}", flush=True)
    print(f"wrote {dens_path}", flush=True)
    print(f"wrote {tree_path}", flush=True)
    print("done", flush=True)


if __name__ == "__main__":
    main()

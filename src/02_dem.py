"""Mosaic KyFromAbove DEMs onto the 1 m UTM grid and write the heightmap."""

import json
import math
import sys
from pathlib import Path

import numpy as np
import rasterio
from rasterio.fill import fillnodata
from rasterio.warp import Resampling, reproject
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (
    EPSG,
    ORIGIN_E,
    ORIGIN_N,
    PROCESSED,
    RAW,
    SIZE,
    SQUARE_SIZE_M,
    TERRAIN,
    TRANSFORM,
    US_SURVEY_FOOT_M,
)

NODATA_IN = -9999.0


def mosaic():
    tiles = sorted((RAW / "dem").glob("*_DEM_Phase2_cog.tif"))
    if len(tiles) < 8:
        raise SystemExit(f"expected Phase 2 DEM tiles, found {len(tiles)}")
    dest = np.full((SIZE, SIZE), np.nan, dtype=np.float32)
    for path in tiles:
        with rasterio.open(path) as src:
            raw = src.read(1).astype(np.float32)
            nodata = src.nodata
            invalid = ~np.isfinite(raw)
            if nodata is not None:
                invalid |= raw == np.float32(nodata)
            invalid |= raw < -1000
            meters = raw * np.float32(US_SURVEY_FOOT_M)
            meters[invalid] = np.float32(NODATA_IN)
            reproject(
                source=meters,
                destination=dest,
                src_transform=src.transform,
                src_crs=src.crs,
                src_nodata=NODATA_IN,
                dst_transform=TRANSFORM,
                dst_crs=f"EPSG:{EPSG}",
                dst_nodata=np.nan,
                resampling=Resampling.bilinear,
                init_dest_nodata=False,
            )
        print(f"warped {path.name}", flush=True)
    return dest


def fill_voids(dem):
    """Fill small gaps by interpolation. Fill any large void at a flat shore height."""
    invalid = ~np.isfinite(dem)
    before = int(invalid.sum())
    print(f"nodata before fill {before} ({100.0 * before / dem.size:.3f}%)", flush=True)
    work = dem.copy()
    work[invalid] = NODATA_IN
    mask = np.where(invalid, 0, 1).astype(np.uint8)
    # Short search closes tile cracks without pulling a lake into a ramp.
    filled = fillnodata(work, mask=mask, max_search_distance=40, smoothing_iterations=0)
    filled = filled.astype(np.float32)
    still = ~np.isfinite(filled) | (filled == np.float32(NODATA_IN))
    filled[still] = np.nan
    if still.any():
        labels, n = ndimage.label(still)
        print(f"large voids {n}", flush=True)
        for label in range(1, n + 1):
            region = labels == label
            dil = ndimage.binary_dilation(region, iterations=2)
            shore = filled[dil & np.isfinite(filled)]
            if shore.size == 0:
                value = np.nanmedian(filled)
            else:
                value = float(np.median(shore))
            filled[region] = value
            print(f"  void {label} px={int(region.sum())} shore_m={value:.2f}", flush=True)
    after = int((~np.isfinite(filled)).sum())
    if after:
        raise SystemExit(f"nodata remains after fill: {after}")
    print(f"nodata after fill 0 (filled {before})", flush=True)
    return filled, before


def write_products(dem, filled_count):
    PROCESSED.mkdir(parents=True, exist_ok=True)
    TERRAIN.mkdir(parents=True, exist_ok=True)
    dem_path = PROCESSED / "dem_1m_utm16n.tif"
    profile = {
        "driver": "GTiff",
        "dtype": "float32",
        "width": SIZE,
        "height": SIZE,
        "count": 1,
        "crs": f"EPSG:{EPSG}",
        "transform": TRANSFORM,
        "compress": "deflate",
        "predictor": 3,
        "tiled": True,
        "blockxsize": 256,
        "blockysize": 256,
    }
    with rasterio.open(dem_path, "w", **profile) as dst:
        dst.write(dem, 1)
        dst.set_band_description(1, "elevation NAVD88 meters")
        dst.update_tags(
            vertical_datum="NAVD88",
            vertical_unit="meters",
            source="KyFromAbove Phase 2 DEM 2020, US survey feet converted to meters",
        )

    zmin = float(dem.min())
    zmax = float(dem.max())
    z_offset = math.floor(zmin)
    max_height = math.ceil(zmax - z_offset) + 1
    if max_height <= (zmax - z_offset):
        max_height += 1
    q = np.rint((dem - z_offset) * (65536.0 / max_height))
    if q.min() < 0 or q.max() > 65535:
        raise SystemExit(f"heightmap out of range {q.min()} {q.max()}")
    q = q.astype(np.uint16)
    png_path = TERRAIN / "heightmap_u16.png"
    with rasterio.open(
        png_path,
        "w",
        driver="PNG",
        dtype="uint16",
        width=SIZE,
        height=SIZE,
        count=1,
    ) as dst:
        dst.write(q, 1)

    # Round-trip check. GDAL PNG is big-endian on disk and reads back as u16.
    with rasterio.open(png_path) as src:
        back = src.read(1)
    if not np.array_equal(back, q):
        raise SystemExit("heightmap PNG did not round-trip")
    quantum = max_height / 65536.0
    print(
        f"elev {zmin:.3f} to {zmax:.3f} m  offset {z_offset}  maxHeight {max_height}  quantum {quantum:.6f} m",
        flush=True,
    )

    grid = {
        "crs": f"EPSG:{EPSG}",
        "crs_name": "NAD83 / UTM zone 16N",
        "vertical_datum": "NAVD88",
        "origin_sw_easting": ORIGIN_E,
        "origin_sw_northing": ORIGIN_N,
        "size": SIZE,
        "square_size_m": SQUARE_SIZE_M,
        "nominal_side_m": SIZE * SQUARE_SIZE_M,
        "sample_span_m": (SIZE - 1) * SQUARE_SIZE_M,
        "elev_min_navd88_m": round(zmin, 3),
        "elev_max_navd88_m": round(zmax, 3),
        "z_offset_navd88_m": z_offset,
        "max_height_m": max_height,
        "height_quantum_m": quantum,
        "nodata_pixels_filled": filled_count,
        "row0": "north",
        "formula": "terrain_z_m = u16 * max_height_m / 65536; navd88_m = terrain_z_m + z_offset_navd88_m",
    }
    (TERRAIN / "grid.json").write_text(json.dumps(grid, indent=2))
    (PROCESSED / "grid.json").write_text(json.dumps(grid, indent=2))
    print(f"wrote {dem_path} and {png_path}", flush=True)
    return grid


def main():
    dem = mosaic()
    dem, filled_count = fill_voids(dem)
    write_products(dem, filled_count)


if __name__ == "__main__":
    main()

"""Clip USDA NAIP onto the heightmap grid and build a land-cover mask."""

import json
import sys
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image
from rasterio.warp import Resampling, reproject

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import EPSG, PROCESSED, RAW, SIZE, TERRAIN, TRANSFORM

# Class ids for the mask.
FOREST = 1
OPEN = 2
BARE = 3
WATER = 4
CLASS_NAMES = {FOREST: "forest", OPEN: "open_grass", BARE: "bare_dirt_gravel", WATER: "water"}
CLASS_RGB = {
    FOREST: (28, 84, 36),
    OPEN: (154, 186, 78),
    BARE: (186, 154, 96),
    WATER: (36, 92, 168),
}


def mosaic_naip():
    tiles = sorted((RAW / "naip").glob("*.tif"))
    if not tiles:
        raise SystemExit("no NAIP tiles in data/raw/naip")
    dest = np.zeros((4, SIZE, SIZE), dtype=np.float32)
    hit = np.zeros((SIZE, SIZE), dtype=bool)
    for path in tiles:
        with rasterio.open(path) as src:
            print(
                f"{path.name} crs={src.crs} size={src.width}x{src.height} bands={src.count} "
                f"dtype={src.dtypes} nodata={src.nodata} color={src.colorinterp}",
                flush=True,
            )
            if src.count < 4:
                raise SystemExit(f"{path.name} does not have a near-infrared band")
            # The black collar outside a quarter-quad is masked. A real pixel can
            # still be 0 in one band, so the mask is used instead of a 0 nodata value.
            src_mask = src.read_masks(1) > 0
            covered = np.zeros((SIZE, SIZE), dtype=bool)
            for band in range(1, 5):
                raw = src.read(band).astype(np.float32)
                raw[~src_mask] = -1
                temp = np.full((SIZE, SIZE), np.nan, dtype=np.float32)
                reproject(
                    source=raw,
                    destination=temp,
                    src_transform=src.transform,
                    src_crs=src.crs,
                    src_nodata=-1,
                    dst_transform=TRANSFORM,
                    dst_crs=f"EPSG:{EPSG}",
                    dst_nodata=np.nan,
                    resampling=Resampling.bilinear,
                    init_dest_nodata=False,
                )
                fresh = np.isfinite(temp) & ~hit
                dest[band - 1][fresh] = temp[fresh]
                covered |= np.isfinite(temp)
            hit |= covered
        print(f"warped {path.name} coverage {100.0 * hit.mean():.2f}%", flush=True)
    if hit.mean() < 0.98:
        raise SystemExit(f"NAIP covers only {100.0 * hit.mean():.2f}% of the square")
    # Any leftover pixel takes the nearest valid neighbor.
    if not hit.all():
        from scipy import ndimage

        inv = ~hit
        idx = ndimage.distance_transform_edt(inv, return_distances=False, return_indices=True)
        dest[:, inv] = dest[:, idx[0][inv], idx[1][inv]]
    rgb = np.clip(np.rint(dest), 0, 255).astype(np.uint8)
    return rgb


def write_naip(rgb):
    path = PROCESSED / "naip_1m.tif"
    profile = {
        "driver": "GTiff",
        "dtype": "uint8",
        "width": SIZE,
        "height": SIZE,
        "count": 4,
        "crs": f"EPSG:{EPSG}",
        "transform": TRANSFORM,
        "compress": "deflate",
        "predictor": 2,
        "tiled": True,
        "photometric": "RGB",
    }
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(rgb)
        dst.set_band_description(1, "red")
        dst.set_band_description(2, "green")
        dst.set_band_description(3, "blue")
        dst.set_band_description(4, "nir")
    # Small JPEG so the color can be checked without opening the full GeoTIFF.
    preview = np.moveaxis(rgb[:3], 0, -1)
    step = 4
    Image.fromarray(preview[::step, ::step], mode="RGB").save(TERRAIN / "naip_preview.jpg", quality=85)
    print(f"wrote {path}", flush=True)


def classify(rgb, dem):
    red = rgb[0].astype(np.float32)
    green = rgb[1].astype(np.float32)
    blue = rgb[2].astype(np.float32)
    nir = rgb[3].astype(np.float32)
    brightness = (red + green + blue) / 3.0
    ndvi = (nir - red) / np.maximum(nir + red, 1.0)
    ndwi = (green - nir) / np.maximum(green + nir, 1.0)

    # Kentucky Lake is a flat bare-earth surface at about 107.75 m in this
    # lidar. Sun glint on that surface is bright and fails a strict NIR test,
    # so the lake elevation is part of the water rule. Inland water has to be
    # dark, blue, and high-NDWI, which keeps asphalt roads out of the class.
    lake = (dem <= 108.6) & (ndvi < 0.20)
    ponds = (ndwi > 0.35) & (nir < 45) & (ndvi < 0.05) & (blue > red + 8) & (dem > 108.6)
    water = lake | ponds
    forest = (~water) & (ndvi >= 0.40) & (brightness < 110)
    open_grass = (~water) & (~forest) & (ndvi >= 0.22)
    shadow_forest = (~water) & (~forest) & (~open_grass) & (ndvi >= 0.12) & (brightness < 45)

    mask = np.zeros((SIZE, SIZE), dtype=np.uint8)
    mask[water] = WATER
    mask[forest] = FOREST
    mask[open_grass] = OPEN
    mask[shadow_forest] = FOREST
    mask[mask == 0] = BARE

    counts = {CLASS_NAMES[i]: int((mask == i).sum()) for i in CLASS_NAMES}
    counts["fractions"] = {name: round(n / mask.size, 4) for name, n in counts.items() if name != "fractions"}
    print("landcover", json.dumps(counts), flush=True)
    return mask, counts


def write_mask(mask, counts):
    tif = PROCESSED / "landcover.tif"
    profile = {
        "driver": "GTiff",
        "dtype": "uint8",
        "width": SIZE,
        "height": SIZE,
        "count": 1,
        "crs": f"EPSG:{EPSG}",
        "transform": TRANSFORM,
        "compress": "deflate",
        "nodata": 0,
    }
    with rasterio.open(tif, "w", **profile) as dst:
        dst.write(mask, 1)
        dst.update_tags(**{f"class_{k}": v for k, v in CLASS_NAMES.items()})
    color = np.zeros((SIZE, SIZE, 3), dtype=np.uint8)
    for code, rgb in CLASS_RGB.items():
        color[mask == code] = rgb
    png = TERRAIN / "landcover.png"
    Image.fromarray(color, mode="RGB").save(png, optimize=True)
    (PROCESSED / "landcover_stats.json").write_text(json.dumps(counts, indent=2))
    print(f"wrote {tif} and {png}", flush=True)


def main():
    rgb = mosaic_naip()
    write_naip(rgb)
    with rasterio.open(PROCESSED / "dem_1m_utm16n.tif") as dem_src:
        dem = dem_src.read(1)
    mask, counts = classify(rgb, dem)
    write_mask(mask, counts)


if __name__ == "__main__":
    main()

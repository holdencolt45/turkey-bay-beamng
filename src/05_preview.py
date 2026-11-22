"""Hillshade the DEM and draw the boundary and the trail lines on it."""

import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import EPSG, ORIGIN_E, ORIGIN_N, PROCESSED, SIZE, TERRAIN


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
    # Stretch so the relief reads on a screen.
    lo, hi = np.percentile(shaded, (2, 98))
    stretched = np.clip((shaded - lo) / max(hi - lo, 1e-6), 0, 1)
    return (stretched * 255).astype(np.uint8)


def to_pixels(coords):
    pts = []
    for x, y, *rest in coords:
        col = x - ORIGIN_E
        row = (SIZE - 1) - (y - ORIGIN_N)
        pts.append((col, row))
    return pts


def draw_geom(draw, geom, fill, width):
    if geom is None or geom.is_empty:
        return
    if geom.geom_type == "LineString":
        pts = to_pixels(geom.coords)
        if len(pts) >= 2:
            draw.line(pts, fill=fill, width=width)
    elif geom.geom_type == "MultiLineString":
        for part in geom.geoms:
            draw_geom(draw, part, fill, width)
    elif geom.geom_type == "Polygon":
        pts = to_pixels(geom.exterior.coords)
        if len(pts) >= 2:
            draw.line(pts, fill=fill, width=width)
    elif geom.geom_type == "MultiPolygon":
        for part in geom.geoms:
            draw_geom(draw, part, fill, width)


def main():
    with rasterio.open(PROCESSED / "dem_1m_utm16n.tif") as src:
        dem = src.read(1)
    shade = hillshade(dem)
    image = Image.fromarray(np.stack([shade, shade, shade], axis=-1), mode="RGB")
    draw = ImageDraw.Draw(image)

    lines = gpd.read_file(PROCESSED / "trails_and_roads.geojson").to_crs(EPSG)
    styles = {
        "osm_highway": ((40, 170, 255), 2),
        "mvum_road": ((255, 210, 40), 3),
        "ohv_trail": ((255, 120, 30), 3),
    }
    # OSM first so the official lines sit on top.
    for kind in ("osm_highway", "mvum_road", "ohv_trail"):
        color, width = styles[kind]
        subset = lines[lines["kind"] == kind]
        for geom in subset.geometry:
            draw_geom(draw, geom, color, width)

    boundary = gpd.read_file(PROCESSED / "turkey_bay_ohv_boundary.geojson").to_crs(EPSG)
    area = boundary[boundary["LABEL"] == "Turkey Bay OHV Area"]
    for geom in area.geometry:
        draw_geom(draw, geom, (255, 255, 255), 3)

    legend = [
        ((255, 120, 30), "USFS OHV trails"),
        ((255, 210, 40), "USFS MVUM roads"),
        ((40, 170, 255), "OpenStreetMap roads"),
        ((255, 255, 255), "OHV area boundary"),
    ]
    x0, y0 = 24, 24
    draw.rectangle([x0, y0, x0 + 430, y0 + 36 + 28 * len(legend)], fill=(0, 0, 0))
    draw.text((x0 + 12, y0 + 8), "Turkey Bay OHV  hillshade  north up", fill=(255, 255, 255))
    for i, (color, label) in enumerate(legend):
        y = y0 + 40 + i * 28
        draw.rectangle([x0 + 12, y + 6, x0 + 48, y + 16], fill=color)
        draw.text((x0 + 60, y), label, fill=(255, 255, 255))

    out = TERRAIN / "hillshade_trails.png"
    image.save(out, optimize=True)
    # Downscaled copy for a quick look. The full PNG is the deliverable.
    image.resize((1400, 1400), Image.Resampling.BOX).save("/tmp/turkey-bay-hillshade-qa.jpg", quality=80)
    print(f"wrote {out}", flush=True)


if __name__ == "__main__":
    main()

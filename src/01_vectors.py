"""Write the OHV boundary, the terrain square, and trail/road GeoJSON."""

import json
import sys
import zipfile
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.geometry import LineString, box, shape
from shapely.ops import unary_union

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import EPSG, NOMINAL_SIDE_M, ORIGIN_E, ORIGIN_N, PROCESSED, RAW

SQUARE = box(ORIGIN_E, ORIGIN_N, ORIGIN_E + NOMINAL_SIDE_M, ORIGIN_N + NOMINAL_SIDE_M)


def _to_wgs(gdf):
    if gdf.crs is None:
        raise RuntimeError("missing CRS")
    if gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(4326)
    return gdf


def _write(gdf, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    _to_wgs(gdf).to_file(path, driver="GeoJSON")
    print(f"wrote {path} features={len(gdf)}", flush=True)


def _length_km(gdf):
    if gdf.empty:
        return 0.0
    return float(gdf.to_crs(EPSG).length.sum() / 1000.0)


def load_boundary():
    path = (
        RAW
        / "usfs"
        / "RecreationSites2025LandBetweenTheLakes"
        / "RecreationSites2025LandBetweenTheLakes.shp"
    )
    sites = gpd.read_file(path)
    ohv = sites[sites["LABEL"].isin(["Turkey Bay OHV Area", "OHV Camping"])].copy()
    ohv["source"] = "USFS LBL recreation sites 2025"
    ohv["site"] = ohv["LABEL"]
    keep = ["site", "NAME", "LABEL", "TYPE", "ACRES", "REV_DATE", "ACCURACY", "source", "geometry"]
    ohv = ohv[keep]
    ohv["REV_DATE"] = ohv["REV_DATE"].astype(str)
    return ohv


def load_ohv_trails():
    path = (
        RAW
        / "usfs"
        / "OhvTrails2025LandBetweenTheLakes"
        / "OhvTrails2025LandBetweenTheLakes.shp"
    )
    gdf = gpd.read_file(path)
    gdf = gdf.rename(
        columns={
            "TRL_NO": "trail_number",
            "NAME": "name",
            "TRAIL_SURF": "surface",
            "TRAIL_CLAS": "trail_class",
            "DESIGNED_U": "designed_use",
            "COMMENT_": "comment",
            "BEGIN_TERM": "begin_terminus",
            "END_TERMIN": "end_terminus",
        }
    )
    gdf["source"] = "USFS"
    gdf["kind"] = "ohv_trail"
    gdf["highway"] = "track"
    gdf["name"] = gdf["name"].astype(str)
    gdf["trail_number"] = gdf["trail_number"].astype(str)
    cols = [
        "source",
        "kind",
        "name",
        "trail_number",
        "surface",
        "highway",
        "trail_class",
        "designed_use",
        "comment",
        "begin_terminus",
        "end_terminus",
        "geometry",
    ]
    return gdf[cols]


def _first_existing(columns, names):
    lower = {c.lower(): c for c in columns}
    for name in names:
        if name.lower() in lower:
            return lower[name.lower()]
    return None


def load_mvum_roads():
    pieces = []
    usfs = RAW / "usfs"
    for zpath in sorted(usfs.glob("Mvum*.zip")):
        out = usfs / zpath.stem
        if not out.exists():
            out.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(zpath) as zf:
                zf.extractall(out)
        shps = list(out.rglob("*.shp"))
        if not shps:
            print(f"no shp in {zpath.name}", flush=True)
            continue
        gdf = gpd.read_file(shps[0])
        print(zpath.name, "rows", len(gdf), "cols", list(gdf.columns), flush=True)
        name_c = _first_existing(gdf.columns, ["NAME", "ROAD_NAME", "LABEL", "RD_NAME"])
        num_c = _first_existing(
            gdf.columns, ["RTE_NO", "ROAD_NO", "ID", "SYMBOL", "ROUTE_NO", "RH_RD_NUM"]
        )
        surf_c = _first_existing(gdf.columns, ["SURFACE", "SURF_TYPE", "RD_SURFACE", "TRAIL_SURF"])
        gdf["source"] = "USFS"
        gdf["kind"] = "mvum_road"
        gdf["name"] = gdf[name_c].astype(str) if name_c else ""
        gdf["trail_number"] = gdf[num_c].astype(str) if num_c else ""
        gdf["surface"] = gdf[surf_c].astype(str) if surf_c else ""
        gdf["highway"] = "road"
        gdf["trail_class"] = ""
        gdf["designed_use"] = "motor vehicle"
        gdf["comment"] = zpath.stem
        gdf["begin_terminus"] = ""
        gdf["end_terminus"] = ""
        gdf["layer_file"] = zpath.name
        pieces.append(
            gdf[
                [
                    "source",
                    "kind",
                    "name",
                    "trail_number",
                    "surface",
                    "highway",
                    "trail_class",
                    "designed_use",
                    "comment",
                    "begin_terminus",
                    "end_terminus",
                    "layer_file",
                    "geometry",
                ]
            ]
        )
    if not pieces:
        return gpd.GeoDataFrame(
            columns=["source", "kind", "name", "geometry"], geometry="geometry", crs=EPSG
        )
    roads = pd.concat(pieces, ignore_index=True)
    roads = gpd.GeoDataFrame(roads, geometry="geometry", crs=pieces[0].crs)
    roads = roads[roads.geometry.notna() & ~roads.geometry.is_empty]
    return roads.to_crs(EPSG)


def _way_from_element(el):
    geom = el.get("geometry") or []
    coords = [(p["lon"], p["lat"]) for p in geom if "lon" in p and "lat" in p]
    if len(coords) < 2:
        return None
    tags = el.get("tags") or {}
    if "highway" not in tags:
        return None
    return {
        "source": "OSM",
        "kind": "osm_highway",
        "name": tags.get("name") or "",
        "trail_number": tags.get("ref") or "",
        "surface": tags.get("surface") or "",
        "highway": tags.get("highway") or "",
        "trail_class": tags.get("tracktype") or "",
        "designed_use": tags.get("access") or "",
        "comment": "",
        "begin_terminus": "",
        "end_terminus": "",
        "osm_id": f"way/{el.get('id')}",
        "geometry": LineString(coords),
    }


def load_osm_overpass(path):
    data = json.loads(Path(path).read_text())
    rows = []
    for el in data.get("elements", []):
        if el.get("type") != "way":
            continue
        row = _way_from_element(el)
        if row:
            rows.append(row)
    if not rows:
        return gpd.GeoDataFrame(columns=["geometry"], geometry="geometry", crs=4326)
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=4326)


def load_osm_xml(path):
    # GDAL's OSM driver. lines layer includes highway ways.
    gdf = gpd.read_file(path, layer="lines")
    if "highway" not in gdf.columns:
        return gpd.GeoDataFrame(columns=["geometry"], geometry="geometry", crs=4326)
    gdf = gdf[gdf["highway"].notna() & (gdf["highway"].astype(str) != "")].copy()
    other = gdf["other_tags"].fillna("") if "other_tags" in gdf.columns else ""

    def tag(text, key):
        needle = f'"{key}"=>"'
        if not isinstance(text, str) or needle not in text:
            return ""
        rest = text.split(needle, 1)[1]
        return rest.split('"', 1)[0]

    if isinstance(other, str):
        surface = ""
        ref = ""
        tracktype = ""
    else:
        surface = other.map(lambda t: tag(t, "surface"))
        ref = other.map(lambda t: tag(t, "ref"))
        tracktype = other.map(lambda t: tag(t, "tracktype"))
    out = gpd.GeoDataFrame(
        {
            "source": "OSM",
            "kind": "osm_highway",
            "name": gdf["name"].fillna("").astype(str) if "name" in gdf.columns else "",
            "trail_number": ref if not isinstance(ref, str) else "",
            "surface": surface if not isinstance(surface, str) else "",
            "highway": gdf["highway"].astype(str),
            "trail_class": tracktype if not isinstance(tracktype, str) else "",
            "designed_use": "",
            "comment": "",
            "begin_terminus": "",
            "end_terminus": "",
            "osm_id": gdf["osm_id"].map(lambda i: f"way/{i}") if "osm_id" in gdf.columns else "",
            "geometry": gdf.geometry,
        },
        geometry="geometry",
        crs=gdf.crs or 4326,
    )
    return out


def load_osm():
    overpass = RAW / "osm" / "highways.json"
    xml = RAW / "osm" / "extent.osm"
    if overpass.exists() and overpass.stat().st_size > 100:
        print("osm source overpass", overpass, flush=True)
        return load_osm_overpass(overpass)
    if xml.exists():
        print("osm source xml", xml, flush=True)
        return load_osm_xml(xml)
    print("osm missing", flush=True)
    return gpd.GeoDataFrame(columns=["geometry"], geometry="geometry", crs=4326)


def clip_lines(gdf):
    if gdf.empty:
        return gdf
    gdf = gdf.to_crs(EPSG)
    gdf = gdf[gdf.geometry.intersects(SQUARE)].copy()
    gdf["geometry"] = gdf.geometry.intersection(SQUARE)
    gdf = gdf[~gdf.geometry.is_empty]
    # Drop non-lines created by a clip through a point.
    gdf = gdf[gdf.geom_type.isin(["LineString", "MultiLineString"])]
    return gdf


def covered_fraction(official, other, meters=20):
    """Share of official length that lies within `meters` of another network."""
    if official.empty or other.empty:
        return 0.0
    official = official.to_crs(EPSG)
    other = other.to_crs(EPSG)
    zone = unary_union(other.geometry).buffer(meters)
    inside = official.geometry.intersection(zone)
    return float(inside.length.sum() / official.length.sum()) if official.length.sum() else 0.0


def main():
    PROCESSED.mkdir(parents=True, exist_ok=True)
    boundary = load_boundary().to_crs(EPSG)
    area = boundary[boundary["LABEL"] == "Turkey Bay OHV Area"].geometry.iloc[0]
    b = area.bounds
    print(
        f"ohv polygon {b[2]-b[0]:.1f} m E-W by {b[3]-b[1]:.1f} m N-S",
        flush=True,
    )
    print(
        "margin m W/E/S/N",
        round(b[0] - ORIGIN_E, 1),
        round(ORIGIN_E + NOMINAL_SIDE_M - b[2], 1),
        round(b[1] - ORIGIN_N, 1),
        round(ORIGIN_N + NOMINAL_SIDE_M - b[3], 1),
        flush=True,
    )
    _write(boundary, PROCESSED / "turkey_bay_ohv_boundary.geojson")

    square_gdf = gpd.GeoDataFrame(
        [
            {
                "name": "Turkey Bay terrain square",
                "crs": "EPSG:26916",
                "origin_sw_easting": ORIGIN_E,
                "origin_sw_northing": ORIGIN_N,
                "side_m": NOMINAL_SIDE_M,
                "pixels": 4096,
                "meters_per_pixel": 1.0,
                "geometry": SQUARE,
            }
        ],
        geometry="geometry",
        crs=EPSG,
    )
    _write(square_gdf, PROCESSED / "extent_square.geojson")

    trails = load_ohv_trails().to_crs(EPSG)
    trails_in = clip_lines(trails)
    roads = clip_lines(load_mvum_roads())
    osm = clip_lines(load_osm())

    # Align columns for the combined file.
    def align(gdf):
        for col in [
            "source",
            "kind",
            "name",
            "trail_number",
            "surface",
            "highway",
            "trail_class",
            "designed_use",
            "comment",
            "begin_terminus",
            "end_terminus",
            "osm_id",
            "layer_file",
        ]:
            if col not in gdf.columns:
                gdf[col] = ""
        gdf = gdf.copy()
        for col in gdf.columns:
            if col != "geometry":
                gdf[col] = gdf[col].fillna("").astype(str)
        return gdf

    trails_in = align(trails_in)
    roads = align(roads)
    osm = align(osm)
    combined = pd.concat([trails_in, roads, osm], ignore_index=True)
    combined = gpd.GeoDataFrame(combined, geometry="geometry", crs=EPSG)
    _write(combined, PROCESSED / "trails_and_roads.geojson")
    _write(trails_in, PROCESSED / "trails_usfs_ohv.geojson")
    _write(osm, PROCESSED / "trails_osm.geojson")

    # OSM named Turkey Bay features, if the overpass file exists.
    named_path = RAW / "osm" / "named.json"
    named_count = 0
    if named_path.exists():
        named = json.loads(named_path.read_text())
        named_count = len(named.get("elements", []))

    stats = {
        "ohv_acres": float(boundary.loc[boundary["LABEL"] == "Turkey Bay OHV Area", "ACRES"].iloc[0]),
        "ohv_width_m": b[2] - b[0],
        "ohv_height_m": b[3] - b[1],
        "usfs_ohv_features": int(len(trails_in)),
        "usfs_ohv_km": _length_km(trails_in),
        "usfs_ohv_unique_numbers": int(trails_in["name"].nunique()) if len(trails_in) else 0,
        "usfs_ohv_km_inside_polygon": float(
            trails_in.geometry.intersection(area).length.sum() / 1000.0
        )
        if len(trails_in)
        else 0.0,
        "usfs_road_features": int(len(roads)),
        "usfs_road_km": _length_km(roads),
        "osm_features": int(len(osm)),
        "osm_km": _length_km(osm),
        "osm_by_highway_km": {},
        "usfs_length_within_20m_of_osm": covered_fraction(trails_in, osm, 20),
        "osm_length_within_20m_of_usfs": covered_fraction(osm, trails_in, 20),
        "osm_named_turkey_bay_elements": named_count,
    }
    if len(osm):
        osm_m = osm.to_crs(EPSG)
        stats["osm_by_highway_km"] = {
            str(key): round(float(part.length.sum() / 1000.0), 3)
            for key, part in osm_m.groupby("highway")
        }
    stats["usfs_ohv_km"] = round(stats["usfs_ohv_km"], 3)
    stats["usfs_ohv_km_inside_polygon"] = round(stats["usfs_ohv_km_inside_polygon"], 3)
    stats["usfs_road_km"] = round(stats["usfs_road_km"], 3)
    stats["osm_km"] = round(stats["osm_km"], 3)
    stats["usfs_length_within_20m_of_osm"] = round(stats["usfs_length_within_20m_of_osm"], 4)
    stats["osm_length_within_20m_of_usfs"] = round(stats["osm_length_within_20m_of_usfs"], 4)
    (PROCESSED / "trail_stats.json").write_text(json.dumps(stats, indent=2))
    print(json.dumps(stats, indent=2), flush=True)


if __name__ == "__main__":
    main()

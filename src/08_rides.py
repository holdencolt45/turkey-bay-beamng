"""Clip ride GPS tracks and compare them with the official network.

GPX input is a command-line path or glob, $TURKEY_BAY_GPX, or data/raw/rides/*.gpx.
The OHV boundary, the 100 m buffer, and the trail match all use EPSG:26916.
Southwest terrain origin is the same point as pass 1 (400793 E, 4066575 N).

Riding off a trail does not make a trail. Points more than 10 m from every
official line, held for 50 m or more, are written only to ride_offtrail.geojson.
Nothing in this step is added to trails_and_roads, trails_attrs, or the level.
"""

import csv
import glob
import json
import math
import os
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
import numpy as np
import shapely
from pyproj import Transformer
from shapely import STRtree
from shapely.geometry import LineString, Point, mapping

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import EPSG, ORIGIN_E, ORIGIN_N, PROCESSED, RAW, ROOT

M_PER_MI = 1609.344
BUFFER_M = 100.0
MATCH_M = 10.0
SEARCH_M = 18.0
OFF_M = 10.0
OFF_MIN_M = 50.0
PASS_MIN_M = 20.0
REVERSE_M = 20.0
BRIDGE_M = 30.0
# Station span, not the whole line. A flat 4 m cut on the station span
# halved benches that already match the lidar. 2 m is the GPS allowance
# taken off each 20 m station's 10th–90th cross-track span.
GPS_CORRECTION_M = 2.0
WIDTH_STATION_M = 20.0
WIDTH_MIN_M = 2.0
WIDTH_MAX_M = 10.0
AGREE_M = 1.5
DEFAULT_WIDTH_M = 4.0
SPEED_MIN = 0.4
SPEED_MAX_DT = 15.0
BIN_M = 10.0

NS = {"g": "http://www.topografix.com/GPX/1/1"}
TRAIL_HIGHWAYS = {"track", "path", "cycleway", ""}


def expand_gpx_spec(spec):
    """One path, directory, or glob. Directories contribute their *.gpx files."""
    spec = os.path.expanduser(str(spec).strip())
    if not spec:
        return []
    raw = Path(spec)
    options = [raw] if raw.is_absolute() else [ROOT / spec, raw]
    seen = []
    for candidate in options:
        text = str(candidate)
        if text in seen:
            continue
        seen.append(text)
        if any(ch in text for ch in "*?["):
            matches = [Path(item) for item in sorted(glob.glob(text))]
            if matches:
                return matches
            continue
        if candidate.is_dir():
            return sorted(item for item in candidate.glob("*.gpx") if item.is_file())
        if candidate.is_file():
            return [candidate]
    return []


def gpx_paths(argv=None):
    """Tracks to clip.

    Positional arguments are files, directories, or globs. With no arguments,
    $TURKEY_BAY_GPX is used (os.pathsep-separated). Otherwise the default is
    data/raw/rides/*.gpx. If that matches nothing, any *.gpx one directory
    under data/raw is used, so a local raw tree still runs.
    """
    if argv is None:
        argv = sys.argv[1:]
    env = os.environ.get("TURKEY_BAY_GPX", "")
    if argv:
        specs = list(argv)
        fallback = False
    elif env.strip():
        specs = [part for part in env.split(os.pathsep) if part.strip()]
        fallback = False
    else:
        specs = [str(RAW / "rides" / "*.gpx")]
        fallback = True
    found = []
    seen = set()
    for spec in specs:
        for path in expand_gpx_spec(spec):
            key = str(path.resolve()) if path.exists() else str(path)
            if key not in seen:
                seen.add(key)
                found.append(path)
    if fallback and not found:
        for path in sorted(RAW.glob("*/*.gpx")):
            if not path.is_file():
                continue
            key = str(path.resolve())
            if key not in seen:
                seen.add(key)
                found.append(path)
    if not found:
        raise SystemExit(
            "No GPX tracks. Pass paths or globs, set TURKEY_BAY_GPX, "
            "or put files in data/raw/rides/*.gpx."
        )
    return found


@dataclass
class Seg:
    trail_id: str
    source: str
    kind: str
    name: str
    trail_number: str
    highway: str
    trail_class: str
    comment: str
    length_m: float
    line: object
    lonlat: list


@dataclass
class Piece:
    ride_id: str
    date: str
    name: str
    source_file: str
    piece: int
    e: np.ndarray
    n: np.ndarray
    t: np.ndarray
    ele: np.ndarray
    lon: np.ndarray
    lat: np.ndarray
    speed: np.ndarray
    match: np.ndarray = field(default=None)
    match_dist: np.ndarray = field(default=None)
    nearest: np.ndarray = field(default=None)
    nearest_dist: np.ndarray = field(default=None)
    chain: np.ndarray = field(default=None)
    offset: np.ndarray = field(default=None)


def miles(meters):
    return meters / M_PER_MI


def clean(text):
    if text is None:
        return ""
    return str(text).strip()


def parts(geom):
    if geom is None or geom.is_empty:
        return []
    kind = geom.geom_type
    if kind == "LineString":
        return [geom]
    if kind == "MultiLineString":
        return list(geom.geoms)
    if kind == "GeometryCollection":
        out = []
        for item in geom.geoms:
            out.extend(parts(item))
        return out
    return []


def path_length(e, n, i, j):
    if j - i < 2:
        return 0.0
    return float(np.hypot(np.diff(e[i:j]), np.diff(n[i:j])).sum())


def load_gpx(path):
    root = ET.parse(path).getroot()
    meta = root.find("g:metadata/g:name", NS)
    trk = root.find("g:trk/g:name", NS)
    name = clean(meta.text if meta is not None else None) or clean(trk.text if trk is not None else None)
    segments = []
    for seg in root.findall(".//g:trkseg", NS):
        rows = []
        for pt in seg.findall("g:trkpt", NS):
            ele = pt.find("g:ele", NS)
            tm = pt.find("g:time", NS)
            if tm is None or not tm.text:
                continue
            when = datetime.fromisoformat(tm.text.replace("Z", "+00:00")).timestamp()
            rows.append(
                (
                    float(pt.get("lon")),
                    float(pt.get("lat")),
                    when,
                    float(ele.text) if ele is not None and ele.text else np.nan,
                )
            )
        if len(rows) >= 2:
            segments.append(np.asarray(rows, dtype=np.float64))
    return name, segments


def drop_spikes(seg):
    """Drop a point that jumps away and comes back. Mark gaps we should not connect.

    Fast samples stay in the raw track. A step is a gap when it is faster
    than 40 m/s, or when a long time gap hides more than 80 m of missing path.
    """
    lon, lat, t, ele = seg[:, 0], seg[:, 1], seg[:, 2], seg[:, 3]
    to_utm = Transformer.from_crs(4326, EPSG, always_xy=True)
    e, n = to_utm.transform(lon, lat)
    e = np.asarray(e, dtype=np.float64)
    n = np.asarray(n, dtype=np.float64)
    keep = np.ones(len(e), dtype=bool)
    dropped = 0
    for _ in range(6):
        idx = np.flatnonzero(keep)
        changed = False
        if len(idx) < 3:
            break
        for a, b, c in zip(idx[:-2], idx[1:-1], idx[2:]):
            d1 = math.hypot(e[b] - e[a], n[b] - n[a])
            d2 = math.hypot(e[c] - e[b], n[c] - n[b])
            d0 = math.hypot(e[c] - e[a], n[c] - n[a])
            dt = t[c] - t[a]
            if d0 > 0.5:
                lateral = abs((e[c] - e[a]) * (n[a] - n[b]) - (n[c] - n[a]) * (e[a] - e[b])) / d0
            else:
                lateral = max(d1, d2)
            spike = False
            if d1 > 25 and d2 > 25 and d0 < 0.4 * min(d1, d2) and 0 < dt < 30:
                spike = True
            elif lateral > 25 and d1 < 70 and d2 < 70 and 0 < dt < 12:
                spike = True
            if spike:
                keep[b] = False
                dropped += 1
                changed = True
        if not changed:
            break
    e, n, t, ele, lon, lat = e[keep], n[keep], t[keep], ele[keep], lon[keep], lat[keep]
    breaks = np.zeros(len(e) - 1, dtype=bool)
    if len(e) >= 2:
        step = np.hypot(np.diff(e), np.diff(n))
        dt = np.diff(t)
        fast = (dt > 0) & (step / np.maximum(dt, 1e-6) > 40.0) & (step > 25.0)
        gaps = (dt > 15.0) & (step > 80.0)
        breaks = fast | gaps
    return e, n, t, ele, lon, lat, breaks, dropped


def split_runs(e, n, t, ele, lon, lat, breaks):
    if len(e) == 0:
        return []
    runs = []
    start = 0
    for i, brk in enumerate(breaks):
        if brk:
            runs.append((start, i + 1))
            start = i + 1
    runs.append((start, len(e)))
    out = []
    for a, b in runs:
        if b - a >= 2:
            out.append((e[a:b], n[a:b], t[a:b], ele[a:b], lon[a:b], lat[a:b]))
    return out


def clip_ride(path, boundary):
    name, segments = load_gpx(path)
    to_utm = Transformer.from_crs(4326, EPSG, always_xy=True)
    raw_m = 0.0
    clipped_m = 0.0
    dropped = 0
    gap_breaks = 0
    raw_points = 0
    pieces = []
    first_t = None
    for seg in segments:
        raw_points += len(seg)
        e, n, t, ele, lon, lat, breaks, n_drop = drop_spikes(seg)
        dropped += n_drop
        gap_breaks += int(breaks.sum())
        if first_t is None and len(t):
            first_t = float(t[0])
        for er, nr, tr, eler, lonr, latr in split_runs(e, n, t, ele, lon, lat, breaks):
            raw_m += path_length(er, nr, 0, len(er))
            line = LineString(np.column_stack([er, nr]))
            clipped = line.intersection(boundary)
            clipped_m += float(clipped.length)
            inside = np.asarray(shapely.covers(boundary, shapely.points(er, nr)), dtype=bool)
            start = None
            for i, flag in enumerate(inside):
                if flag and start is None:
                    start = i
                if not flag and start is not None:
                    if i - start >= 2:
                        pieces.append((er[start:i], nr[start:i], tr[start:i], eler[start:i], lonr[start:i], latr[start:i]))
                    start = None
            if start is not None and len(er) - start >= 2:
                pieces.append((er[start:], nr[start:], tr[start:], eler[start:], lonr[start:], latr[start:]))
    if first_t is None:
        raise SystemExit(f"no timestamps in {path.name}")
    date = datetime.fromtimestamp(first_t, timezone.utc).strftime("%Y-%m-%d")
    made = []
    for i, (er, nr, tr, eler, lonr, latr) in enumerate(pieces):
        speed = np.full(len(er), np.nan)
        step = np.hypot(np.diff(er), np.diff(nr))
        dt = np.diff(tr)
        good = (dt > 0) & (dt <= SPEED_MAX_DT)
        speed[1:][good] = step[good] / dt[good]
        made.append(
            Piece(
                ride_id=date,
                date=date,
                name=name,
                source_file=path.name,
                piece=i,
                e=er,
                n=nr,
                t=tr,
                ele=eler,
                lon=lonr,
                lat=latr,
                speed=speed,
            )
        )
    return {
        "ride_id": date,
        "date": date,
        "name": name,
        "file": path.name,
        "raw_m": raw_m,
        "clipped_m": clipped_m,
        "raw_points": raw_points,
        "spikes_dropped": dropped,
        "gap_breaks": gap_breaks,
        "pieces": made,
    }


def load_network():
    gdf = gpd.read_file(PROCESSED / "trails_and_roads.geojson").to_crs(EPSG)
    to_wgs = Transformer.from_crs(EPSG, 4326, always_xy=True)
    segs = []
    for feat_i, row in gdf.iterrows():
        for part_i, geom in enumerate(parts(row.geometry)):
            line = shapely.force_2d(geom)
            coords = list(line.coords)
            if len(coords) < 2:
                continue
            xs, ys = line.xy
            lons, lats = to_wgs.transform(list(xs), list(ys))
            lonlat = [[round(float(lon), 6), round(float(lat), 6)] for lon, lat in zip(lons, lats)]
            segs.append(
                Seg(
                    trail_id=f"{clean(row.get('source'))}-{clean(row.get('kind'))}-{feat_i}-{part_i}",
                    source=clean(row.get("source")),
                    kind=clean(row.get("kind")),
                    name=clean(row.get("name")),
                    trail_number=clean(row.get("trail_number")),
                    highway=clean(row.get("highway")).lower(),
                    trail_class=clean(row.get("trail_class")),
                    comment=clean(row.get("comment")),
                    length_m=float(line.length),
                    line=line,
                    lonlat=lonlat,
                )
            )
    return segs


def is_road(seg):
    if seg.kind == "mvum_road":
        return True
    if seg.kind == "ohv_trail":
        return False
    return seg.highway not in TRAIL_HIGHWAYS


def segment_alignment(line, ex, ny, travel):
    vn = math.hypot(travel[0], travel[1])
    if vn < 0.4:
        return 0.0
    pt = Point(float(ex), float(ny))
    dist_along = float(line.project(pt))
    a = line.interpolate(max(0.0, dist_along - 3.0))
    b = line.interpolate(min(float(line.length), dist_along + 3.0))
    tx, ty = b.x - a.x, b.y - a.y
    tn = math.hypot(tx, ty)
    if tn < 0.4:
        return 0.0
    return abs(tx * travel[0] + ty * travel[1]) / (tn * vn)


def choose_segment(cands, segs, prev_id, ex, ny, travel):
    """Pick the official line under this point.

    USFS OHV wins over a coincident OSM track. A real road wins when he is
    actually on the road. Nothing farther than 10 m is a match.
    """
    if not cands:
        return -1, None
    best_dist = min(dist for _, dist in cands)
    viable = [(si, dist) for si, dist in cands if dist <= MATCH_M]
    if not viable:
        return -1, best_dist
    nearest = min(dist for _, dist in viable)

    def score(si, dist):
        seg = segs[si]
        value = dist
        if seg.kind == "ohv_trail":
            value -= 6.0
        elif is_road(seg) and dist <= nearest + 2.5:
            value -= 8.0
        elif is_road(seg):
            value -= 2.0
        if seg.trail_id == prev_id:
            value -= 4.0
        value -= 3.0 * segment_alignment(seg.line, ex, ny, travel)
        kind_rank = 0 if seg.kind == "ohv_trail" else 1
        return (value, dist, kind_rank)

    close = []
    for si, dist in viable:
        if dist <= nearest + 6.0 or segs[si].trail_id == prev_id:
            close.append((si, dist))
    if not close:
        close = viable
    si, dist = min(close, key=lambda item: score(*item))
    return si, dist


def match_pieces(pieces, segs):
    lines = [seg.line for seg in segs]
    tree = STRtree(lines)
    counts = [len(piece.e) for piece in pieces]
    if not counts or sum(counts) == 0:
        return
    e = np.concatenate([piece.e for piece in pieces])
    n = np.concatenate([piece.n for piece in pieces])
    pts = shapely.points(e, n)
    buckets = [[] for _ in range(len(e))]
    pairs = tree.query(pts, predicate="dwithin", distance=SEARCH_M)
    for pi, si in zip(pairs[0].tolist(), pairs[1].tolist()):
        dist = float(lines[si].distance(pts[pi]))
        if dist <= SEARCH_M:
            buckets[pi].append((si, dist))
    missing = [i for i, items in enumerate(buckets) if not items]
    if missing:
        sub = shapely.points(e[missing], n[missing])
        found = tree.query_nearest(sub, all_matches=False, return_distance=True)
        indices, dists = found
        # One nearest geometry per missing point.
        order = np.argsort(indices[0])
        tree_idx = indices[1][order]
        near_d = np.asarray(dists, dtype=np.float64)[order]
        for local, si, dist in zip(missing, tree_idx.tolist(), near_d.tolist()):
            buckets[local].append((int(si), float(dist)))

    offset = 0
    for piece, count in zip(pieces, counts):
        match = np.full(count, -1, dtype=np.int32)
        match_dist = np.full(count, np.nan)
        nearest = np.full(count, -1, dtype=np.int32)
        nearest_dist = np.full(count, np.nan)
        chain = np.full(count, np.nan)
        signed = np.full(count, np.nan)
        prev = None
        for i in range(count):
            travel = (0.0, 0.0)
            if 0 < i < count - 1:
                travel = (float(piece.e[i + 1] - piece.e[i - 1]), float(piece.n[i + 1] - piece.n[i - 1]))
            elif i > 0:
                travel = (float(piece.e[i] - piece.e[i - 1]), float(piece.n[i] - piece.n[i - 1]))
            items = buckets[offset + i]
            if items:
                si_near, dist_near = min(items, key=lambda item: item[1])
                nearest[i] = si_near
                nearest_dist[i] = dist_near
            si, dist = choose_segment(items, segs, prev, piece.e[i], piece.n[i], travel)
            if si >= 0:
                match[i] = si
                match_dist[i] = dist
                prev = segs[si].trail_id
                line = segs[si].line
                pt = Point(float(piece.e[i]), float(piece.n[i]))
                along = float(line.project(pt))
                chain[i] = along
                nearest_pt = line.interpolate(along)
                a = line.interpolate(max(0.0, along - 2.0))
                b = line.interpolate(min(float(line.length), along + 2.0))
                cross = (b.x - a.x) * (pt.y - nearest_pt.y) - (b.y - a.y) * (pt.x - nearest_pt.x)
                sign = 1.0 if cross >= 0 else -1.0
                signed[i] = sign * float(dist if dist is not None else dist_near)
            else:
                prev = None
                if dist is not None:
                    match_dist[i] = dist
        piece.match = match
        piece.match_dist = match_dist
        piece.nearest = nearest
        piece.nearest_dist = nearest_dist
        piece.chain = chain
        piece.offset = signed
        offset += count
        print(f"  matched {piece.ride_id} piece {piece.piece}  points {count}", flush=True)


def split_reversal(values):
    """Half-open ranges, one per direction, split when chainage reverses 20 m."""
    n = len(values)
    if n < 4:
        return [(0, n)] if n else []
    ranges = []
    start = 0
    mode = 0
    ext_i = 0
    ext_v = values[0]
    for i in range(1, n):
        value = values[i]
        if mode >= 0 and value >= ext_v:
            mode = 1
            ext_v = value
            ext_i = i
        elif mode <= 0 and value <= ext_v:
            mode = -1
            ext_v = value
            ext_i = i
        elif mode > 0 and ext_v - value >= REVERSE_M and ext_i > start:
            ranges.append((start, ext_i + 1))
            start = ext_i
            mode = -1
            ext_v = value
            ext_i = i
        elif mode < 0 and value - ext_v >= REVERSE_M and ext_i > start:
            ranges.append((start, ext_i + 1))
            start = ext_i
            mode = 1
            ext_v = value
            ext_i = i
    if n - start >= 2:
        ranges.append((start, n))
    if not ranges:
        ranges.append((0, n))
    return ranges


def collect_passes(pieces, segs):
    """A pass is one continuous ride along one official segment, at least 20 m."""
    passes = []
    for piece in pieces:
        n = len(piece.e)
        i = 0
        while i < n:
            si = int(piece.match[i])
            if si < 0:
                i += 1
                continue
            j = i + 1
            while j < n:
                if int(piece.match[j]) == si:
                    j += 1
                    continue
                if int(piece.match[j]) < 0:
                    k = j
                    while k < n and int(piece.match[k]) < 0:
                        k += 1
                    gap = path_length(piece.e, piece.n, j - 1, k if k < n else k)
                    if k < n and int(piece.match[k]) == si and gap <= BRIDGE_M and (k - j) <= 8:
                        j = k + 1
                        continue
                break
            idxs = [k for k in range(i, j) if int(piece.match[k]) == si]
            if len(idxs) >= 2:
                chains = [float(piece.chain[k]) for k in idxs]
                for a, b in split_reversal(chains):
                    chosen = idxs[a:b]
                    if len(chosen) < 2:
                        continue
                    length = path_length(piece.e, piece.n, chosen[0], chosen[-1] + 1)
                    if length < PASS_MIN_M:
                        continue
                    passes.append(
                        {
                            "ride_id": piece.ride_id,
                            "si": si,
                            "trail_id": segs[si].trail_id,
                            "piece": piece,
                            "index": chosen,
                            "length_m": length,
                        }
                    )
            i = j
    return passes


def moving_speeds(piece, indices):
    speeds = []
    for idx in indices:
        speed = piece.speed[idx]
        if np.isnan(speed):
            continue
        if speed < SPEED_MIN:
            continue
        speeds.append(float(speed))
    return speeds


def usage_tables(passes, segs, attrs):
    by_seg = defaultdict(list)
    for item in passes:
        by_seg[item["si"]].append(item)
    rows = []
    for si, seg in enumerate(segs):
        group = by_seg.get(si, [])
        if seg.kind != "ohv_trail" and not group:
            continue
        ride_ids = []
        for item in group:
            if item["ride_id"] not in ride_ids:
                ride_ids.append(item["ride_id"])
        speeds = []
        bins = set()
        ridden = 0.0
        points = []
        for item in group:
            ridden += item["length_m"]
            speeds.extend(moving_speeds(item["piece"], item["index"]))
            for idx in item["index"]:
                along = float(item["piece"].chain[idx])
                if not np.isnan(along):
                    bins.add(int(along // 5.0))
                points.append((along, item["piece"], idx))
        covered = min(seg.length_m, len(bins) * 5.0)
        median = p10 = None
        if len(speeds) >= 5:
            arr = np.asarray(speeds)
            median = float(np.median(arr))
            p10 = float(np.percentile(arr, 10))
        slow_chain = slow_speed = slow_x = slow_y = None
        if median is not None and points:
            station = defaultdict(list)
            for along, piece, idx in points:
                speed = piece.speed[idx]
                if np.isnan(speed) or speed < SPEED_MIN:
                    continue
                station[int(along // 30.0)].append((speed, piece.e[idx], piece.n[idx], along))
            best = None
            for samples in station.values():
                if len(samples) < 4:
                    continue
                med = float(np.median([s[0] for s in samples]))
                if med > min(4.0, 0.75 * median):
                    continue
                if best is None or med < best[0]:
                    best = (med, samples)
            if best is not None:
                med, samples = best
                slow_speed = med
                slow_x = float(np.mean([s[1] for s in samples]) - ORIGIN_E)
                slow_y = float(np.mean([s[2] for s in samples]) - ORIGIN_N)
                slow_chain = float(np.mean([s[3] for s in samples]))
        attr = attrs.get(seg.trail_id, {})
        length_m = float(attr.get("length_m") or seg.length_m)
        rows.append(
            {
                "si": si,
                "trail_id": seg.trail_id,
                "trail_number": seg.trail_number,
                "name": seg.name,
                "kind": seg.kind,
                "source": seg.source,
                "highway": seg.highway,
                "comment": seg.comment,
                "length_m": round(length_m, 1),
                "rides": ";".join(ride_ids),
                "n_rides": len(ride_ids),
                "n_passes": len(group),
                "n_points": sum(len(item["index"]) for item in group),
                "ridden_m": round(ridden, 1),
                "covered_m": round(covered, 1),
                "median_speed_mps": None if median is None else round(median, 2),
                "p10_speed_mps": None if p10 is None else round(p10, 2),
                "slow_chainage_m": None if slow_chain is None else round(slow_chain, 1),
                "slow_speed_mps": None if slow_speed is None else round(slow_speed, 2),
                "slow_x_m": None if slow_x is None else round(slow_x, 1),
                "slow_y_m": None if slow_y is None else round(slow_y, 1),
                "passes": group,
            }
        )
    return rows


def width_tables(usage_rows, attrs):
    """Width from overlapping passes, station by station.

    On each 20 m station where two passes both have points, the 10th–90th
    cross-track span is the local spread. The segment takes the median of
    those stations, then 2 m comes off for GPS noise. Measuring the whole
    line at once treats a bend in the centerline as extra width. Pass medians
    have to sit at least 1.5 m apart or the span is one noisy line, not a tread.
    """
    compare_rows = []
    final_rows = []
    for row in usage_rows:
        if row["kind"] != "ohv_trail":
            continue
        attr = attrs.get(row["trail_id"], {})
        lidar_w = attr.get("width_est_m")
        lidar_method = attr.get("width_method") or ""
        lidar_measured = lidar_method == "cross_section" and lidar_w not in (None, "")
        passes = row["passes"]
        bin_passes = defaultdict(set)
        samples = []
        for ordinal, item in enumerate(passes):
            piece = item["piece"]
            for idx in item["index"]:
                along = piece.chain[idx]
                off = piece.offset[idx]
                if np.isnan(along) or np.isnan(off):
                    continue
                bin_id = int(float(along) // BIN_M)
                bin_passes[bin_id].add(ordinal)
                samples.append((bin_id, ordinal, float(off)))
        # 20 m stations. A station counts when two passes both left points there.
        station_bins = defaultdict(list)
        station_pass = defaultdict(lambda: defaultdict(list))
        for bin10, ordinal, off in samples:
            station = int((bin10 * BIN_M) // WIDTH_STATION_M)
            station_bins[station].append(off)
            station_pass[station][ordinal].append(off)
        local_spreads = []
        local_seps = []
        used_bins = []
        for station, offs in station_bins.items():
            groups = station_pass[station]
            if len(groups) < 2 or len(offs) < 4:
                continue
            local_spreads.append(float(np.percentile(offs, 90) - np.percentile(offs, 10)))
            medians = [float(np.median(vals)) for vals in groups.values()]
            local_seps.append(max(medians) - min(medians))
            used_bins.append(station)
        overlap_m = len(used_bins) * WIDTH_STATION_M
        n_overlap_passes = 0
        if used_bins:
            seen = set()
            for station in used_bins:
                seen.update(station_pass[station])
            n_overlap_passes = len(seen)
        n_width_points = int(sum(len(station_bins[station]) for station in used_bins))
        width = None
        reason = ""
        p10 = p90 = spread = sep = None
        if used_bins:
            pooled = np.concatenate([np.asarray(station_bins[station]) for station in used_bins])
            p10 = float(np.percentile(pooled, 10))
            p90 = float(np.percentile(pooled, 90))
        if len(passes) < 2:
            reason = "fewer than 2 passes"
        elif len(local_spreads) < 3 or n_overlap_passes < 2 or n_width_points < 12:
            reason = "passes do not overlap enough"
        else:
            spread = float(np.median(local_spreads))
            sep = float(np.median(local_seps))
            estimate = spread - GPS_CORRECTION_M
            if sep < 1.5:
                reason = "pass medians sit inside GPS noise"
            elif estimate < WIDTH_MIN_M:
                reason = "station span is explained by the 2 m GPS allowance"
            elif estimate > WIDTH_MAX_M:
                reason = "station span is too wide to be one tread"
            else:
                width = round(estimate, 1)
                reason = "median 20 m station span, 10th-90th, minus 2 m GPS"
        if width is not None and lidar_measured:
            delta = width - float(lidar_w)
            if abs(delta) <= AGREE_M:
                compare = "agree"
            else:
                compare = "disagree"
        elif width is not None:
            compare = "rides_only"
            delta = None
        elif lidar_measured:
            compare = "lidar_only"
            delta = None
        else:
            compare = "neither"
            delta = None

        if width is not None and lidar_measured and compare == "agree":
            final = round((width + float(lidar_w)) / 2.0, 1)
            source = "both"
            note = "ride spread and lidar bench agree within 1.5 m"
        elif width is not None and lidar_measured and width < float(lidar_w):
            final = float(lidar_w)
            source = "lidar"
            note = "tracks sit inside the lidar bench; use the bench"
        elif width is not None and lidar_measured and n_overlap_passes >= 3 and n_width_points >= 20:
            final = width
            source = "rides"
            note = "driven spread is wider than the lidar bench, with 3 or more passes"
        elif width is not None and lidar_measured:
            final = float(lidar_w)
            source = "lidar"
            note = "bench kept; ride sample is too thin to override it"
        elif width is not None:
            final = width
            source = "rides"
            note = "no lidar bench; width from overlapping ride passes"
        elif lidar_measured:
            final = float(lidar_w)
            source = "lidar"
            note = "lidar bench; not enough overlapping passes for a ride width"
        else:
            final = DEFAULT_WIDTH_M
            source = "default"
            note = "no lidar bench and no ride width; pass-1 4 m"
        compare_rows.append(
            {
                "trail_id": row["trail_id"],
                "trail_number": row["trail_number"],
                "name": row["name"],
                "length_m": row["length_m"],
                "n_passes": row["n_passes"],
                "n_passes_overlap": n_overlap_passes,
                "n_points_width": n_width_points,
                "overlap_m": round(overlap_m, 1),
                "offset_p10_m": none_round(p10, 2),
                "offset_p90_m": none_round(p90, 2),
                "spread_m": none_round(spread, 2),
                "pass_median_separation_m": none_round(sep, 2),
                "gps_correction_m": GPS_CORRECTION_M,
                "width_rides_m": "" if width is None else width,
                "width_lidar_m": "" if not lidar_measured else lidar_w,
                "width_lidar_method": lidar_method,
                "delta_rides_minus_lidar_m": "" if delta is None else round(delta, 1),
                "compare": compare,
                "note": reason,
            }
        )
        final_rows.append(
            {
                "trail_id": row["trail_id"],
                "trail_number": row["trail_number"],
                "name": row["name"],
                "length_m": row["length_m"],
                "width_m": final,
                "source": source,
                "width_lidar_m": "" if not lidar_measured else lidar_w,
                "width_rides_m": "" if width is None else width,
                "n_passes": row["n_passes"],
                "note": note,
            }
        )
    return compare_rows, final_rows


def none_round(value, digits):
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    return round(float(value), digits)


def offtrail_features(pieces, segs):
    features = []
    for piece in pieces:
        dist = piece.nearest_dist
        mask = dist > OFF_M
        n = len(mask)
        i = 0
        while i < n:
            if not mask[i]:
                i += 1
                continue
            j = i + 1
            while j < n and mask[j]:
                j += 1
            length = path_length(piece.e, piece.n, i, j)
            if length >= OFF_MIN_M and j - i >= 2:
                window = dist[i:j]
                nearest_ids = [int(piece.nearest[k]) for k in range(i, j) if int(piece.nearest[k]) >= 0]
                nearest_name = ""
                if nearest_ids:
                    counts = defaultdict(int)
                    for si in nearest_ids:
                        label = segs[si].name or segs[si].trail_number or segs[si].trail_id
                        counts[label] += 1
                    nearest_name = max(counts, key=counts.get)
                coords = [[round(float(piece.lon[k]), 6), round(float(piece.lat[k]), 6)] for k in range(i, j)]
                features.append(
                    {
                        "type": "Feature",
                        "properties": {
                            "ride_id": piece.ride_id,
                            "date": piece.date,
                            "name": piece.name,
                            "source_file": piece.source_file,
                            "length_m": round(length, 1),
                            "length_mi": round(miles(length), 3),
                            "n_points": j - i,
                            "min_dist_m": round(float(np.min(window)), 1),
                            "median_dist_m": round(float(np.median(window)), 1),
                            "max_dist_m": round(float(np.max(window)), 1),
                            "nearest_line": nearest_name,
                            "time_start": iso(piece.t[i]),
                            "time_end": iso(piece.t[j - 1]),
                            "role": "reference",
                            "note": "Reference only. Riding here does not make it a trail. Not for the trail or road network.",
                        },
                        "geometry": {"type": "LineString", "coordinates": coords},
                    }
                )
            i = j
    return features


def iso(timestamp):
    return datetime.fromtimestamp(float(timestamp), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def json_num(value, digits):
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    return round(float(value), digits)


def ride_features(pieces):
    features = []
    for piece in pieces:
        coords = [[round(float(lon), 6), round(float(lat), 6)] for lon, lat in zip(piece.lon, piece.lat)]
        matched = []
        for si in piece.match.tolist():
            matched.append(None if si < 0 else None)  # filled below
        # The segment id lives on the piece via the network, filled by the caller.
        features.append((piece, coords))
    return features


def write_rides(pieces, segs, path, ride_rows):
    by_id = {row["ride_id"]: row for row in ride_rows}
    features = []
    for piece in pieces:
        meta = by_id[piece.ride_id]
        matched = []
        for si in piece.match.tolist():
            matched.append(None if si < 0 else segs[si].trail_id)
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "ride_id": piece.ride_id,
                    "date": piece.date,
                    "name": piece.name,
                    "source_file": piece.source_file,
                    "piece": piece.piece,
                    "length_m": round(path_length(piece.e, piece.n, 0, len(piece.e)), 1),
                    "raw_mi": round(miles(meta["raw_m"]), 2),
                    "clipped_mi": round(miles(meta["clipped_m"]), 2),
                    "n_points": len(piece.e),
                    "time": [iso(t) for t in piece.t],
                    "speed_mps": [json_num(v, 2) for v in piece.speed],
                    "elevation_m": [json_num(v, 1) for v in piece.ele],
                    "matched_segment": matched,
                    "match_dist_m": [json_num(v, 2) for v in piece.match_dist],
                },
                "geometry": {
                    "type": "LineString",
                    "coordinates": [
                        [round(float(lon), 6), round(float(lat), 6)] for lon, lat in zip(piece.lon, piece.lat)
                    ],
                },
            }
        )
    payload = {
        "type": "FeatureCollection",
        "name": "rides_clipped",
        "description": (
            "Ride GPS tracks clipped to the Turkey Bay OHV polygon plus 100 m. "
            "Per-point time, speed_mps, elevation_m, and matched_segment (official id or null) "
            "line up with the coordinates. A null match is not a trail."
        ),
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
        "features": features,
    }
    path.write_text(json.dumps(payload, separators=(",", ":")))
    print(f"wrote {path} features={len(features)}", flush=True)


def write_usage_geo(rows, segs, path):
    features = []
    for row in rows:
        if row["n_passes"] <= 0:
            continue
        seg = segs[row["si"]]
        props = {key: row[key] for key in row if key not in ("si", "passes")}
        features.append(
            {
                "type": "Feature",
                "properties": props,
                "geometry": {"type": "LineString", "coordinates": seg.lonlat},
            }
        )
    payload = {
        "type": "FeatureCollection",
        "name": "trail_usage",
        "description": "Official segments with ride overlap. Geometry is the official line, not the GPS track.",
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
        "features": features,
    }
    path.write_text(json.dumps(payload, separators=(",", ":")))
    print(f"wrote {path} features={len(features)}", flush=True)


def write_csv(path, rows, fields):
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fields})
    print(f"wrote {path} rows={len(rows)}", flush=True)


def load_attrs():
    attrs = {}
    with (PROCESSED / "trails_attrs.csv").open(newline="") as handle:
        for row in csv.DictReader(handle):
            row["length_m"] = float(row["length_m"])
            row["width_est_m"] = float(row["width_est_m"])
            attrs[row["trail_id"]] = row
    return attrs


def summary(ride_rows, pieces, usage_rows, compare_rows, final_rows, off_features, segs):
    points = sum(len(piece.e) for piece in pieces)
    matched = sum(int((piece.match >= 0).sum()) for piece in pieces)
    dists = np.concatenate([piece.nearest_dist for piece in pieces]) if pieces else np.array([])
    ohv_rows = [row for row in usage_rows if row["kind"] == "ohv_trail"]
    used = [row for row in ohv_rows if row["n_passes"] > 0]
    top = sorted(used, key=lambda row: row["ridden_m"], reverse=True)[:12]
    by_name = defaultdict(lambda: {"ridden_m": 0.0, "passes": 0, "rides": set(), "covered_m": 0.0, "length_m": 0.0})
    for row in used:
        label = row["name"] or row["trail_number"]
        item = by_name[label]
        item["ridden_m"] += row["ridden_m"]
        item["passes"] += row["n_passes"]
        item["covered_m"] += row["covered_m"]
        item["length_m"] += row["length_m"]
        item["rides"].update(row["rides"].split(";") if row["rides"] else [])
    names = sorted(by_name.items(), key=lambda kv: kv[1]["ridden_m"], reverse=True)[:12]
    slow = [
        row
        for row in used
        if row["p10_speed_mps"] is not None and row["ridden_m"] >= 400 and row["n_points"] >= 15
    ]
    slow = sorted(slow, key=lambda row: row["p10_speed_mps"])[:8]
    roads = [row for row in usage_rows if row["kind"] != "ohv_trail" and row["n_passes"] > 0]
    roads = sorted(roads, key=lambda row: row["ridden_m"], reverse=True)[:8]
    sources = defaultdict(int)
    for row in final_rows:
        sources[row["source"]] += 1
    both = [row for row in compare_rows if row["compare"] in ("agree", "disagree") and row["width_rides_m"] != ""]
    agree = [row for row in compare_rows if row["compare"] == "agree"]
    disagree = [row for row in compare_rows if row["compare"] == "disagree"]
    off_m = sum(feat["properties"]["length_m"] for feat in off_features)
    far = [feat for feat in off_features if feat["properties"]["median_dist_m"] >= 20]
    far_m = sum(feat["properties"]["length_m"] for feat in far)
    speeds = []
    for piece in pieces:
        for si, speed in zip(piece.match.tolist(), piece.speed.tolist()):
            if si >= 0 and speed is not None and not (isinstance(speed, float) and math.isnan(speed)):
                if speed >= SPEED_MIN:
                    speeds.append(speed)
    speed_median = float(np.median(speeds)) if speeds else None
    speed_p10 = float(np.percentile(speeds, 10)) if speeds else None
    return {
        "rides": [
            {
                "date": row["date"],
                "name": row["name"],
                "file": row["file"],
                "raw_mi": round(miles(row["raw_m"]), 2),
                "clipped_mi": round(miles(row["clipped_m"]), 2),
                "raw_points": row["raw_points"],
                "clipped_points": sum(len(piece.e) for piece in row["pieces"]),
                "spikes_dropped": row["spikes_dropped"],
                "gap_breaks": row["gap_breaks"],
            }
            for row in ride_rows
        ],
        "raw_mi": round(sum(miles(row["raw_m"]) for row in ride_rows), 2),
        "clipped_mi": round(sum(miles(row["clipped_m"]) for row in ride_rows), 2),
        "match": {
            "points": points,
            "matched": matched,
            "matched_pct": round(100.0 * matched / points, 1) if points else 0,
            "nearest_p50_m": round(float(np.percentile(dists, 50)), 2) if len(dists) else None,
            "nearest_p90_m": round(float(np.percentile(dists, 90)), 2) if len(dists) else None,
            "within_10_pct": round(100.0 * float((dists <= 10).mean()), 1) if len(dists) else 0,
        },
        "usage": {
            "ohv_segments": len(ohv_rows),
            "ohv_used": len(used),
            "ohv_km": round(sum(seg.length_m for seg in segs if seg.kind == "ohv_trail") / 1000.0, 2),
            "covered_km": round(sum(row["covered_m"] for row in used) / 1000.0, 2),
            "ridden_km": round(sum(row["ridden_m"] for row in used) / 1000.0, 2),
            "top_segments": [
                {
                    "trail_id": row["trail_id"],
                    "name": row["name"],
                    "trail_number": row["trail_number"],
                    "ridden_mi": round(miles(row["ridden_m"]), 2),
                    "covered_m": row["covered_m"],
                    "length_m": row["length_m"],
                    "passes": row["n_passes"],
                    "rides": row["n_rides"],
                    "ride_dates": row["rides"],
                    "median_mph": None if row["median_speed_mps"] is None else round(row["median_speed_mps"] * 2.23694, 1),
                    "p10_mph": None if row["p10_speed_mps"] is None else round(row["p10_speed_mps"] * 2.23694, 1),
                    "slow_mph": None if row["slow_speed_mps"] is None else round(row["slow_speed_mps"] * 2.23694, 1),
                    "slow_x_m": row["slow_x_m"],
                    "slow_y_m": row["slow_y_m"],
                }
                for row in top
            ],
            "top_names": [
                {
                    "name": name,
                    "ridden_mi": round(miles(item["ridden_m"]), 2),
                    "passes": item["passes"],
                    "rides": len(item["rides"]),
                    "covered_m": round(item["covered_m"], 1),
                }
                for name, item in names
            ],
            "roads": [
                {
                    "name": row["name"] or row["trail_number"] or row["highway"],
                    "highway": row["highway"],
                    "kind": row["kind"],
                    "trail_id": row["trail_id"],
                    "ridden_mi": round(miles(row["ridden_m"]), 2),
                    "passes": row["n_passes"],
                }
                for row in roads
            ],
        },
        "speed": {
            "median_mph": None if speed_median is None else round(speed_median * 2.23694, 1),
            "p10_mph": None if speed_p10 is None else round(speed_p10 * 2.23694, 1),
            "slowest": [
                {
                    "name": row["name"],
                    "trail_number": row["trail_number"],
                    "ridden_mi": round(miles(row["ridden_m"]), 2),
                    "median_mph": round(row["median_speed_mps"] * 2.23694, 1),
                    "p10_mph": round(row["p10_speed_mps"] * 2.23694, 1),
                    "slow_mph": None if row["slow_speed_mps"] is None else round(row["slow_speed_mps"] * 2.23694, 1),
                    "slow_x_m": row["slow_x_m"],
                    "slow_y_m": row["slow_y_m"],
                    "slow_chainage_m": row["slow_chainage_m"],
                }
                for row in slow
            ],
        },
        "width": {
            "sources": dict(sources),
            "agree": len(agree),
            "disagree": len(disagree),
            "rides_only": sum(1 for row in compare_rows if row["compare"] == "rides_only"),
            "lidar_only": sum(1 for row in compare_rows if row["compare"] == "lidar_only"),
            "neither": sum(1 for row in compare_rows if row["compare"] == "neither"),
            "ride_widths": sum(1 for row in compare_rows if row["width_rides_m"] != ""),
            "median_abs_delta_m": None
            if not both
            else round(float(np.median([abs(float(row["delta_rides_minus_lidar_m"])) for row in both])), 2),
            "agree_rows": [
                {
                    "name": row["name"],
                    "lidar": row["width_lidar_m"],
                    "rides": row["width_rides_m"],
                    "delta": row["delta_rides_minus_lidar_m"],
                    "passes": row["n_passes"],
                }
                for row in sorted(agree, key=lambda row: row["length_m"], reverse=True)[:12]
            ],
            "disagree_rows": [
                {
                    "name": row["name"],
                    "lidar": row["width_lidar_m"],
                    "rides": row["width_rides_m"],
                    "delta": row["delta_rides_minus_lidar_m"],
                    "passes": row["n_passes"],
                    "overlap_m": row["overlap_m"],
                    "sep": row["pass_median_separation_m"],
                }
                for row in sorted(
                    disagree,
                    key=lambda row: abs(float(row["delta_rides_minus_lidar_m"])),
                    reverse=True,
                )[:15]
            ],
        },
        "offtrail": {
            "sections": len(off_features),
            "miles": round(miles(off_m), 2),
            "miles_median_dist_at_least_20m": round(miles(far_m), 2),
            "far_sections": len(far),
            "longest_m": round(max((feat["properties"]["length_m"] for feat in off_features), default=0), 1),
        },
    }


def main():
    boundary_gdf = gpd.read_file(PROCESSED / "turkey_bay_ohv_boundary.geojson").to_crs(EPSG)
    ohv = boundary_gdf[boundary_gdf["LABEL"] == "Turkey Bay OHV Area"]
    if len(ohv) != 1:
        raise SystemExit(f"expected one OHV polygon, found {len(ohv)}")
    boundary = ohv.geometry.iloc[0].buffer(BUFFER_M)
    print("loading official lines", flush=True)
    segs = load_network()
    attrs = load_attrs()
    missing = [seg.trail_id for seg in segs if seg.kind == "ohv_trail" and seg.trail_id not in attrs]
    extra = set(attrs) - {seg.trail_id for seg in segs if seg.kind == "ohv_trail"}
    print(f"segments {len(segs)}  ohv {sum(s.kind == 'ohv_trail' for s in segs)}  attrs {len(attrs)}", flush=True)
    if missing or extra:
        print(f"id mismatch missing {missing[:5]} extra {list(extra)[:5]}", flush=True)
        raise SystemExit("trail ids do not match trails_attrs.csv")
    watch = [
        PROCESSED / "trails_attrs.csv",
        PROCESSED / "trails_and_roads.geojson",
        PROCESSED / "trails_local.json",
        PROCESSED / "trails_local_v2.json",
        PROCESSED / "turkey_bay_ohv_boundary.geojson",
    ]
    before = {path.name: path.stat().st_mtime_ns for path in watch}
    ride_rows = []
    for path in gpx_paths():
        print(f"clip {path.name}", flush=True)
        ride_rows.append(clip_ride(path, boundary))
    ride_rows.sort(key=lambda row: row["date"])
    pieces = [piece for row in ride_rows for piece in row["pieces"]]
    print(f"pieces {len(pieces)} points {sum(len(p.e) for p in pieces)}", flush=True)
    print("map match", flush=True)
    match_pieces(pieces, segs)
    passes = collect_passes(pieces, segs)
    print(f"passes {len(passes)}", flush=True)
    usage_rows = usage_tables(passes, segs, attrs)
    compare_rows, final_rows = width_tables(usage_rows, attrs)
    off_features = offtrail_features(pieces, segs)
    stats = summary(ride_rows, pieces, usage_rows, compare_rows, final_rows, off_features, segs)

    write_rides(pieces, segs, PROCESSED / "rides_clipped.geojson", ride_rows)
    usage_fields = [
        "trail_id",
        "trail_number",
        "name",
        "kind",
        "source",
        "highway",
        "length_m",
        "rides",
        "n_rides",
        "n_passes",
        "n_points",
        "ridden_m",
        "covered_m",
        "median_speed_mps",
        "p10_speed_mps",
        "slow_chainage_m",
        "slow_speed_mps",
        "slow_x_m",
        "slow_y_m",
    ]
    write_csv(PROCESSED / "trail_usage.csv", usage_rows, usage_fields)
    write_usage_geo(usage_rows, segs, PROCESSED / "trail_usage.geojson")
    compare_fields = [
        "trail_id",
        "trail_number",
        "name",
        "length_m",
        "n_passes",
        "n_passes_overlap",
        "n_points_width",
        "overlap_m",
        "offset_p10_m",
        "offset_p90_m",
        "spread_m",
        "pass_median_separation_m",
        "gps_correction_m",
        "width_rides_m",
        "width_lidar_m",
        "width_lidar_method",
        "delta_rides_minus_lidar_m",
        "compare",
        "note",
    ]
    write_csv(PROCESSED / "trails_attrs_rides.csv", compare_rows, compare_fields)
    final_fields = [
        "trail_id",
        "trail_number",
        "name",
        "length_m",
        "width_m",
        "source",
        "width_lidar_m",
        "width_rides_m",
        "n_passes",
        "note",
    ]
    write_csv(PROCESSED / "trail_width_final.csv", final_rows, final_fields)
    off_payload = {
        "type": "FeatureCollection",
        "name": "ride_offtrail",
        "description": (
            "Reference only. Sections of the clipped rides that stay more than 10 m "
            "from every official line for 50 m or more. Not trails and not roads."
        ),
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
        "features": off_features,
    }
    off_path = PROCESSED / "ride_offtrail.geojson"
    off_path.write_text(json.dumps(off_payload, separators=(",", ":")))
    print(f"wrote {off_path} features={len(off_features)}", flush=True)
    summary_path = PROCESSED / "rides_summary.json"
    summary_path.write_text(json.dumps(stats, indent=2) + "\n")
    print(f"wrote {summary_path}", flush=True)
    after = {path.name: path.stat().st_mtime_ns for path in watch}
    if before != after:
        raise SystemExit(f"protected files changed: {before} {after}")
    sources = {row["source"] for row in final_rows}
    if not sources <= {"lidar", "rides", "both", "default"}:
        raise SystemExit(f"bad width source {sources}")
    if any(float(row["width_m"]) <= 0 for row in final_rows):
        raise SystemExit("non-positive final width")
    print(json.dumps(stats["rides"], indent=2), flush=True)
    print(
        f"raw {stats['raw_mi']} mi  clipped {stats['clipped_mi']} mi  "
        f"matched {stats['match']['matched_pct']}%  "
        f"offtrail {stats['offtrail']['miles']} mi",
        flush=True,
    )
    print(f"width sources {stats['width']['sources']}", flush=True)


if __name__ == "__main__":
    main()

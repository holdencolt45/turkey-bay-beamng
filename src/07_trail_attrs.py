"""Trail width and grade from the bare-earth DEM, for official OHV lines.

Cross-sections are taken every 10 m. A width is kept only when the centerline
sits in a flat cut with steeper ground on both sides. Other official segments
keep the 4 m guess. Grade is measured on the same DEM.
"""

import csv
import json
import sys
from pathlib import Path

import numpy as np
import rasterio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PROCESSED, SIZE

GUESS_M = 4.0
HALF_M = 16.0
STEP_M = 0.5
STATION_M = 10.0


def load_dem():
    with rasterio.open(PROCESSED / "dem_1m_utm16n.tif") as src:
        if src.width != SIZE or src.height != SIZE:
            raise SystemExit(f"unexpected DEM shape {src.width} {src.height}")
        return src.read(1).astype(np.float32)


def bilinear(dem, x, y):
    col = np.clip(np.asarray(x, dtype=np.float64), 0, SIZE - 1.001)
    row = np.clip((SIZE - 1) - np.asarray(y, dtype=np.float64), 0, SIZE - 1.001)
    c0 = np.floor(col).astype(np.int32)
    r0 = np.floor(row).astype(np.int32)
    wc = col - c0
    wr = row - r0
    return (
        dem[r0, c0] * (1 - wc) * (1 - wr)
        + dem[r0, c0 + 1] * wc * (1 - wr)
        + dem[r0 + 1, c0] * (1 - wc) * wr
        + dem[r0 + 1, c0 + 1] * wc * wr
    )


def interp(nodes, dist, ds):
    if dist <= ds[0]:
        return nodes[0]["x_m"], nodes[0]["y_m"]
    if dist >= ds[-1]:
        return nodes[-1]["x_m"], nodes[-1]["y_m"]
    i = int(np.searchsorted(ds, dist, side="right"))
    a, b = nodes[i - 1], nodes[i]
    span = b["distance_m"] - a["distance_m"]
    t = 0.0 if span == 0 else (dist - a["distance_m"]) / span
    return (
        a["x_m"] + t * (b["x_m"] - a["x_m"]),
        a["y_m"] + t * (b["y_m"] - a["y_m"]),
    )


def window_is_tread(d, z, lo, hi):
    """Flat tread containing a cut, with both shoulders steeper than the tread."""
    tread = (d >= lo) & (d <= hi)
    left = (d >= lo - 3.0) & (d < lo)
    right = (d > hi) & (d <= hi + 3.0)
    if int(tread.sum()) < 4 or int(left.sum()) < 4 or int(right.sum()) < 4:
        return False
    idx = np.flatnonzero(tread)
    i0, i1 = int(idx[0]), int(idx[-1])
    span = max(float(d[i1] - d[i0]), 1e-3)
    tread_slope = abs(float(z[i1] - z[i0])) / span
    if tread_slope > 0.06:
        return False
    tread_z = float(z[tread].mean())
    if tread_z > float(z[left].max()) + 0.15 and tread_z > float(z[right].max()) + 0.15:
        return False
    sl = abs(float(z[left][-1] - z[left][0])) / max(float(d[left][-1] - d[left][0]), 1e-3)
    sr = abs(float(z[right][-1] - z[right][0])) / max(float(d[right][-1] - d[right][0]), 1e-3)
    if min(sl, sr) < 0.12 or max(sl, sr) < 0.22:
        return False
    if max(float(z[left].max()), float(z[right].max())) - tread_z < 0.35:
        return False
    return True


def bench_width(d, z):
    """Widest bounded tread (meters) whose window contains the centerline."""
    best = None
    open_ended = False
    for width in (2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 7.0, 8.0, 10.0):
        half = width / 2.0
        limit = min(2.0, half - 0.5)
        found = False
        shift = -limit
        while shift <= limit + 1e-6:
            lo, hi = shift - half, shift + half
            if lo <= 0.0 <= hi and window_is_tread(d, z, lo, hi):
                found = True
                break
            shift += 0.5
        if width >= 9.5 and found:
            open_ended = True
        if found and width <= 8.0:
            best = width
    if open_ended:
        return None
    return best


def cross_section(dem, nodes, ds, distance):
    x0, y0 = interp(nodes, distance, ds)
    length = float(ds[-1])
    s0, s1 = max(0.0, distance - 5.0), min(length, distance + 5.0)
    xa, ya = interp(nodes, s0, ds)
    xb, yb = interp(nodes, s1, ds)
    dx, dy = xb - xa, yb - ya
    norm = (dx * dx + dy * dy) ** 0.5
    if norm < 0.3:
        return None
    px, py = -dy / norm, dx / norm
    offsets = np.arange(-HALF_M, HALF_M + 1e-6, STEP_M)
    elev = bilinear(dem, x0 + px * offsets, y0 + py * offsets)
    return offsets, elev


def profile_widths(dem, nodes):
    ds = np.array([n["distance_m"] for n in nodes], dtype=np.float64)
    length = float(ds[-1]) if len(ds) else 0.0
    if length < 8 or len(nodes) < 2:
        return length, []
    widths = []
    distance = 5.0
    while distance < length - 2:
        prof = cross_section(dem, nodes, ds, distance)
        if prof is not None:
            width = bench_width(*prof)
            if width is not None:
                widths.append(width)
        distance += STATION_M
    return length, widths


def sample_chain(dem, nodes, step):
    """Points and elevations every `step` meters, plus the end if it adds length."""
    ds = np.array([n["distance_m"] for n in nodes], dtype=np.float64)
    length = float(ds[-1]) if len(ds) else 0.0
    if length < 2 or len(nodes) < 2:
        x, y = nodes[0]["x_m"], nodes[0]["y_m"]
        z = float(bilinear(dem, [x], [y])[0])
        return length, [(0.0, x, y, z)]
    distances = list(np.arange(0.0, length, step))
    if length - distances[-1] >= 1.0:
        distances.append(length)
    else:
        distances[-1] = length
    xs, ys = [], []
    for distance in distances:
        x, y = interp(nodes, float(distance), ds)
        xs.append(x)
        ys.append(y)
    elev = bilinear(dem, xs, ys)
    return length, [
        (float(distances[i]), xs[i], ys[i], float(elev[i])) for i in range(len(distances))
    ]


def max_grade(chain):
    """Steepest absolute percent grade on steps of at least 8 m."""
    best = 0.0
    where = None
    for a, b in zip(chain, chain[1:]):
        dist = b[0] - a[0]
        if dist < 8:
            continue
        grade = abs(b[3] - a[3]) / dist * 100.0
        if grade >= best:
            best = grade
            where = a
    if where is None:
        return 0.0, None
    return best, where


def sustained_climbs(trail, chain):
    """30 m climbs whose three 10 m steps all point uphill."""
    climbs = []
    if len(chain) < 4:
        return climbs
    # Use the regular 10 m grid and ignore a short stub at the end.
    regular = [p for p in chain if abs(p[0] % 10) < 0.2 or abs(p[0] % 10 - 10) < 0.2]
    # The end point may sit on the grid. Drop a trailing point that is not 10 m on.
    cleaned = [regular[0]]
    for point in regular[1:]:
        if abs((point[0] - cleaned[-1][0]) - 10) < 0.3:
            cleaned.append(point)
    for i in range(len(cleaned) - 3):
        window = cleaned[i : i + 4]
        rise = window[-1][3] - window[0][3]
        grade = rise / 30.0 * 100.0
        steps = [
            (window[k + 1][3] - window[k][3]) / 10.0 * 100.0 for k in range(3)
        ]
        if grade < 0:
            grade = -grade
            steps = [-s for s in steps]
            start = window[-1]
        else:
            start = window[0]
        if grade < 8 or any(step < 0.4 * grade for step in steps):
            continue
        climbs.append(
            {
                "trail_id": trail["id"],
                "trail_number": trail.get("trail_number") or "",
                "name": trail.get("name") or "",
                "grade_pct": round(grade, 1),
                "length_m": 30.0,
                "gain_m": round(grade / 100.0 * 30.0, 2),
                "x_m": round(start[1], 1),
                "y_m": round(start[2], 1),
                "distance_m": round(start[0], 1),
            }
        )
    return climbs


def choose_width(length, widths):
    # Same station spacing as profile_widths: 5 m, then every 10 m.
    n_profiles = 0
    if length >= 8:
        distance = 5.0
        while distance < length - 2:
            n_profiles += 1
            distance += STATION_M
    if n_profiles == 0 or len(widths) < 3:
        return GUESS_M, "guess_4m", n_profiles
    arr = np.array(widths, dtype=np.float64)
    iqr = float(np.percentile(arr, 75) - np.percentile(arr, 25))
    share = len(widths) / n_profiles
    if iqr <= 2.5 and (share >= 0.25 or len(widths) >= 5):
        return round(float(np.median(arr)), 1), "cross_section", n_profiles
    return GUESS_M, "guess_4m", n_profiles


def pick_climbs(climbs, limit=20, separation_m=80.0):
    climbs = sorted(climbs, key=lambda c: c["grade_pct"], reverse=True)
    chosen = []
    for climb in climbs:
        close = False
        for kept in chosen:
            if kept["trail_id"] != climb["trail_id"]:
                continue
            if abs(kept["distance_m"] - climb["distance_m"]) < separation_m:
                close = True
                break
        if close:
            continue
        chosen.append(climb)
        if len(chosen) == limit:
            break
    for rank, climb in enumerate(chosen, start=1):
        climb["rank"] = rank
    return chosen


def main():
    dem = load_dem()
    payload = json.loads((PROCESSED / "trails_local.json").read_text())
    rows = []
    climbs = []
    measured_n = 0
    measured_len = 0.0
    guess_n = 0
    guess_len = 0.0
    official_len = 0.0
    for trail in payload["trails"]:
        length, chain = sample_chain(dem, trail["nodes"], STATION_M)
        grade, _where = max_grade(chain)
        trail["max_grade_pct"] = round(grade, 1)
        if trail.get("kind") == "ohv_trail":
            official_len += length
            _plen, widths = profile_widths(dem, trail["nodes"])
            width, method, n_profiles = choose_width(length, widths)
            trail["width_est_m"] = width
            trail["width_method"] = method
            if method == "cross_section":
                measured_n += 1
                measured_len += length
            else:
                guess_n += 1
                guess_len += length
            rows.append(
                {
                    "trail_id": trail["id"],
                    "trail_number": trail.get("trail_number") or "",
                    "name": trail.get("name") or "",
                    "trail_class": trail.get("trail_class") or "",
                    "length_m": round(length, 1),
                    "width_est_m": width,
                    "width_method": method,
                    "max_grade_pct": trail["max_grade_pct"],
                    "n_profiles": n_profiles,
                    "n_width_ok": len(widths),
                }
            )
            climbs.extend(sustained_climbs(trail, chain))
        else:
            trail["width_est_m"] = GUESS_M
            trail["width_method"] = "not_estimated"
    top = pick_climbs(climbs)
    payload["description"] = (
        "Trail and road nodes in local terrain meters, ready for BeamNG "
        "DecalRoad or MeshRoad. Version 2 adds width_est_m, width_method, and "
        "max_grade_pct on each line. Node positions are the pass-1 samples."
    )
    payload["width_note"] = (
        "Official OHV width is the median DEM cross-section bench where a flat "
        "tread is cut into steeper ground on both sides. width_method "
        "cross_section is that measurement. guess_4m means the cut was not "
        "visible and the pass-1 4 m guess was kept. not_estimated marks roads "
        "that this pass did not measure; those also keep 4 m."
    )
    payload["grade_note"] = (
        "max_grade_pct is the steepest absolute grade on a 10 m step of the "
        "bare-earth DEM, in percent. It is not a sustained-climb grade."
    )
    out_json = PROCESSED / "trails_local_v2.json"
    out_json.write_text(json.dumps(payload, separators=(",", ":")))
    out_csv = PROCESSED / "trails_attrs.csv"
    with out_csv.open("w", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "trail_id",
                "trail_number",
                "name",
                "trail_class",
                "length_m",
                "width_est_m",
                "width_method",
                "max_grade_pct",
                "n_profiles",
                "n_width_ok",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)
    out_climbs = PROCESSED / "steepest_climbs.csv"
    with out_climbs.open("w", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "rank",
                "trail_id",
                "trail_number",
                "name",
                "grade_pct",
                "length_m",
                "gain_m",
                "x_m",
                "y_m",
                "distance_m",
            ],
        )
        writer.writeheader()
        writer.writerows(top)
    official_n = measured_n + guess_n
    print(f"official segments {official_n}", flush=True)
    print(
        f"width measured {measured_n} ({100 * measured_n / max(official_n, 1):.1f}%) "
        f"{measured_len / 1000:.2f} km",
        flush=True,
    )
    print(
        f"width guess 4 m {guess_n} ({100 * guess_n / max(official_n, 1):.1f}%) "
        f"{guess_len / 1000:.2f} km of {official_len / 1000:.2f} km",
        flush=True,
    )
    measured_widths = [r["width_est_m"] for r in rows if r["width_method"] == "cross_section"]
    if measured_widths:
        arr = np.array(measured_widths)
        print(
            f"measured width m median {np.median(arr):.2f} "
            f"p25 {np.percentile(arr, 25):.2f} p75 {np.percentile(arr, 75):.2f} "
            f"min {arr.min():.2f} max {arr.max():.2f}",
            flush=True,
        )
    grades = np.array([r["max_grade_pct"] for r in rows], dtype=np.float64)
    print(
        f"segment max 10 m grade p50 {np.median(grades):.1f} "
        f"p90 {np.percentile(grades, 90):.1f} max {grades.max():.1f}",
        flush=True,
    )
    print(f"sustained 30 m climbs kept {len(top)} of {len(climbs)} candidates", flush=True)
    for climb in top:
        print(
            f"  #{climb['rank']} {climb['grade_pct']}% +{climb['gain_m']} m "
            f"{climb['trail_number']} {climb['name']} "
            f"xy {climb['x_m']},{climb['y_m']}",
            flush=True,
        )
    print(f"wrote {out_json}", flush=True)
    print(f"wrote {out_csv}", flush=True)
    print(f"wrote {out_climbs}", flush=True)


if __name__ == "__main__":
    main()

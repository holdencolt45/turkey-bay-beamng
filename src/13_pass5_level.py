#!/usr/bin/env python3
"""Pass 5: snap the main trail onto the lidar bench, and add three ponds.

Edits the unpacked turkey_bay level in place. Land elevation stays the pass 4
surface except for the main-trail corridor and the three pond beds. Refuses
to run if pass5.applied is already there. Restore backups/level-pass4 before
a second run.
"""

from __future__ import annotations

import json
import math
import os
import struct
import subprocess
import sys
import uuid
from pathlib import Path

from common import ROOT, beamng_level

import numpy as np
import rasterio
from PIL import Image, ImageDraw
from rasterio import features
from rasterio.transform import Affine
from scipy import ndimage
from scipy.spatial import cKDTree
from shapely.affinity import rotate as shp_rotate
from shapely.geometry import LineString, Point, Polygon, box, mapping
from shapely.ops import unary_union

LEVEL = beamng_level()
MOD = LEVEL.parent.parent
BACKUP = ROOT / "backups/level-pass4"
QA = ROOT / "qa-pass5"
SHOTS = ROOT / "shots-pass5"

SIZE = 4096
TERRAIN_POS_Z = -20.0
MAX_HEIGHT_OUT = 112.0
Z_OFFSET = 107.0
SHORE_Z = 2.42  # summer-pool scar, world z. Shore band and the lake sit below this.
BERM_BAND = 20
HALF = 2.75
BLEND = 2.0
CORRIDOR = HALF + BLEND  # 4.75 m
OLD_RESTORE_R = 3.5
CHUNK = 48
MAIN_WIDTH = 5.5
DECAL_BIAS = 0.03
MAIN_ID = "USFS-ohv_trail-158-0"
RESNAP_ROADS = ("167", "167-B", "167-E")
# Wide lots. The bench detector is meaningless there, so their decals stay.
LEAVE_ROADS = {"167-A", "167-C", "167-D1", "167-D2", "68/80-A1", "68/80-A3"}

MAT_FOREST, MAT_GRASS, MAT_DIRT, MAT_GRAVEL, MAT_ROCK, MAT_PACKED = 0, 1, 2, 3, 4, 5
MAT_SAND, MAT_MUD, MAT_ASPHALT = 6, 7, 8
MAT_SHORE, MAT_CLAY = 9, 10
NAMES = [
    "tb_forest_floor",
    "tb_grass",
    "tb_dirt",
    "tb_gravel",
    "tb_rock",
    "tb_packed_trail",
    "tb_sand",
    "tb_mud",
    "tb_asphalt",
    "tb_shore_gravel",
    "tb_clay",
]
MAP_COLOR = {
    0: (168, 102, 48),
    1: (104, 156, 58),
    2: (158, 122, 74),
    3: (148, 136, 114),
    4: (130, 126, 118),
    5: (176, 142, 86),
    6: (186, 164, 122),
    7: (92, 70, 48),
    8: (70, 70, 72),
    9: (168, 152, 122),
    10: (190, 102, 48),
}
SPAWN = (2246.679, 573.240)
WOODS = (3012.869, 1704.29)
# North-up raster: column x, row (SIZE-1-y), pixel centered on the sample.
NORTH_UP = Affine(1, 0, -0.5, 0, -1, SIZE - 0.5)


def uid() -> str:
    return str(uuid.uuid4())


def decode_world(samples: np.ndarray) -> np.ndarray:
    return samples.astype(np.float32) * np.float32(MAX_HEIGHT_OUT / 65536.0) + np.float32(TERRAIN_POS_Z)


def encode_scalar(world_z: float) -> int:
    raw = int(np.rint((world_z - TERRAIN_POS_Z) * (65536.0 / MAX_HEIGHT_OUT)))
    if raw < 0 or raw > 65535:
        raise SystemExit(f"height encode out of range {world_z}")
    return raw


def read_ter(path: Path) -> tuple[np.ndarray, np.ndarray, list[str]]:
    data = path.read_bytes()
    version = data[0]
    size = struct.unpack_from("<I", data, 1)[0]
    if version != 9 or size != SIZE:
        raise SystemExit(f"ter header version={version} size={size} path={path}")
    off = 5
    count = SIZE * SIZE
    height = np.frombuffer(data, np.uint16, count=count, offset=off).reshape(SIZE, SIZE).copy()
    off += count * 2
    layer = np.frombuffer(data, np.uint8, count=count, offset=off).reshape(SIZE, SIZE).copy()
    off += count
    nmat = struct.unpack_from("<I", data, off)[0]
    off += 4
    names = []
    for _ in range(nmat):
        n = data[off]
        off += 1
        names.append(data[off : off + n].decode("ascii"))
        off += n
    if off != len(data):
        raise SystemExit(f"ter tail {len(data) - off}")
    return height, layer, names


def write_ter(path: Path, height: np.ndarray, layer: np.ndarray, names: list[str]) -> None:
    tmp = path.with_suffix(path.suffix + ".pass5tmp")
    with tmp.open("wb") as f:
        f.write(bytes([9]))
        f.write(struct.pack("<I", SIZE))
        f.write(np.ascontiguousarray(height).tobytes())
        f.write(np.ascontiguousarray(layer).tobytes())
        f.write(struct.pack("<I", len(names)))
        for name in names:
            raw = name.encode("ascii")
            f.write(bytes([len(raw)]))
            f.write(raw)
    os.replace(tmp, path)


def load_detector():
    """The version-5 bench/trough detector. Stop before it writes diagnosis files."""
    src_path = ROOT / "reference/diag-pass5/road_snap.py"
    src = src_path.read_text()
    cut = src.index("trails = json.loads")
    ns: dict = {"__name__": "road_snap_v5"}
    exec(compile(src[:cut], str(src_path), "exec"), ns)
    return ns


def load_lines(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def write_lines(path: Path, rows: list[dict]) -> None:
    tmp = path.with_suffix(".json.pass5tmp")
    with tmp.open("w") as f:
        for row in rows:
            f.write(json.dumps(row, separators=(",", ":")) + "\n")
    os.replace(tmp, path)


def chunk_nodes(nodes: list, limit: int) -> list[list]:
    if len(nodes) <= limit:
        return [nodes]
    parts = []
    i = 0
    while i < len(nodes) - 1:
        j = min(i + limit, len(nodes))
        parts.append(nodes[i:j])
        if j >= len(nodes):
            break
        i = j - 1
    return parts


def trail_xy(trail: dict) -> np.ndarray:
    return np.array([(float(n["x_m"]), float(n["y_m"])) for n in trail["nodes"]], np.float64)


def backup_level() -> None:
    marker = BACKUP / "levels/turkey_bay/theTerrain.ter"
    applied = BACKUP / "levels/turkey_bay/pass4.applied"
    if marker.exists() and applied.exists() and not (BACKUP / "levels/turkey_bay/pass5.applied").exists():
        print(f"backup already present at {BACKUP}", flush=True)
        return
    if marker.exists() and (BACKUP / "levels/turkey_bay/pass5.applied").exists():
        raise SystemExit(f"backup {BACKUP} is already a pass 5 tree. Not overwriting it.")
    print(f"backup {MOD} -> {BACKUP}", flush=True)
    BACKUP.mkdir(parents=True, exist_ok=True)
    subprocess.check_call(["rsync", "-a", str(MOD) + "/", str(BACKUP) + "/"])
    if not marker.exists():
        raise SystemExit("backup did not land")


def smooth_steps(off: np.ndarray, pinned: np.ndarray, max_step: float = 0.95) -> np.ndarray:
    """Pull neighboring offsets together until each step is at most max_step.

    Pinned samples stay at 0 so a junction or a weak stretch is not lifted.
    """
    out = off.astype(np.float64).copy()
    out[pinned] = 0.0
    n = len(out)
    for _ in range(n):
        changed = False
        for i in range(1, n):
            a = out[i - 1]
            b = out[i]
            if b > a + max_step:
                if not pinned[i]:
                    out[i] = a + max_step
                    changed = True
                elif not pinned[i - 1]:
                    out[i - 1] = b - max_step
                    changed = True
            elif a > b + max_step:
                if not pinned[i - 1]:
                    out[i - 1] = b + max_step
                    changed = True
                elif not pinned[i]:
                    out[i] = a - max_step
                    changed = True
        if not changed:
            break
    out[pinned] = 0.0
    return out


def snap_polyline(det: dict, raw: np.ndarray, junctions: list[float] | None = None) -> dict:
    """Resample at 2 m, score the lidar bench, and follow it with a Viterbi path."""
    if len(raw) < 2:
        raise SystemExit("polyline has fewer than 2 points")
    dense = det["densify"](raw, 1.0)
    xy, s = det["resample"](dense, 2.0)
    if len(xy) < 8:
        # A spur shorter than the filter window stays on its source line.
        nrm, _tan = det["normals"](xy)
        z = np.zeros(len(xy))
        return {
            "xy": xy,
            "s": s,
            "nrm": nrm,
            "off": z,
            "new": xy.copy(),
            "score": np.zeros(len(xy)),
            "detector_off": z,
        }
    nrm, _tan = det["normals"](xy)
    sc, _gc, _gs, _can, _rr = det["score_profiles"](xy, nrm)
    offs = det["OFFS"]
    # The search runs to +/-25 m. Keep the path inside the +/-15 m cap so a
    # later clip cannot put a step through the middle of the line.
    sc = sc.copy()
    sc[:, np.abs(offs) > 15.0] = -5.0
    path = det["viterbi"](sc)
    chosen = np.clip(offs[path], -15.0, 15.0)
    score = sc[np.arange(len(xy)), path]
    med = ndimage.median_filter(chosen, 7, mode="nearest")
    # Filtered bench, before weak-run and junction blends. This is the
    # "before" offset (source line versus the lidar bench).
    filtered = np.clip(ndimage.uniform_filter1d(med, 9, mode="nearest"), -15.0, 15.0)
    off = filtered.copy()
    # A chosen score under 0.45 for more than 30 m is not a road. Stay on the
    # source line there. The ramp that follows keeps the step under 1 m.
    weak = score < 0.45
    pinned = np.zeros(len(xy), np.bool_)
    i = 0
    n = len(xy)
    while i < n:
        if not weak[i]:
            i += 1
            continue
        j = i + 1
        while j < n and weak[j]:
            j += 1
        if float(s[j - 1] - s[i]) > 30.0:
            pinned[i:j] = True
            off[i:j] = 0.0
        i = j
    # Endpoints, and every junction, blend to the source point over 20 m.
    stations = [float(s[0]), float(s[-1])]
    if junctions:
        stations.extend(float(v) for v in junctions)
    line = LineString(xy)
    for st in stations:
        st = float(np.clip(st, float(s[0]), float(s[-1])))
        dist = np.abs(s - st)
        near = dist <= 20.0
        if not np.any(near):
            continue
        factor = np.clip(dist / 20.0, 0.0, 1.0)
        off[near] *= factor[near]
        k = int(np.argmin(dist))
        pinned[k] = True
        off[k] = 0.0
    pinned[0] = True
    pinned[-1] = True
    off[0] = 0.0
    off[-1] = 0.0
    off = smooth_steps(off, pinned, 0.95)
    off = np.clip(off, -15.0, 15.0)
    new = xy + nrm * off[:, None]
    return {
        "xy": xy,
        "s": s,
        "nrm": nrm,
        "off": off,
        "new": new,
        "score": score,
        "detector_off": filtered,
    }


def junction_stations(xy: np.ndarray, s: np.ndarray, others: list[np.ndarray], reach: float = 12.0) -> list[float]:
    """Along-track stations where another trail or road meets this line."""
    if len(xy) < 2:
        return []
    line = LineString(xy)
    found = []
    for pts in others:
        if len(pts) < 2:
            continue
        other = LineString(pts)
        if line.distance(other) > reach:
            continue
        for p in (Point(pts[0]), Point(pts[-1])):
            if line.distance(p) <= reach:
                found.append(float(line.project(p)))
        hit = line.intersection(other)
        if hit.is_empty:
            continue
        if hit.geom_type == "Point":
            found.append(float(line.project(hit)))
        elif hit.geom_type == "MultiPoint":
            for g in hit.geoms:
                found.append(float(line.project(g)))
    # Map the project() distance (along the 2 m samples, which matches s) back
    # onto s. project() is meters along the resampled line, and s starts at 0.
    out = []
    for dist in found:
        if 0.0 <= dist <= float(s[-1]) + 1.0:
            out.append(float(np.clip(dist, 0.0, float(s[-1]))))
    return out


def line_qa(snapped: dict, label: str) -> dict:
    new = snapped["new"]
    off = snapped["off"]
    inside = (
        (new[:, 0] >= 0.0)
        & (new[:, 0] <= SIZE - 1)
        & (new[:, 1] >= 0.0)
        & (new[:, 1] <= SIZE - 1)
    )
    left = int((~inside).sum())
    jump = np.abs(np.diff(off)) > 1.0
    frac = float(jump.mean()) if jump.size else 0.0
    return {
        "label": label,
        "nodes": int(len(new)),
        "left_square": left,
        "jump_frac": round(frac, 5),
        "jump_nodes": int(jump.sum()),
        "ok": left == 0 and frac <= 0.02,
    }


def stretches(snapped: dict, thresh: float = 4.0) -> list[dict]:
    s = snapped["s"]
    off = snapped["off"]
    xy = snapped["xy"]
    hot = np.abs(off) >= thresh
    rows = []
    i = 0
    n = len(off)
    while i < n:
        if not hot[i]:
            i += 1
            continue
        j = i + 1
        while j < n and hot[j]:
            j += 1
        seg = np.abs(off[i:j])
        k = i + int(np.argmax(seg))
        rows.append(
            {
                "s0": round(float(s[i]), 1),
                "s1": round(float(s[j - 1]), 1),
                "max_m": round(float(off[k]), 2),
                "abs_max_m": round(float(abs(off[k])), 2),
                "x": round(float(xy[k, 0]), 1),
                "y": round(float(xy[k, 1]), 1),
            }
        )
        i = j
    return rows


def offset_stats(values: np.ndarray) -> dict:
    a = np.abs(np.asarray(values, np.float64))
    return {
        "median": round(float(np.median(a)), 2),
        "p90": round(float(np.percentile(a, 90)), 2),
        "max": round(float(a.max()), 2),
    }


def sample_profile(dem_yup: np.ndarray, origin, normal, half: float = 25.0, step: float = 0.5) -> tuple[np.ndarray, np.ndarray]:
    o = np.arange(-half, half + 1e-6, step)
    x = origin[0] + normal[0] * o
    y = origin[1] + normal[1] * o
    z = ndimage.map_coordinates(dem_yup, [y, x], order=1, mode="nearest")
    return o, z


def write_cross_sections(dem_navd: np.ndarray, live_navd: np.ndarray, snapped: dict, stretch_rows: list[dict]) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    s = snapped["s"]
    xy = snapped["xy"]
    nrm = snapped["nrm"]
    off = snapped["off"]
    stations = []
    for frac in np.linspace(0.02, 0.98, 20):
        stations.append(float(s[int(round(frac * (len(s) - 1)))]))
    for row in stretch_rows:
        stations.append(0.5 * (row["s0"] + row["s1"]))
    # Unique, stable order.
    picked = []
    for st in stations:
        if all(abs(st - prev) > 15 for prev in picked):
            picked.append(st)
    QA.mkdir(parents=True, exist_ok=True)
    per = 12
    for page, start in enumerate(range(0, len(picked), per)):
        chunk = picked[start : start + per]
        cols = 3
        rows = int(math.ceil(len(chunk) / cols))
        fig, axs = plt.subplots(rows, cols, figsize=(15, 3.2 * rows), squeeze=False)
        for ax, st in zip(axs.flat, chunk):
            i = int(np.argmin(np.abs(s - st)))
            o, zl = sample_profile(dem_navd, xy[i], nrm[i])
            _o, zv = sample_profile(live_navd, xy[i], nrm[i])
            ax.plot(o, zl, "k-", lw=1.1, label="lidar")
            ax.plot(o, zv, color="0.55", lw=0.8, ls="--", label="pass 4")
            ax.axvspan(-HALF, HALF, color="tab:red", alpha=0.15, label="old band")
            ax.axvspan(off[i] - HALF, off[i] + HALF, color="c", alpha=0.35, label="new band")
            ax.set_title(
                f"s={s[i]:.0f} m  ({xy[i, 0]:.0f}, {xy[i, 1]:.0f})  off {off[i]:+.1f} m",
                fontsize=9,
            )
            ax.set_xlabel("m across")
            ax.set_ylabel("NAVD88 m")
        for ax in axs.flat[len(chunk) :]:
            ax.axis("off")
        axs.flat[0].legend(fontsize=7, loc="best")
        fig.suptitle("Main trail cross sections: lidar, pass 4, old band, snapped band")
        fig.tight_layout()
        fig.savefig(QA / f"cross_sections_{page + 1}.png", dpi=90)
        plt.close(fig)
    print(f"cross sections {len(picked)} stations, {page + 1} sheets", flush=True)


def write_hillshade(dem_navd: np.ndarray, snapped: dict, stretch_rows: list[dict], dz: np.ndarray) -> None:
    gy, gx = np.gradient(dem_navd[::4, ::4])
    slope = np.arctan(np.hypot(gx, gy) * 2.0)
    aspect = np.arctan2(-gx, gy)
    alt = np.radians(40)
    az = np.radians(315)
    hs = np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - aspect)
    img = (255 * np.clip(0.15 + 0.85 * hs, 0, 1)).astype(np.uint8)
    # img row 0 is south because dem_navd row 0 is south. Flip to north-up for the picture.
    north = img[::-1]
    ov = Image.fromarray(north).convert("RGB").resize((2048, 2048), Image.Resampling.BOX)
    draw = ImageDraw.Draw(ov)

    def topx(pts, scale=0.5):
        return [((x) * scale, (SIZE - 1 - y) * scale) for x, y in pts]

    draw.line(topx(snapped["xy"][::2]), fill=(255, 40, 40), width=2)
    draw.line(topx(snapped["new"][::2]), fill=(0, 220, 255), width=2)
    draw.rectangle([0, 0, 900, 22], fill=(0, 0, 0))
    draw.text((8, 4), "red = source centerline    cyan = snapped bench", fill=(255, 255, 255))
    ov.save(QA / "hillshade_overlay.png")

    # Before/after crops: lidar hillshade, with the height change drawn on the after panel.
    tiles = []
    w = 180
    centers = [(2236, 690)]
    for row in stretch_rows[:8]:
        centers.append((row["x"], row["y"]))
    seen = []
    for cx, cy in centers:
        if any(math.hypot(cx - px, cy - py) < 250 for px, py in seen):
            continue
        seen.append((cx, cy))
        if len(seen) >= 6:
            break
    for cx, cy in seen:
        x0 = int(max(0, min(SIZE - w, round(cx) - w // 2)))
        y0 = int(max(0, min(SIZE - w, round(cy) - w // 2)))
        # north-up crop of the south-up hillshade
        r0 = SIZE - (y0 + w)
        base = Image.fromarray(north[r0 : r0 + w, x0 : x0 + w]).convert("RGB").resize((w * 3, w * 3), Image.Resampling.BOX)
        after = base.copy()
        sub = dz[y0 : y0 + w, x0 : x0 + w]
        tint = np.zeros((w, w, 3), np.uint8)
        cut = sub < -0.02
        fill = sub > 0.02
        tint[cut] = (40, 90, 220)
        tint[fill] = (220, 140, 40)
        tint_img = Image.fromarray(tint[::-1]).resize((w * 3, w * 3), Image.Resampling.NEAREST)
        after = Image.blend(after, tint_img, 0.45)
        d1 = ImageDraw.Draw(base)
        d2 = ImageDraw.Draw(after)

        def crop_line(pts):
            out = []
            for x, y in pts:
                if x0 - 5 <= x <= x0 + w + 5 and y0 - 5 <= y <= y0 + w + 5:
                    out.append(((x - x0) * 3, (w - 1 - (y - y0)) * 3))
                elif out:
                    break
            return out

        # Draw the full local window by clipping coordinates.
        old_pts = [((x - x0) * 3, (w - 1 - (y - y0)) * 3) for x, y in snapped["xy"] if x0 - 2 <= x <= x0 + w + 2 and y0 - 2 <= y <= y0 + w + 2]
        new_pts = [((x - x0) * 3, (w - 1 - (y - y0)) * 3) for x, y in snapped["new"] if x0 - 2 <= x <= x0 + w + 2 and y0 - 2 <= y <= y0 + w + 2]
        if len(old_pts) >= 2:
            d1.line(old_pts, fill=(255, 40, 40), width=3)
            d2.line(old_pts, fill=(255, 40, 40), width=2)
        if len(new_pts) >= 2:
            d2.line(new_pts, fill=(0, 230, 255), width=3)
        d1.rectangle([0, 0, w * 3, 18], fill=(0, 0, 0))
        d2.rectangle([0, 0, w * 3, 18], fill=(0, 0, 0))
        d1.text((4, 3), f"before ({cx:.0f},{cy:.0f})", fill=(255, 255, 255))
        d2.text((4, 3), "after  blue=cut orange=fill", fill=(255, 255, 255))
        pair = Image.new("RGB", (w * 6, w * 3), (0, 0, 0))
        pair.paste(base, (0, 0))
        pair.paste(after, (w * 3, 0))
        tiles.append(pair)
    if tiles:
        sheet = Image.new("RGB", (w * 6, w * 3 * len(tiles)), (0, 0, 0))
        for i, tile in enumerate(tiles):
            sheet.paste(tile, (0, i * w * 3))
        sheet.save(QA / "hillshade_before_after.png")
    print("hillshade overlay written", flush=True)


def query_near(tree: cKDTree, zc: np.ndarray, xs: np.ndarray, ys: np.ndarray):
    pts = np.column_stack([xs.astype(np.float64), ys.astype(np.float64)])
    dist, idx = tree.query(pts, workers=1)
    return dist.astype(np.float32), zc[idx]


def cells_along(pts: np.ndarray, radius: float) -> tuple[np.ndarray, np.ndarray, tuple[int, int, int, int]]:
    pad = int(math.ceil(radius)) + 2
    x0 = max(0, int(math.floor(pts[:, 0].min())) - pad)
    x1 = min(SIZE, int(math.ceil(pts[:, 0].max())) + pad + 1)
    y0 = max(0, int(math.floor(pts[:, 1].min())) - pad)
    y1 = min(SIZE, int(math.ceil(pts[:, 1].max())) + pad + 1)
    mask = np.zeros((y1 - y0, x1 - x0), np.bool_)
    ix = np.clip(np.rint(pts[:, 0]).astype(np.int32) - x0, 0, x1 - x0 - 1)
    iy = np.clip(np.rint(pts[:, 1]).astype(np.int32) - y0, 0, y1 - y0 - 1)
    mask[iy, ix] = True
    # A circular dilation of `radius` meters around the centerline cells.
    dist = ndimage.distance_transform_edt(~mask)
    near = dist <= radius
    ys, xs = np.nonzero(near)
    return xs.astype(np.int32) + x0, ys.astype(np.int32) + y0, (x0, x1, y0, y1)


def protected_cell(x: np.ndarray, y: np.ndarray, live: np.ndarray) -> np.ndarray:
    return (live < SHORE_Z) | (x < BERM_BAND) | (y < BERM_BAND) | (x >= SIZE - BERM_BAND) | (y >= SIZE - BERM_BAND)


def apply_tread(
    live_h: np.ndarray,
    live_z: np.ndarray,
    lidar_z: np.ndarray,
    old_xy: np.ndarray,
    new_xy: np.ndarray,
    pond_block: np.ndarray,
) -> dict:
    """Restore the old cut outside the new corridor, then cut the new tread.

    Target height is the lidar z of the nearest new-centerline sample, smoothed
    along track by 5.5 m (under the 6 m cap). Change is limited to -0.40 / +0.20 m.
    """
    step = 0.5
    new_d = densify_np(new_xy, step)
    lidar_c = ndimage.map_coordinates(lidar_z, [new_d[:, 1], new_d[:, 0]], order=1, mode="nearest")
    # 11 samples at 0.5 m is a 5.5 m box. No along-track median.
    lidar_c = ndimage.uniform_filter1d(lidar_c.astype(np.float64), 11, mode="nearest").astype(np.float32)
    old_d = densify_np(old_xy, step)
    tree_new = cKDTree(new_d)
    tree_old = cKDTree(old_d)
    xs, ys, _bbox = cells_along(np.vstack([old_d, new_d]), radius=8.0)
    live_s = live_z[ys, xs]
    lid_s = lidar_z[ys, xs]
    d_new, z_new = query_near(tree_new, lidar_c, xs, ys)
    d_old, _z_old = query_near(tree_old, lidar_c, xs, ys)
    prot = protected_cell(xs, ys, live_s) | pond_block[ys, xs]

    restore = (d_old <= OLD_RESTORE_R) & (d_new > CORRIDOR) & (live_s < lid_s - 0.01) & ~prot
    weight = np.clip(1.0 - (d_new - HALF) / BLEND, 0.0, 1.0).astype(np.float32)
    raw = (z_new - lid_s).astype(np.float32)
    capped = np.clip(raw, -0.40, 0.20)
    delta = capped * weight
    tread = (weight > 0.0) & ~prot & (np.abs(delta) >= 0.004)
    # Restore and the new corridor do not overlap: restore requires d_new > 4.75.
    reason = np.zeros(xs.shape[0], np.uint8)  # 1 restore, 2 tread
    new_world = live_s.copy()
    new_world[restore] = lid_s[restore]
    reason[restore] = 1
    new_world[tread] = lid_s[tread] + delta[tread]
    reason[tread] = 2

    changed_h = live_h.copy()
    wrote = np.zeros(xs.shape[0], np.bool_)
    for i in range(xs.shape[0]):
        if reason[i] == 0:
            continue
        code = encode_scalar(float(new_world[i]))
        if code != int(live_h[ys[i], xs[i]]):
            changed_h[ys[i], xs[i]] = code
            wrote[i] = True
    n_restore = int(((reason == 1) & wrote).sum())
    n_tread = int(((reason == 2) & wrote).sum())
    dz = np.abs(decode_world(changed_h[ys[wrote], xs[wrote]]).astype(np.float64) - live_s[wrote].astype(np.float64))
    at_cap = int((tread & (np.abs(capped) >= 0.399)).sum())
    med = float(np.median(dz)) if dz.size else 0.0
    print(
        f"tread restore={n_restore} new={n_tread} median|dz|={med:.3f} at_cap_cells={at_cap}",
        flush=True,
    )
    return {
        "height": changed_h,
        "xs": xs,
        "ys": ys,
        "reason": reason,
        "wrote": wrote,
        "restore_cells": n_restore,
        "tread_cells": n_tread,
        "median_abs_dz": round(med, 3),
        "at_cap": at_cap,
        "d_new_tree": tree_new,
        "new_dense": new_d,
        "old_dense": old_d,
    }


def densify_np(xy: np.ndarray, step: float) -> np.ndarray:
    parts = [xy[:1]]
    for a, b in zip(xy[:-1], xy[1:]):
        n = max(1, int(math.hypot(*(b - a)) / step))
        t = np.linspace(0.0, 1.0, n, endpoint=False)
        parts.append(a + (b - a) * t[:, None])
    parts.append(xy[-1:])
    return np.vstack(parts)


def rasterize_mask(geom, shape_window: tuple[int, int, int, int] | None = None) -> np.ndarray:
    """Rasterize a world polygon onto the y-up sample grid. True on covered samples."""
    if shape_window is None:
        north = features.rasterize(
            [(mapping(geom), 1)],
            out_shape=(SIZE, SIZE),
            transform=NORTH_UP,
            fill=0,
            dtype=np.uint8,
        )
        return north[::-1].astype(bool)
    x0, x1, y0, y1 = shape_window
    # North-up window: row 0 is the north edge of the window (y = y1-1).
    transform = Affine(1, 0, x0 - 0.5, 0, -1, y1 - 0.5)
    h = y1 - y0
    w = x1 - x0
    north = features.rasterize(
        [(mapping(geom), 1)],
        out_shape=(h, w),
        transform=transform,
        fill=0,
        dtype=np.uint8,
    )
    return north[::-1].astype(bool)


def pond_depth_mask(outline, lidar_z: np.ndarray, water_z: float, dmax: float) -> tuple[np.ndarray, np.ndarray, dict]:
    """Carve the bed. Returns a full-grid world-z write mask and the new z values' window."""
    minx, miny, maxx, maxy = outline.bounds
    x0 = max(0, int(math.floor(minx)) - 3)
    x1 = min(SIZE, int(math.ceil(maxx)) + 4)
    y0 = max(0, int(math.floor(miny)) - 3)
    y1 = min(SIZE, int(math.ceil(maxy)) + 4)
    inside = rasterize_mask(outline, (x0, x1, y0, y1))
    # Distance to the shore, in meters, for cells inside the outline.
    dist = ndimage.distance_transform_edt(inside).astype(np.float32)
    depth = np.minimum(dmax, np.maximum(0.15, 0.25 * dist))
    bed = np.float32(water_z) - depth
    lid = lidar_z[y0:y1, x0:x1]
    island = inside & (lid > np.float32(water_z) + np.float32(0.3))
    carve = inside & ~island
    # Normalized gaussian so the bank outside the outline does not pull the bed up.
    weight = carve.astype(np.float32)
    filled = np.where(carve, bed, 0.0).astype(np.float32)
    sm_w = ndimage.gaussian_filter(weight, 1.5, mode="nearest")
    sm_z = ndimage.gaussian_filter(filled, 1.5, mode="nearest")
    smooth = np.divide(sm_z, sm_w, out=bed.copy(), where=sm_w > 1e-4)
    smooth = np.minimum(smooth, np.float32(water_z) - np.float32(0.15))
    smooth = np.where(carve, smooth, lid)
    info = {
        "inside": int(inside.sum()),
        "island": int(island.sum()),
        "carve": int(carve.sum()),
        "max_depth": round(float((water_z - smooth[carve]).max()) if carve.any() else 0.0, 3),
        "min_depth": round(float((water_z - smooth[carve]).min()) if carve.any() else 0.0, 3),
        "window": (x0, x1, y0, y1),
    }
    return inside, island, smooth, carve, info


def rot_matrix(deg: float) -> list[float]:
    th = math.radians(deg)
    c = math.cos(th)
    s = math.sin(th)
    # Row-major. Columns are the local axes in world coordinates.
    # Local +X follows the pond long axis (cos, sin).
    return [round(c, 6), round(-s, 6), 0.0, round(s, 6), round(c, 6), 0.0, 0.0, 0.0, 1.0]


def world_from_local(lx: float, ly: float, ang: float, origin) -> tuple[float, float]:
    th = math.radians(ang)
    c, s = math.cos(th), math.sin(th)
    dx, dy = lx - origin.x, ly - origin.y
    return origin.x + c * dx - s * dy, origin.y + s * dx + c * dy


def leak_count(rect, ang: float, origin, outline, lidar_z: np.ndarray, water_z: float) -> int:
    """Cells inside the rotated box, more than 1.5 m outside the outline, below the water."""
    world = shp_rotate(rect, ang, origin=origin)
    minx, miny, maxx, maxy = world.bounds
    x0 = max(0, int(math.floor(minx)) - 1)
    x1 = min(SIZE, int(math.ceil(maxx)) + 2)
    y0 = max(0, int(math.floor(miny)) - 1)
    y1 = min(SIZE, int(math.ceil(maxy)) + 2)
    if x0 >= x1 or y0 >= y1:
        return 0
    in_box = rasterize_mask(world, (x0, x1, y0, y1))
    shore = rasterize_mask(outline.buffer(1.5), (x0, x1, y0, y1))
    z = lidar_z[y0:y1, x0:x1]
    bad = in_box & ~shore & (z < water_z - 0.02)
    return int(bad.sum())


def _chord_span(geom, x: float, y0: float, y1: float):
    hit = geom.intersection(LineString([(x, y0), (x, y1)]))
    if hit.is_empty:
        return None
    parts = list(hit.geoms) if hit.geom_type in ("MultiLineString", "GeometryCollection") else [hit]
    segs = []
    for g in parts:
        if g.geom_type == "LineString" and g.length >= 0.4:
            ys = [c[1] for c in g.coords]
            segs.append((min(ys), max(ys)))
    if not segs:
        return None
    segs.sort()
    merged = [list(segs[0])]
    for a, b in segs[1:]:
        if a <= merged[-1][1] + 1.25:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    best = max(merged, key=lambda t: t[1] - t[0])
    return float(best[0]), float(best[1])


def _block_candidates(outline, ang: float, origin, min_side: float, buf: float) -> list[dict]:
    """Axis-aligned rectangles in the rotated frame that sit inside the buffered outline."""
    local = shp_rotate(outline.buffer(buf), -ang, origin=origin)
    if local.is_empty:
        return []
    if local.geom_type == "MultiPolygon":
        local = max(local.geoms, key=lambda g: g.area)
    minx, miny, maxx, maxy = local.bounds
    xs = np.arange(minx + 0.5, maxx - 0.5, 1.0)
    spans = [_chord_span(local, float(x), miny - 2.0, maxy + 2.0) for x in xs]
    out = []
    seen = set()
    n = len(xs)
    for i in range(n):
        if spans[i] is None:
            continue
        lo, hi = spans[i]
        for j in range(i + 1, n):
            if spans[j] is None:
                break
            lo = max(lo, spans[j][0])
            hi = min(hi, spans[j][1])
            if hi - lo < min_side:
                break
            width = float(xs[j] - xs[i])
            if width < min_side:
                continue
            a, b = float(xs[i]) + 0.3, lo + 0.3
            c, d = float(xs[j]) - 0.3, hi - 0.3
            if c - a < min_side or d - b < min_side:
                continue
            key = (round(a), round(b), round(c), round(d))
            if key in seen:
                continue
            seen.add(key)
            out.append({"a": a, "b": b, "c": c, "d": d, "ang": ang})
    return out


def fit_large_blocks(outline, water_z: float, lidar_z: np.ndarray) -> list[dict]:
    """A few large WaterBlocks whose union covers the pond.

    A thin strip never fills its short side: the surface is drawn in whole cells
    of gridElementSize, and the engine default cell is several meters, so a
    7 m strip keeps only the middle. Both sides here stay at least 20 m, and
    water_block sets a half-meter cell so the drawn surface reaches the block.

    Each block stays inside the outline plus 2.3 m (the mud shore is 1.5 m).
    A cell more than 1.5 m outside the outline and below the water rejects it.
    """
    min_side = 20.0
    buf = 2.3
    mrr = outline.minimum_rotated_rectangle
    coords = list(mrr.exterior.coords)
    edges = [math.hypot(coords[i + 1][0] - coords[i][0], coords[i + 1][1] - coords[i][1]) for i in range(2)]
    k = int(np.argmax(edges))
    base = math.degrees(math.atan2(coords[k + 1][1] - coords[k][1], coords[k + 1][0] - coords[k][0]))
    origin = outline.centroid
    minx, miny, maxx, maxy = outline.bounds
    x0 = max(0, int(math.floor(minx)) - 8)
    x1 = min(SIZE, int(math.ceil(maxx)) + 9)
    y0 = max(0, int(math.floor(miny)) - 8)
    y1 = min(SIZE, int(math.ceil(maxy)) + 9)
    inside = rasterize_mask(outline, (x0, x1, y0, y1))
    ys, xs = np.nonzero(inside)
    wx = (xs + x0).astype(np.float64)
    wy = (ys + y0).astype(np.float64)
    npts = int(len(wx))
    if npts == 0:
        raise SystemExit("pond outline rasterized empty")
    pool = []
    for delta in (0, 15, -15, 30, -30, 45, -45):
        pool.extend(_block_candidates(outline, base + delta, origin, min_side, buf))
    masks = np.zeros((len(pool), npts), np.bool_)
    groups: dict[float, list[int]] = {}
    for i, cand in enumerate(pool):
        groups.setdefault(cand["ang"], []).append(i)
    for ang, idxs in groups.items():
        th = math.radians(ang)
        cth, sth = math.cos(th), math.sin(th)
        dx = wx - origin.x
        dy = wy - origin.y
        lx = origin.x + cth * dx + sth * dy
        ly = origin.y - sth * dx + cth * dy
        for i in idxs:
            cand = pool[i]
            masks[i] = (lx >= cand["a"]) & (lx <= cand["c"]) & (ly >= cand["b"]) & (ly <= cand["d"])
    covered = np.zeros(npts, np.bool_)
    used = np.zeros(len(pool), np.bool_)
    chosen = []
    while len(chosen) < 6 and len(pool) and (~used).any():
        scores = (masks & ~covered).sum(axis=1).astype(np.int32)
        scores[used] = -1
        best = int(np.argmax(scores))
        if scores[best] < 10:
            break
        cand = pool[best]
        rect = box(cand["a"], cand["b"], cand["c"], cand["d"])
        nbad = leak_count(rect, cand["ang"], origin, outline, lidar_z, water_z)
        world = shp_rotate(rect, cand["ang"], origin=origin)
        extra = float(world.difference(outline.buffer(1.5)).area)
        far = float(world.difference(outline.buffer(buf + 0.8)).area)
        if nbad or extra > 80.0 or far > 1.0:
            used[best] = True
            continue
        used[best] = True
        covered |= masks[best]
        cx, cy = world_from_local(
            0.5 * (cand["a"] + cand["c"]), 0.5 * (cand["b"] + cand["d"]), cand["ang"], origin
        )
        chosen.append(
            {
                "center": [round(cx, 2), round(cy, 2)],
                "size_xy": [round(cand["c"] - cand["a"], 2), round(cand["d"] - cand["b"], 2)],
                "rot_deg": round(cand["ang"], 2),
                "local": (cand["a"], cand["b"], cand["c"], cand["d"]),
                "ang": cand["ang"],
                "mask": masks[best].copy(),
            }
        )
        if int(covered.sum()) >= 0.93 * npts:
            break
    # Drop a block when the others still cover 90% of the outline.
    changed = True
    while changed and len(chosen) > 1:
        changed = False
        for i in range(len(chosen)):
            union = np.zeros(npts, np.bool_)
            for j, row in enumerate(chosen):
                if j != i:
                    union |= row["mask"]
            if int(union.sum()) >= 0.905 * npts:
                del chosen[i]
                changed = True
                break
    if not chosen:
        raise SystemExit("pond water fit produced no block")
    covered = np.zeros(npts, np.bool_)
    clean = []
    for row in chosen:
        a, b, c, d = row["local"]
        if min(c - a, d - b) < min_side:
            raise SystemExit(f"pond block shorter than {min_side} m")
        nbad = leak_count(box(a, b, c, d), row["ang"], origin, outline, lidar_z, water_z)
        if nbad:
            raise SystemExit(f"pond block leaks {nbad} cells")
        covered |= row["mask"]
        clean.append(
            {
                "center": row["center"],
                "size_xy": row["size_xy"],
                "rot_deg": row["rot_deg"],
            }
        )
    hit = int(covered.sum())
    print(f"pond blocks {len(clean)} cover {hit}/{npts} leaks 0", flush=True)
    if hit < 0.90 * npts:
        raise SystemExit(f"pond water covers only {hit} of {npts} outline cells")
    return clean

def water_block(name: str, center, size_xy, rot_deg: float, surface_z: float, color: list[int], fog: float) -> dict:
    """Stock WaterBlock fields.

    BeamNG's site water tool (lua/ge/extensions/editor/toolUtilities/siteWater.lua)
    places a pool with position.z at the water surface and scale.z as the depth
    below that surface. scale.x / scale.y are the full plan size. The same
    position, scale, and rotationMatrix fields are what a saved 0.40 WaterBlock
    round-trips (east_coast_usa creek blocks, jungle poolwater). fullReflect is
    false and the reflection target stays small so a pond does not cost a
    lake reflection.

    The surface is tiled in whole cells of gridElementSize, and the part of the
    block past the last full cell is not drawn. The stock site tool keeps that
    cell at or under 0.5 m so a block reaches its own edge. The engine default
    cell is several meters, which is why a narrow strip drew as a bar.
    """
    depth = 4.0
    short = min(float(size_xy[0]), float(size_xy[1]))
    cell = max(0.25, min(0.5, short * 0.2))
    return {
        "name": name,
        "class": "WaterBlock",
        "persistentId": uid(),
        "__parent": "water",
        "position": [round(center[0], 3), round(center[1], 3), round(surface_z, 3)],
        "scale": [round(size_xy[0], 3), round(size_xy[1], 3), depth],
        "rotationMatrix": rot_matrix(rot_deg),
        "baseColor": color,
        "cubemap": "BlueSkyCubemap",
        "depthGradientMax": 3.0,
        "depthGradientTex": "core/art/water/depthcolor_ramp.png",
        "foamTex": "core/art/water/foam.dds",
        "rippleTex": "core/art/water/ripple.dds",
        "overallWaveMagnitude": 0.0,
        "overallRippleMagnitude": 0.15,
        "overallFoamOpacity": 0.25,
        "foamMaxDepth": 0.3,
        "waterFogDensity": fog,
        "waterFogDensityOffset": 0.05,
        "reflectivity": 0.08,
        "specularPower": 80,
        "fullReflect": False,
        "reflectTexSize": 32,
        "reflectMaxRateMs": 80,
        "clarity": 0.06,
        "viscosity": 0.001,
        "wetDepth": 0.25,
        "wetDarkening": 0.35,
        "gridElementSize": round(cell, 3),
        "FresnelBias": 0.12,
        "fresnelPower": 6,
    }


def decal_row(name: str, nodes: list[list[float]], material: str) -> dict:
    return {
        "class": "DecalRoad",
        "name": name,
        "persistentId": uid(),
        "__parent": "roads",
        "position": nodes[0][:3],
        "improvedSpline": True,
        "smoothness": 0.2,
        "detail": 0.5,
        "material": material,
        "textureLength": 10,
        "renderPriority": 12,
        "drivability": 1.0,
        "autoLanes": False,
        "autoJunction": True,
        "overObjects": False,
        "startEndFade": [0, 0],
        "distanceFade": [1600, 400],
        "decalBias": DECAL_BIAS,
        "nodes": nodes,
    }


def nodes_from_line(z: np.ndarray, xy: np.ndarray, width: float) -> list[list[list[float]]]:
    raw = []
    for x, y in xy:
        ix = min(SIZE - 1, max(0, int(round(x))))
        iy = min(SIZE - 1, max(0, int(round(y))))
        raw.append([round(float(x), 3), round(float(y), 3), round(float(z[iy, ix]), 3), width])
    chunks = []
    for part in chunk_nodes(raw, CHUNK):
        if len(part) >= 2:
            chunks.append(part)
    return chunks


def stamp_radius(mask: np.ndarray, pts: np.ndarray, radius: float) -> None:
    r = int(math.ceil(radius))
    disk_y, disk_x = np.ogrid[-r : r + 1, -r : r + 1]
    disk = (disk_x * disk_x + disk_y * disk_y) <= radius * radius
    for x, y in pts[:: max(1, int(1.0))]:
        ix = int(round(x))
        iy = int(round(y))
        x0 = max(0, ix - r)
        y0 = max(0, iy - r)
        x1 = min(SIZE, ix + r + 1)
        y1 = min(SIZE, iy + r + 1)
        if x0 >= x1 or y0 >= y1:
            continue
        sx0 = x0 - (ix - r)
        sy0 = y0 - (iy - r)
        mask[y0:y1, x0:x1] |= disk[sy0 : sy0 + (y1 - y0), sx0 : sx0 + (x1 - x0)]


def dist_to_points(pts: np.ndarray, radius: float) -> np.ndarray:
    """Distance field, only computed near the points. Far cells stay above radius."""
    if len(pts) == 0:
        return np.full((SIZE, SIZE), 1e6, np.float32)
    x0 = max(0, int(math.floor(pts[:, 0].min())) - int(radius) - 2)
    x1 = min(SIZE, int(math.ceil(pts[:, 0].max())) + int(radius) + 3)
    y0 = max(0, int(math.floor(pts[:, 1].min())) - int(radius) - 2)
    y1 = min(SIZE, int(math.ceil(pts[:, 1].max())) + int(radius) + 3)
    sub = np.zeros((y1 - y0, x1 - x0), np.bool_)
    ix = np.clip(np.rint(pts[:, 0]).astype(np.int32), 0, SIZE - 1) - x0
    iy = np.clip(np.rint(pts[:, 1]).astype(np.int32), 0, SIZE - 1) - y0
    ok = (ix >= 0) & (iy >= 0) & (ix < x1 - x0) & (iy < y1 - y0)
    sub[iy[ok], ix[ok]] = True
    dist = ndimage.distance_transform_edt(~sub).astype(np.float32)
    full = np.full((SIZE, SIZE), 1e6, np.float32)
    full[y0:y1, x0:x1] = dist
    return full


def recode_ground(layer: np.ndarray, land: np.ndarray, canopy: np.ndarray, mask: np.ndarray) -> int:
    """Pass-4 open-ground rule: grass where the cover is open and the canopy is short, else forest floor."""
    tall = np.isfinite(canopy) & (canopy >= 3.0)
    grass = mask & (land == 2) & ~tall
    forest = mask & ~grass
    n = int(mask.sum())
    layer[forest] = MAT_FOREST
    layer[grass] = MAT_GRASS
    return n


def paint_disk_line(layer: np.ndarray, xy: np.ndarray, material: int, radius: float, block: np.ndarray) -> int:
    mask = np.zeros((SIZE, SIZE), np.bool_)
    stamp_radius(mask, densify_np(xy, 1.0), radius)
    mask &= ~block
    before = int(mask.sum())
    layer[mask] = material
    return before


def remove_trees(remove: np.ndarray) -> dict:
    removed = 0
    kept = 0
    for path in sorted((LEVEL / "forest").glob("*.forest4.json")):
        tmp = path.with_suffix(".json.pass5tmp")
        with path.open() as src, tmp.open("w") as dst:
            for line in src:
                raw = line.strip()
                if not raw:
                    continue
                row = json.loads(raw)
                pos = row.get("pos") or [0, 0, 0]
                x, y = float(pos[0]), float(pos[1])
                ix = min(SIZE - 1, max(0, int(round(x))))
                iy = min(SIZE - 1, max(0, int(round(y))))
                if 0 <= x < SIZE and 0 <= y < SIZE and remove[iy, ix]:
                    removed += 1
                    continue
                dst.write(json.dumps(row, separators=(",", ":")) + "\n")
                kept += 1
        os.replace(tmp, path)
    return {"removed": removed, "kept": kept}


def write_minimap(z: np.ndarray, layer: np.ndarray, ponds: list[dict]) -> None:
    print("minimap", flush=True)
    color = np.zeros((SIZE, SIZE, 3), np.uint8)
    for idx, rgb in MAP_COLOR.items():
        color[layer == idx] = rgb
    lake_z = 1.052
    depth = np.clip(np.float32(lake_z) - z, 0, None)
    wet = depth > 0.05
    t = np.clip(depth / 10.0, 0, 1)[wet]
    shallow = np.array([48, 118, 112], np.float32)
    deep = np.array([8, 28, 36], np.float32)
    color[wet] = np.clip(shallow * (1 - t)[:, None] + deep * t[:, None], 0, 255).astype(np.uint8)
    for pond in ponds:
        inside = pond["inside_full"]
        d = np.clip(np.float32(pond["world_z"]) - z, 0, None)
        pw = inside & (d > 0.05)
        tt = np.clip(d / 2.0, 0, 1)[pw]
        if pond["key"] == "P3":
            a = np.array([28, 40, 22], np.float32)
            b = np.array([12, 18, 10], np.float32)
        else:
            a = np.array([70, 86, 40], np.float32)
            b = np.array([28, 40, 18], np.float32)
        color[pw] = np.clip(a * (1 - tt)[:, None] + b * tt[:, None], 0, 255).astype(np.uint8)
    zs = z[::4, ::4].astype(np.float32)
    gy, gx = np.gradient(zs)
    shade = np.clip(0.90 + 0.22 * np.clip((-gx * 0.55 + -gy * 0.25) / 8.0 + 0.5, 0, 1) * 2 - 0.12, 0.82, 1.18)
    shade = np.repeat(np.repeat(shade, 4, axis=0), 4, axis=1)[:SIZE, :SIZE]
    rgb = np.clip(color.astype(np.float32) * shade[:, :, None], 0, 255).astype(np.uint8)
    rgb = rgb[::-1, :, :]
    image = Image.fromarray(rgb, "RGB").resize((2048, 2048), Image.Resampling.BOX)
    image.save(LEVEL / "minimap.jpg", quality=86)
    SHOTS.mkdir(parents=True, exist_ok=True)
    image.save(SHOTS / "pass5_minimap.jpg", quality=86)


def nearest_on(snapped: dict, x: float, y: float) -> int:
    d = (snapped["new"][:, 0] - x) ** 2 + (snapped["new"][:, 1] - y) ** 2
    return int(np.argmin(d))


def write_test_lua(z: np.ndarray, main: dict, ponds: list[dict]) -> dict:
    # s = 78 m is on the spawn bench with enough straight road ahead for a 30 m drive.
    # The point nearest (2236, 690) is the far end of that bench, where the line
    # already turns back toward the source centerline.
    i0 = int(np.argmin(np.abs(main["s"] - 78.0)))
    i1 = nearest_on(main, 3574, 1405)
    i2 = nearest_on(main, 3512, 3403)
    # The second shot is the station that still shows a real offset.
    i_b = i1 if abs(float(main["off"][i1])) >= abs(float(main["off"][i2])) else i2
    p0 = main["new"][i0]
    p1 = main["new"][i_b]
    t0 = main["new"][min(len(main["new"]) - 1, i0 + 3)] - main["new"][max(0, i0 - 3)]
    t1 = main["new"][min(len(main["new"]) - 1, i_b + 3)] - main["new"][max(0, i_b - 3)]
    n0 = float(np.hypot(*t0)) or 1.0
    n1 = float(np.hypot(*t1)) or 1.0
    t0 = t0 / n0
    t1 = t1 / n1
    # Drive guide: 200 m of the snapped line ahead of the spawn stretch.
    ahead = main["new"][i0 : min(len(main["new"]), i0 + 100)]
    guide = ",".join(f"{{{float(p[0]):.2f},{float(p[1]):.2f}}}" for p in ahead)

    def z_at(x, y, lift):
        ix = min(SIZE - 1, max(0, int(round(x))))
        iy = min(SIZE - 1, max(0, int(round(y))))
        return float(z[iy, ix]) + lift

    # A deep cell of P2, not the island. The script stored it on the pond dict.
    p2 = next(p for p in ponds if p["key"] == "P2")
    dx, dy = p2["deep_xy"]
    overview_ez = round(float(z[700, 2500]) + 520.0, 2)
    edge_z = float(z[10, 2504])
    woods_z = float(z[int(round(WOODS[1])), int(round(WOODS[0]))])
    spawn_z = float(z[int(round(SPAWN[1])), int(round(SPAWN[0]))])
    cam0 = {
        "ex": round(float(p0[0] - t0[0] * 9), 2),
        "ey": round(float(p0[1] - t0[1] * 9), 2),
        "ez": round(z_at(p0[0] - t0[0] * 9, p0[1] - t0[1] * 9, 1.7), 2),
        "lx": round(float(p0[0] + t0[0] * 22), 2),
        "ly": round(float(p0[1] + t0[1] * 22), 2),
        "lz": round(z_at(p0[0], p0[1], 0.6), 2),
    }
    top0 = {
        "ex": round(float(p0[0]), 2),
        "ey": round(float(p0[1] - 6), 2),
        "ez": round(z_at(p0[0], p0[1], 110), 2),
        "lx": round(float(p0[0]), 2),
        "ly": round(float(p0[1] + 8), 2),
        "lz": round(z_at(p0[0], p0[1], 0), 2),
    }
    cam1 = {
        "ex": round(float(p1[0] - t1[0] * 9), 2),
        "ey": round(float(p1[1] - t1[1] * 9), 2),
        "ez": round(z_at(p1[0] - t1[0] * 9, p1[1] - t1[1] * 9, 1.7), 2),
        "lx": round(float(p1[0] + t1[0] * 22), 2),
        "ly": round(float(p1[1] + t1[1] * 22), 2),
        "lz": round(z_at(p1[0], p1[1], 0.6), 2),
    }
    pond_cam = {
        "ex": 2700.0,
        "ey": 3290.0,
        "ez": round(z_at(2700, 3290, 70), 2),
        "lx": 2720.0,
        "ly": 3410.0,
        "lz": 90.0,
    }
    pond_top = {
        "ex": 2725.0,
        "ey": 3385.0,
        "ez": round(z_at(2725, 3400, 160), 2),
        "lx": 2725.0,
        "ly": 3410.0,
        "lz": 86.0,
    }
    body = f"""-- Temporary pass 5 load test. Removed after the run.
local M = {{}}
local logTag = 'pass5'
local state = 'wait_vehicle'
local acc = 0
local clock = 0
local samples = {{}}
local shot_wait = 0
local armed = false
local drive_x0, drive_y0 = nil, nil
local drive_min_y = 9999
local drive_start_y = nil
local drive_mark = false
local shot_name = nil
local guide = {{{guide}}}

local function logf(msg)
  log('I', logTag, msg)
end

local function median(list)
  if #list == 0 then return 0 end
  local copy = {{}}
  for i = 1, #list do copy[i] = list[i] end
  table.sort(copy)
  local mid = math.floor(#copy / 2) + 1
  if #copy % 2 == 0 then return (copy[mid - 1] + copy[mid]) * 0.5 end
  return copy[mid]
end

local function mean(list)
  local s = 0
  for i = 1, #list do s = s + list[i] end
  return s / math.max(1, #list)
end

local function maxv(list)
  local m = 0
  for i = 1, #list do if list[i] > m then m = list[i] end end
  return m
end

local function dump_frame(place)
  logf(string.format('FRAME place=%s samples=%d mean_ms=%.2f median_ms=%.2f max_ms=%.2f',
    place, #samples, mean(samples), median(samples), maxv(samples)))
  samples = {{}}
  acc = 0
end

local function vehicle()
  return getPlayerVehicle and getPlayerVehicle(0) or nil
end

local function log_vehicle(tag)
  local veh = vehicle()
  if not veh then
    logf('VEHICLE ' .. tag .. ' missing')
    return
  end
  local pos = veh:getPosition()
  local tz = core_terrain.getTerrainHeight(pos) or 0
  logf(string.format('VEHICLE %s x=%.2f y=%.2f z=%.2f terrain=%.2f delta=%.2f jbeam=%s',
    tag, pos.x, pos.y, pos.z, tz, pos.z - tz, tostring(veh:getJBeamFilename())))
end

local function face(ex, ey, ez, lx, ly, lz)
  commands.setFreeCamera()
  local dir = vec3(lx - ex, ly - ey, lz - ez)
  dir:normalize()
  local q = quatFromDir(dir, vec3(0, 0, 1))
  core_camera.setPosRot(0, ex, ey, ez, q.x, q.y, q.z, q.w)
end

local function put_yaw(x, y, z, dx, dy)
  local veh = vehicle()
  if not veh then return end
  local dir = vec3(dx, dy, 0)
  dir:normalize()
  local q = quatFromDir(dir, vec3(0, 0, 1))
  veh:setPosRot(x, y, z + 1.4, q.x, q.y, q.z, q.w)
  commands.setGameCamera()
end

local function put_south(x, y, z)
  local veh = vehicle()
  if not veh then return end
  veh:setPosRot(x, y, z + 1.4, 0, 0, 1, 0)
  commands.setGameCamera()
end

local function shoot(name, ex, ey, ez, lx, ly, lz)
  face(ex, ey, ez, lx, ly, lz)
  logf('SHOT ' .. name)
  screenshot.doScreenshot(nil, nil, 'screenshots/pass5_' .. name, 'jpg')
end

local function hold_park()
  local veh = vehicle()
  if not veh then return end
  veh:queueLuaCommand("input.event('throttle', 0, 2)")
  veh:queueLuaCommand("input.event('brake', 1, 2)")
  veh:queueLuaCommand("input.event('parkingbrake', 1, 2)")
  veh:queueLuaCommand("input.event('steering', 0, 2)")
end

local function ground_dump(tag)
  local veh = vehicle()
  if not veh then return end
  -- The vehicle VM cannot see `tag`, so splice the place name in here.
  local code = [=[
local materials = particles.getMaterialsParticlesTable()
local parts = {{}}
for i, wd in ipairs(wheels.wheels) do
  local m1 = materials[wd.contactMaterialID1]
  local m2 = materials[wd.contactMaterialID2]
  parts[#parts+1] = i .. '=' .. (m1 and m1.name or 'none') .. '/' .. (m2 and m2.name or 'none')
end
obj:queueGameEngineLua('log("I","pass5","GROUND __TAG__ ' .. table.concat(parts, ' ') .. '")')
]=]
  veh:queueLuaCommand((code:gsub('__TAG__', tag)))
end

local function arm_walls()
  if armed then return end
  armed = true
  local names = scenetree.findClassObjects('TSStatic') or {{}}
  local n = 0
  for _, name in ipairs(names) do
    if type(name) == 'string' and name:sub(1, 8) == 'tb_wall_' then
      local o = scenetree.findObject(name)
      if o then
        o:setField('collisionType', 0, 'Collision Mesh')
        o:setField('decalType', 0, 'Collision Mesh')
        o:setField('isRenderEnabled', 0, '0')
        n = n + 1
      end
    end
  end
  logf('WALLS armed=' .. tostring(n))
  local waters = scenetree.findClassObjects('WaterBlock') or {{}}
  logf('WATERBLOCKS ' .. tostring(#waters))
end

local function guide_target(pos)
  local best_i, best_d = 1, 1e12
  for i = 1, #guide do
    local dx = guide[i][1] - pos.x
    local dy = guide[i][2] - pos.y
    local d = dx * dx + dy * dy
    if d < best_d then best_d = d best_i = i end
  end
  local j = math.min(#guide, best_i + 3)
  return guide[j][1], guide[j][2], math.sqrt(best_d)
end

local function steer_along()
  local veh = vehicle()
  if not veh then return 0 end
  local pos = veh:getPosition()
  local tx, ty, lateral = guide_target(pos)
  local fwd = veh:getDirectionVector()
  local dx, dy = tx - pos.x, ty - pos.y
  local len = math.sqrt(dx * dx + dy * dy)
  if len < 0.2 then return lateral end
  dx, dy = dx / len, dy / len
  local dot = fwd.x * dx + fwd.y * dy
  local cross = fwd.x * dy - fwd.y * dx
  local steer = math.max(-1, math.min(1, -math.atan2(cross, dot) / 0.8))
  veh:queueLuaCommand(string.format("input.event('steering', %.3f, 2)", steer))
  veh:queueLuaCommand("input.event('parkingbrake', 0, 2)")
  veh:queueLuaCommand("input.event('brake', 0, 2)")
  veh:queueLuaCommand("input.event('throttle', 0.30, 2)")
  return lateral
end

local function onClientPreStartMission(levelPath)
  logf('prestart ' .. tostring(levelPath))
end

local function onUpdate(dtReal, dtSim, dtRaw)
  local dt = dtRaw or dtReal or 0
  if dt < 0 then dt = 0 end
  acc = acc + dt
  clock = clock + dt
  if state == 'done' then return end
  if clock > 420 then
    logf('RESULT fail timeout ' .. state)
    state = 'done'
    shutdown(1)
    return
  end
  local veh = vehicle()

  if state == 'wait_vehicle' then
    if veh then
      logf('vehicle appeared')
      arm_walls()
      hold_park()
      state = 'settle_spawn'
      acc = 0
    elseif acc > 90 then
      logf('RESULT fail no vehicle')
      state = 'done'
      shutdown(1)
    end
    return
  end

  if state == 'settle_spawn' then
    if acc > 6 then
      log_vehicle('spawn')
      state = 'sample_spawn'
      acc = 0
      samples = {{}}
    end
    return
  end

  if state == 'sample_spawn' or state == 'sample_woods' or state == 'sample_ponds' then
    samples[#samples + 1] = dt * 1000
    if acc > 4 then
      if state == 'sample_spawn' then
        dump_frame('spawn')
        put_yaw({WOODS[0]:.3f}, {WOODS[1]:.3f}, {woods_z:.2f}, 0, 1)
        hold_park()
        state = 'settle_woods'
        acc = 0
      elseif state == 'sample_woods' then
        dump_frame('woods')
        log_vehicle('woods')
        put_yaw({float(p0[0]):.2f}, {float(p0[1]):.2f}, {z_at(p0[0], p0[1], 0):.2f}, {-float(t0[0]):.4f}, {-float(t0[1]):.4f})
        hold_park()
        state = 'settle_road'
        acc = 0
      else
        dump_frame('ponds')
        log_vehicle('ponds')
        state = 'shot_ponds'
        shot_wait = 0
        shoot('ponds', {pond_cam['ex']:.2f}, {pond_cam['ey']:.2f}, {pond_cam['ez']:.2f}, {pond_cam['lx']:.2f}, {pond_cam['ly']:.2f}, {pond_cam['lz']:.2f})
      end
    end
    return
  end

  if state == 'settle_woods' then
    if acc > 5 then
      state = 'sample_woods'
      acc = 0
      samples = {{}}
    end
    return
  end

  if state == 'settle_road' then
    if acc > 5 then
      hold_park()
      ground_dump('road')
      log_vehicle('road')
      local pos = veh and veh:getPosition()
      drive_x0 = pos and pos.x or {float(p0[0]):.2f}
      drive_y0 = pos and pos.y or {float(p0[1]):.2f}
      logf(string.format('ROAD drive_start x=%.2f y=%.2f', drive_x0, drive_y0))
      if veh then
        veh:queueLuaCommand("electrics.setIgnitionLevel(3)")
        veh:queueLuaCommand("drivetrain.shiftToGear(2)")
      end
      state = 'drive_road'
      acc = 0
    end
    return
  end

  if state == 'drive_road' then
    local lateral = steer_along()
    if acc > 3 and not drive_mark then
      drive_mark = true
      log_vehicle('road_3s')
      logf(string.format('ROAD mid lateral=%.2f', lateral or -1))
    end
    if acc > 10 then
      local pos = veh and veh:getPosition()
      local moved = 0
      if pos and drive_x0 then
        moved = math.sqrt((pos.x - drive_x0) ^ 2 + (pos.y - drive_y0) ^ 2)
      end
      logf(string.format('ROAD drive_end x=%.2f y=%.2f moved=%.1f lateral=%.2f',
        pos and pos.x or 0, pos and pos.y or 0, moved, lateral or -1))
      ground_dump('road_end')
      if moved >= 30 and (lateral or 99) < 3.5 then
        logf('ROAD drive ok')
      elseif moved < 30 then
        logf('ROAD drive short')
      else
        logf('ROAD drive off')
      end
      hold_park()
      state = 'shot_road'
      shot_wait = 0
      shoot('main_road_spawn', {cam0['ex']:.2f}, {cam0['ey']:.2f}, {cam0['ez']:.2f}, {cam0['lx']:.2f}, {cam0['ly']:.2f}, {cam0['lz']:.2f})
    end
    return
  end

  if state == 'shot_road' or state == 'shot_road2' or state == 'shot_top' or state == 'shot_ponds' or state == 'shot_ponds_top' or state == 'shot_overview' then
    shot_wait = shot_wait + dt
    if shot_wait < 2.4 then return end
    if state == 'shot_road' then
      state = 'shot_road2'
      shot_wait = 0
      put_yaw({float(p1[0]):.2f}, {float(p1[1]):.2f}, {z_at(p1[0], p1[1], 0):.2f}, {-float(t1[0]):.4f}, {-float(t1[1]):.4f})
      shoot('main_road_2', {cam1['ex']:.2f}, {cam1['ey']:.2f}, {cam1['ez']:.2f}, {cam1['lx']:.2f}, {cam1['ly']:.2f}, {cam1['lz']:.2f})
    elseif state == 'shot_road2' then
      state = 'shot_top'
      shot_wait = 0
      shoot('main_road_top', {top0['ex']:.2f}, {top0['ey']:.2f}, {top0['ez']:.2f}, {top0['lx']:.2f}, {top0['ly']:.2f}, {top0['lz']:.2f})
    elseif state == 'shot_top' then
      put_yaw(2700, 3320, {z_at(2700, 3320, 0):.2f}, 0, -1)
      hold_park()
      state = 'settle_ponds'
      acc = 0
    elseif state == 'shot_ponds' then
      state = 'shot_ponds_top'
      shot_wait = 0
      shoot('ponds_top', {pond_top['ex']:.2f}, {pond_top['ey']:.2f}, {pond_top['ez']:.2f}, {pond_top['lx']:.2f}, {pond_top['ly']:.2f}, {pond_top['lz']:.2f})
    elseif state == 'shot_ponds_top' then
      state = 'ray_pond'
      acc = 0
    else
      put_south(2504, 10, {edge_z:.2f})
      state = 'settle_edge'
      acc = 0
    end
    return
  end

  if state == 'settle_ponds' then
    if acc > 4 then
      state = 'sample_ponds'
      acc = 0
      samples = {{}}
    end
    return
  end

  if state == 'ray_pond' then
    local origin = vec3({dx:.2f}, {dy:.2f}, {p2['world_z'] + 12:.2f})
    -- Stop above the bed so a hit near the water height is the surface, not the mud.
    local dest = vec3({dx:.2f}, {dy:.2f}, {p2['world_z'] - 0.4:.2f})
    local ray = castRay(origin, dest, true, true)
    if ray and ray.pt then
      logf(string.format('POND ray x=%.2f y=%.2f z=%.2f', ray.pt.x, ray.pt.y, ray.pt.z))
    else
      logf('POND ray miss')
    end
    local bed = core_terrain.getTerrainHeight(vec3({dx:.2f}, {dy:.2f}, 0)) or 0
    logf(string.format('POND bed z=%.2f water=%.2f depth=%.2f', bed, {p2['world_z']:.2f}, {p2['world_z']:.2f} - bed))
    state = 'shot_overview'
    shot_wait = 0
    shoot('overview', 2500, 700, {overview_ez:.2f}, 1600, 2100, 20)
    return
  end

  if state == 'settle_edge' then
    if acc > 2 then
      local pos = veh and veh:getPosition()
      drive_start_y = pos and pos.y or 10
      drive_min_y = drive_start_y
      logf(string.format('EDGE start x=%.2f y=%.2f z=%.2f', pos and pos.x or 0, drive_start_y, pos and pos.z or 0))
      local ray = castRay(vec3(2504, 12, {edge_z + 1.5:.2f}), vec3(2504, -2, {edge_z + 1.5:.2f}), false, false)
      if ray and ray.pt then
        logf(string.format('RAY hit x=%.2f y=%.2f z=%.2f', ray.pt.x, ray.pt.y, ray.pt.z))
      else
        logf('RAY miss')
      end
      state = 'push_edge'
      acc = 0
    end
    return
  end

  if state == 'push_edge' then
    if veh then
      veh:queueLuaCommand("input.event('parkingbrake', 0, 2)")
      veh:queueLuaCommand("input.event('brake', 0, 2)")
      veh:queueLuaCommand("input.event('throttle', 0, 2)")
      veh:queueLuaCommand("thrusters.applyVelocity(vec3(0, -7, 0), 0.25)")
      local pos = veh:getPosition()
      if pos.y < drive_min_y then drive_min_y = pos.y end
    end
    if acc > 4 then
      local pos = veh and veh:getPosition()
      logf(string.format('EDGE push_end x=%.2f y=%.2f z=%.2f min_y=%.2f',
        pos and pos.x or 0, pos and pos.y or 0, pos and pos.z or 0, drive_min_y))
      hold_park()
      state = 'hold_edge'
      acc = 0
    end
    return
  end

  if state == 'hold_edge' then
    if veh then
      local pos = veh:getPosition()
      if pos.y < drive_min_y then drive_min_y = pos.y end
      if acc > 2.5 then
        logf(string.format('EDGE end x=%.2f y=%.2f z=%.2f min_y=%.2f start_y=%.2f',
          pos.x, pos.y, pos.z, drive_min_y, drive_start_y or -1))
        local reached = (drive_start_y or 99) - drive_min_y > 3
        local held = drive_min_y > 0.9 and pos.y > 0.9
        logf((reached and held) and 'EDGE stop ok' or 'EDGE stop fail')
        logf('RESULT ok')
        state = 'done'
        shutdown(0)
      end
    end
    return
  end
end

M.onClientPreStartMission = onClientPreStartMission
M.onUpdate = onUpdate
return M
"""
    if "{tag}" in body or "__TAG__" not in body:
        raise SystemExit("test lua ground dump was not assembled")
    out = ROOT / "src/pass5_mainLevel.lua"
    out.write_text(body)
    print("wrote", out, flush=True)
    return {
        "road_xy": [round(float(p0[0]), 2), round(float(p0[1]), 2)],
        "road2_xy": [round(float(p1[0]), 2), round(float(p1[1]), 2)],
        "road2_off_m": round(float(main["off"][i_b]), 2),
        "spawn_z": round(spawn_z, 3),
        "pond_deep_xy": [round(dx, 2), round(dy, 2)],
    }


def assign_road(rows: list[dict], roads: dict[str, list[np.ndarray]]) -> dict[str, list[int]]:
    """Map each gravel decal to the nearest MVUM road, when it actually lies on that road."""
    groups = {key: [] for key in roads}
    geoms = {key: [LineString(pts) for pts in parts if len(pts) >= 2] for key, parts in roads.items()}
    for i, row in enumerate(rows):
        if not str(row.get("name", "")).startswith("tb_gravel_"):
            continue
        nodes = row.get("nodes") or []
        if len(nodes) < 2:
            continue
        cx = float(np.mean([n[0] for n in nodes]))
        cy = float(np.mean([n[1] for n in nodes]))
        pt = Point(cx, cy)
        best_key = None
        best_d = 1e9
        for key, lines in geoms.items():
            if not lines:
                continue
            d = min(g.distance(pt) for g in lines)
            if d < best_d:
                best_d = d
                best_key = key
        if best_key is None or best_d > 25.0:
            continue
        if best_key in LEAVE_ROADS:
            groups.setdefault("_leave", []).append(i)
            continue
        groups.setdefault(best_key, []).append(i)
    return groups


def other_lines(trails: list[dict], skip_numbers: set[str], skip_ids: set[str]) -> list[np.ndarray]:
    out = []
    for trail in trails:
        num = str(trail.get("trail_number") or "")
        tid = str(trail.get("id") or "")
        if num in skip_numbers or tid in skip_ids:
            continue
        if trail.get("kind") not in ("ohv_trail", "mvum_road", "osm_highway"):
            continue
        pts = trail_xy(trail)
        if len(pts) >= 2:
            out.append(pts)
    return out


def mvum_parts(trails: list[dict], number: str) -> list[np.ndarray]:
    parts = []
    for trail in trails:
        if trail.get("kind") == "mvum_road" and str(trail.get("trail_number") or "") == number:
            pts = trail_xy(trail)
            if len(pts) >= 2:
                parts.append(pts)
    return parts


def main() -> None:
    marker = LEVEL / "pass5.applied"
    if marker.exists():
        raise SystemExit(f"pass 5 already applied ({marker}). Restore backups/level-pass4 before a second run.")
    if not (LEVEL / "pass4.applied").exists():
        raise SystemExit("pass 4 marker is missing. This script edits the pass 4 level.")
    backup_level()

    print("detector", flush=True)
    det = load_detector()
    dem = det["dem"]  # NAVD88, row 0 = south
    lidar_z = dem.astype(np.float32) - np.float32(Z_OFFSET)
    print("trails", flush=True)
    trails = json.loads((ROOT / "data/processed/trails_local_v2.json").read_text())["trails"]
    main_trail = next(t for t in trails if t.get("id") == MAIN_ID)
    raw = trail_xy(main_trail)
    print(f"main nodes {len(raw)}", flush=True)
    others = other_lines(trails, {"YQMYM01"}, {MAIN_ID})
    # Junctions are measured on the resampled line, so snap once for stations.
    preview = det["resample"](det["densify"](raw, 1.0), 2.0)
    junctions = junction_stations(preview[0], preview[1], others)
    print(f"main junctions {len(junctions)}", flush=True)
    main_snap = snap_polyline(det, raw, junctions)
    qa = line_qa(main_snap, "YQMYM01")
    print("main qa", qa, flush=True)
    before = offset_stats(main_snap["detector_off"])
    # Residual is how far the built line still sits from the detector's bench.
    residual = main_snap["detector_off"] - main_snap["off"]
    # The detector offset is the raw Viterbi choice. The filtered, blended line
    # is the one we build. "After" is the remaining distance to that bench.
    after = offset_stats(residual)
    built = offset_stats(main_snap["off"])
    stretch_rows = stretches(main_snap, 4.0)
    print("offset before", before, "after", after, "applied", built, flush=True)
    print("stretches", len(stretch_rows), stretch_rows, flush=True)

    print("read ter", flush=True)
    live_h, layer, names = read_ter(LEVEL / "theTerrain.ter")
    if names != NAMES:
        raise SystemExit(f"unexpected materials {names}")
    before_counts = {names[i]: int((layer == i).sum()) for i in range(len(names))}
    live_z = decode_world(live_h)
    live_navd = live_z.astype(np.float32) + np.float32(Z_OFFSET)

    print("ponds", flush=True)
    pond_doc = json.loads((ROOT / "reference/diag-pass5/ponds.json").read_text())
    pond_block = np.zeros((SIZE, SIZE), np.bool_)
    pond_mud = np.zeros((SIZE, SIZE), np.bool_)
    pond_rows = []
    dmax = {"P1": 2.0, "P2": 2.0, "P3": 1.2}
    colors = {
        "P1": [78, 90, 38, 235],
        "P2": [78, 90, 38, 235],
        "P3": [36, 44, 22, 250],
    }
    fog = {"P1": 1.6, "P2": 1.6, "P3": 2.8}
    keys = ["P1", "P2", "P3"]
    for spec, key in zip(pond_doc, keys):
        outline = Polygon(spec["outline_grid_xy"])
        if not outline.is_valid:
            outline = outline.buffer(0)
        if outline.geom_type == "MultiPolygon":
            outline = max(outline.geoms, key=lambda geom: geom.area)
        if outline.is_empty or outline.geom_type != "Polygon":
            raise SystemExit(f"{key} outline did not rasterize as one polygon")
        water_z = float(spec["world_z"])
        inside_w, island_w, smooth, carve, info = pond_depth_mask(outline, lidar_z, water_z, dmax[key])
        x0, x1, y0, y1 = info["window"]
        strips = fit_large_blocks(outline, water_z, lidar_z)
        info.update(
            {
                "key": key,
                "name": spec["name"],
                "world_z": water_z,
                "navd88": spec["water_surface_navd88_m"],
                "area_m2": spec["area_m2"],
                "strips": len(strips),
                "dmax": dmax[key],
            }
        )
        print(key, {k: v for k, v in info.items() if k != "window"}, flush=True)
        # Deep cell for the ray test: most depth, near the centroid, not the island.
        depth = np.where(carve, water_z - smooth, -1.0)
        if key == "P2":
            cy, cx = np.unravel_index(int(np.argmax(depth)), depth.shape)
            deep_xy = (float(cx + x0), float(cy + y0))
        else:
            deep_xy = (float(spec["centroid_grid_xy"][0]), float(spec["centroid_grid_xy"][1]))
        pond_rows.append(
            {
                **{k: v for k, v in info.items() if k != "window"},
                "window": info["window"],
                "smooth": smooth,
                "carve": carve,
                "inside_w": inside_w,
                "strips_geom": strips,
                "outline": outline,
                "deep_xy": deep_xy,
                "color": colors[key],
                "fog": fog[key],
            }
        )
        full_in = np.zeros((SIZE, SIZE), np.bool_)
        full_in[y0:y1, x0:x1] = inside_w
        cx = int(round(float(spec["centroid_grid_xy"][0])))
        cy = int(round(float(spec["centroid_grid_xy"][1])))
        if not full_in[cy, cx]:
            raise SystemExit(f"{key} centroid {(cx, cy)} is outside the rasterized outline")
        pond_block |= full_in
        ring = rasterize_mask(outline.buffer(1.5))
        pond_mud |= ring
        pond_rows[-1]["inside_full"] = full_in

    # Line QA images need the tread delta. Build it in memory first.
    print("tread", flush=True)
    tread = apply_tread(live_h, live_z, lidar_z, main_snap["xy"], main_snap["new"], pond_block)
    dz_map = np.zeros((SIZE, SIZE), np.float32)
    if tread["wrote"].any():
        dz_map[tread["ys"][tread["wrote"]], tread["xs"][tread["wrote"]]] = (
            decode_world(tread["height"][tread["ys"][tread["wrote"]], tread["xs"][tread["wrote"]]])
            - live_z[tread["ys"][tread["wrote"]], tread["xs"][tread["wrote"]]]
        )
    QA.mkdir(parents=True, exist_ok=True)
    write_cross_sections(dem, live_navd, main_snap, stretch_rows)
    write_hillshade(dem, main_snap, stretch_rows, dz_map)
    if not qa["ok"]:
        raise SystemExit(f"main-trail QA failed: {qa}")

    # 167, 167-B, 167-E. Same snap, no height change.
    print("gravel roads", flush=True)
    road_snaps = {}
    for number in RESNAP_ROADS:
        parts = mvum_parts(trails, number)
        snapped_parts = []
        for part in parts:
            prev = det["resample"](det["densify"](part, 1.0), 2.0)
            if len(prev[0]) < 8:
                snapped_parts.append({"new": prev[0], "off": np.zeros(len(prev[0])), "xy": prev[0], "s": prev[1]})
                continue
            skip = {number}
            junc = junction_stations(prev[0], prev[1], other_lines(trails, skip, set()))
            sn = snap_polyline(det, part, junc)
            q = line_qa(sn, number)
            print(number, "part", q, "applied", offset_stats(sn["off"]), flush=True)
            if not q["ok"]:
                raise SystemExit(f"{number} QA failed: {q}")
            snapped_parts.append(sn)
        road_snaps[number] = snapped_parts

    # Free the detector's smoothed DEM. The raw grid stays until the ponds are carved.
    det.pop("dem_s", None)
    det.pop("chm", None)

    print("heights", flush=True)
    new_h = tread["height"]
    pond_counts = {}
    pond_abs = []
    for pond in pond_rows:
        x0, x1, y0, y1 = pond["window"]
        carve = pond["carve"]
        smooth = pond["smooth"]
        sub_h = new_h[y0:y1, x0:x1]
        sub_z = decode_world(sub_h)
        wrote = 0
        max_dz = 0.0
        ys, xs = np.nonzero(carve)
        for iy, ix in zip(ys, xs):
            code = encode_scalar(float(smooth[iy, ix]))
            old = int(sub_h[iy, ix])
            if code != old:
                sub_h[iy, ix] = code
                wrote += 1
                dz = abs(float(decode_world(np.array([code], np.uint16))[0]) - float(sub_z[iy, ix]))
                if dz > max_dz:
                    max_dz = dz
                pond_abs.append(dz)
        new_h[y0:y1, x0:x1] = sub_h
        # A pond cell is not also counted as tread.
        pond_counts[pond["key"]] = {"cells": wrote, "max_abs_dz": round(max_dz, 3), **{k: pond[k] for k in ("area_m2", "world_z", "navd88", "strips", "max_depth", "min_depth", "island", "inside")}}
        print("pond write", pond["key"], pond_counts[pond["key"]], flush=True)

    # Cells the road wrote that a pond later overwrote are pond cells only.
    road_restore = tread["restore_cells"]
    road_tread = tread["tread_cells"]
    overlap = 0
    if tread["wrote"].any():
        ys = tread["ys"][tread["wrote"]]
        xs = tread["xs"][tread["wrote"]]
        reasons = tread["reason"][tread["wrote"]]
        over = pond_block[ys, xs]
        overlap = int(over.sum())
        road_restore -= int(((reasons == 1) & over).sum())
        road_tread -= int(((reasons == 2) & over).sum())

    new_z = decode_world(new_h)
    # Anything outside the two allowed edits must match pass 4 exactly.
    changed = new_h != live_h
    road_touch = np.zeros((SIZE, SIZE), np.bool_)
    if tread["wrote"].any():
        road_touch[tread["ys"][tread["wrote"]], tread["xs"][tread["wrote"]]] = True
    unexpected = changed & ~road_touch & ~pond_block
    if int(unexpected.sum()):
        raise SystemExit(f"height changed outside the trail corridor and the ponds: {int(unexpected.sum())} cells")
    # Bit-exact on the complement, which is stronger than the 1 mm check.
    same = ~changed
    if not np.array_equal(new_h[same], live_h[same]):
        raise SystemExit("unchanged samples were rewritten")
    dz_all = np.abs(new_z[changed].astype(np.float64) - live_z[changed].astype(np.float64))
    max_dz = float(dz_all.max()) if dz_all.size else 0.0
    print(
        f"changed restore={road_restore} tread={road_tread} ponds={int((changed & pond_block).sum())} "
        f"overlap_dropped={overlap} max|dz|={max_dz:.3f}",
        flush=True,
    )

    print("paint", flush=True)
    land = rasterio.open(ROOT / "data/processed/landcover.tif")
    land_a = np.ascontiguousarray(land.read(1)[::-1])
    land.close()
    canopy_ds = rasterio.open(ROOT / "data/processed/canopy_height_1m.tif")
    canopy = np.ascontiguousarray(canopy_ds.read(1)[::-1]).astype(np.float32)
    canopy_ds.close()

    shore_block = new_z < SHORE_Z
    asphalt = layer == MAT_ASPHALT
    paint_block = shore_block | asphalt | pond_block

    def trail_distance(skip_numbers: set[str]) -> np.ndarray:
        chunks = []
        for trail in trails:
            num = str(trail.get("trail_number") or "")
            if num in skip_numbers or trail.get("id") == MAIN_ID:
                continue
            if trail.get("kind") not in ("ohv_trail", "mvum_road"):
                continue
            pts = trail_xy(trail)
            if len(pts) >= 2:
                chunks.append(densify_np(pts, 2.0))
        cat = np.vstack(chunks) if chunks else np.zeros((0, 2))
        print(f"trail distance skip={sorted(skip_numbers)} points={len(cat)}", flush=True)
        return dist_to_points(cat, 4.0)

    other_dist = trail_distance({"YQMYM01"})
    old_dist = dist_to_points(densify_np(main_snap["xy"], 1.0), 6.0)
    new_dist = dist_to_points(densify_np(main_snap["new"], 1.0), 6.0)
    # Old packed paint outside the new corridor (tread plus blend), unless another trail owns it.
    old_packed = (layer == MAT_PACKED) & (old_dist <= OLD_RESTORE_R) & (new_dist > CORRIDOR) & (other_dist > 3.0) & ~shore_block
    recoded = recode_ground(layer, land_a, canopy, old_packed)
    print(f"recode packed {recoded}", flush=True)
    gravel_cells = paint_disk_line(layer, main_snap["new"], MAT_GRAVEL, HALF, paint_block)
    print(f"main gravel paint cells {gravel_cells}", flush=True)

    # Move 167 gravel paint onto the snapped line. Do not touch the lot roads.
    roads_path = LEVEL / "main/MissionGroup/roads/items.level.json"
    road_rows = load_lines(roads_path)
    mvum = {}
    for number in list(RESNAP_ROADS) + sorted(LEAVE_ROADS) + ["167-D", "343", "413", "68/80-A", "68/80-B", "68/80-B1"]:
        parts = mvum_parts(trails, number)
        if parts:
            mvum[number] = parts
    groups = assign_road(road_rows, mvum)
    leave_pts = []
    for idx in groups.get("_leave", []):
        nodes = road_rows[idx].get("nodes") or []
        if len(nodes) >= 2:
            leave_pts.append(np.array([(float(n[0]), float(n[1])) for n in nodes], np.float64))
    if leave_pts:
        leave_dist = dist_to_points(np.vstack([densify_np(p, 1.0) for p in leave_pts]), 12.0)
    else:
        leave_dist = np.full((SIZE, SIZE), 1e6, np.float32)
    for number in RESNAP_ROADS:
        print(f"decals on {number}: {len(groups.get(number, []))}", flush=True)
        old_line_pts = []
        for idx in groups.get(number, []):
            nodes = road_rows[idx].get("nodes") or []
            if len(nodes) >= 2:
                old_line_pts.append(np.array([(n[0], n[1]) for n in nodes], np.float64))
        if old_line_pts:
            old_cat = np.vstack([densify_np(p, 1.0) for p in old_line_pts])
            d_old_road = dist_to_points(old_cat, 6.0)
        else:
            d_old_road = np.full((SIZE, SIZE), 1e6, np.float32)
        new_parts = [sn["new"] for sn in road_snaps[number]]
        new_cat = np.vstack([densify_np(p, 1.0) for p in new_parts]) if new_parts else np.zeros((0, 2))
        d_new_road = dist_to_points(new_cat, 6.0) if len(new_cat) else np.full((SIZE, SIZE), 1e6, np.float32)
        # Other roads and trails, excluding this road's own line, protect junctions and lots.
        foreign = trail_distance({number})
        keep = (foreign <= 3.0) | (leave_dist <= 10.0)
        drop = (layer == MAT_GRAVEL) & (d_old_road <= 4.5) & (d_new_road > CORRIDOR) & ~keep & ~shore_block & ~asphalt
        n_drop = recode_ground(layer, land_a, canopy, drop)
        n_paint = 0
        for part in new_parts:
            n_paint += paint_disk_line(layer, part, MAT_GRAVEL, HALF, paint_block)
        print(f"{number} recode {n_drop} paint {n_paint}", flush=True)

    # Mud on the pond and 1.5 m of shore, except the grass berms.
    grass = layer == MAT_GRASS
    mud = pond_mud & ~grass & ~shore_block
    layer[mud] = MAT_MUD
    print(f"pond mud {int(mud.sum())} grass kept in ring {int((pond_mud & grass).sum())}", flush=True)

    after_counts = {names[i]: int((layer == i).sum()) for i in range(len(names))}
    print("layers", after_counts, flush=True)

    print("decals", flush=True)
    drop_idx = set()
    # Main-trail OHV decals: every node within 1 m of the source line.
    main_line = LineString(main_snap["xy"])
    removed_ohv = 0
    for i, row in enumerate(road_rows):
        name = str(row.get("name", ""))
        if not name.startswith("tb_ohv"):
            continue
        nodes = row.get("nodes") or []
        if len(nodes) < 2:
            continue
        if all(main_line.distance(Point(float(n[0]), float(n[1]))) <= 1.0 for n in nodes):
            drop_idx.add(i)
            removed_ohv += 1
    for number in RESNAP_ROADS:
        for idx in groups.get(number, []):
            drop_idx.add(idx)
    kept = [row for i, row in enumerate(road_rows) if i not in drop_idx]
    new_rows = []
    final_z = new_z
    n_main = 0
    for part in nodes_from_line(final_z, main_snap["new"], MAIN_WIDTH):
        n_main += 1
        new_rows.append(decal_row(f"tb_main_{n_main:05d}", part, "tb_gravel_road"))
    n_road = 0
    for number in RESNAP_ROADS:
        tag = number.replace("/", "").replace("-", "").lower()
        for sn in road_snaps[number]:
            for part in nodes_from_line(final_z, sn["new"], MAIN_WIDTH):
                n_road += 1
                new_rows.append(decal_row(f"tb_gravel_{tag}_{n_road:05d}", part, "tb_gravel_road"))
    names_used = {row.get("name") for row in kept}
    for row in new_rows:
        if row["name"] in names_used:
            raise SystemExit(f"decal name collision {row['name']}")
        names_used.add(row["name"])
    write_lines(roads_path, kept + new_rows)
    print(f"removed ohv {removed_ohv} removed gravel {sum(len(groups.get(n, [])) for n in RESNAP_ROADS)} added {len(new_rows)}", flush=True)

    print("trees", flush=True)
    tree_mask = np.zeros((SIZE, SIZE), np.bool_)
    # The new corridor is the tread plus its blend. Clear one more meter.
    stamp_radius(tree_mask, densify_np(main_snap["new"], 1.0), CORRIDOR + 1.0)
    tree_mask |= pond_block
    trees = remove_trees(tree_mask)
    print("trees", trees, flush=True)

    print("water blocks", flush=True)
    water_path = LEVEL / "main/MissionGroup/water/items.level.json"
    water_rows = load_lines(water_path)
    water_rows = [row for row in water_rows if not str(row.get("name", "")).startswith("tb_pond_")]
    blocks = 0
    for pond in pond_rows:
        for i, strip in enumerate(pond["strips_geom"], start=1):
            blocks += 1
            water_rows.append(
                water_block(
                    f"tb_pond_{pond['key'].lower()}_{i:02d}",
                    strip["center"],
                    strip["size_xy"],
                    strip["rot_deg"],
                    pond["world_z"],
                    pond["color"],
                    pond["fog"],
                )
            )
    write_lines(water_path, water_rows)
    print(f"water blocks {blocks}", flush=True)

    write_minimap(new_z, layer, pond_rows)

    print("write ter", flush=True)
    write_ter(LEVEL / "theTerrain.ter", new_h, layer, names)
    check_h, check_l, check_names = read_ter(LEVEL / "theTerrain.ter")
    if check_names != names or not np.array_equal(check_h, new_h) or not np.array_equal(check_l, layer):
        raise SystemExit("ter readback mismatch")
    del check_h, check_l

    note_path = LEVEL / "theTerrain.terrain.json"
    doc = json.loads(note_path.read_text())
    doc["note"] = (
        "World height zero is 107 m NAVD88. "
        f"The terrain object sits at z={TERRAIN_POS_Z:.0f} and maxHeight is {MAX_HEIGHT_OUT:.0f}. "
        "Pass 5 keeps the pass 4 land height except the main-trail corridor and three pond beds. "
        "The main trail follows the lidar bench. Pond water is a few large WaterBlocks per pond."
    )
    note_path.write_text(json.dumps(doc, indent=2) + "\n")

    test_info = write_test_lua(new_z, main_snap, pond_rows)
    stats = {
        "offset_before": before,
        "offset_after": after,
        "offset_applied": built,
        "stretches_over_4m": stretch_rows,
        "qa": qa,
        "cells": {
            "tread_restore": road_restore,
            "new_tread": road_tread,
            "pond_beds": int((changed & pond_block).sum()),
            "max_abs_dz": round(max_dz, 3),
            "median_tread_abs_dz": tread["median_abs_dz"],
            "tread_at_cap": tread["at_cap"],
        },
        "layers_before": before_counts,
        "layers_after": after_counts,
        "packed_recode": recoded,
        "ponds": pond_counts,
        "trees": trees,
        "decals": {
            "ohv_removed": removed_ohv,
            "main_added": n_main,
            "gravel_added": n_road,
        },
        "water_blocks": blocks,
        "test": test_info,
    }
    (ROOT / "src/pass5_build_stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    (QA / "snap_stats.json").write_text(json.dumps({"qa": qa, "before": before, "after": after, "applied": built, "stretches": stretch_rows}, indent=2) + "\n")
    marker.write_text("pass5\n")
    print("done", flush=True)


if __name__ == "__main__":
    main()

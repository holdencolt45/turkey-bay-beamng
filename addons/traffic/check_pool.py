#!/usr/bin/env python3
"""Offline check of the Turkey Bay off-road traffic pool.

Reads stock vehicle zips with `unzip -p` (read-only) and installed mods.
The pass rule matches addons/traffic/lua/ge/extensions/turkeyBay/traffic.lua.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

HOME = Path.home()
GAME = HOME / ".local/share/Steam/steamapps/common/BeamNG.drive"
USER = (
    HOME
    / ".local/share/Steam/steamapps/compatdata/284160/pfx/drive_c/users/steamuser"
    / "AppData/Local/BeamNG/BeamNG.drive/current"
)

OFF_BODY = {
    "atv", "buggy", "utv", "off-road", "offroad",
    "side-by-side", "sxs", "crawler", "rock crawler",
}
TOUGH_BODY = {"suv", "pickup"}
DRIVE_4X = {"4WD", "AWD", "4X4", "6X6", "8X8", "6WD"}
# Body styles that must not enter the civilian traffic pool.
FORBIDDEN_BODY = {
    "sedan", "coupe", "sports car", "sport", "sports", "sportscar",
    "supercar", "super car", "hatchback",
}


def strip_jsonc(text: str) -> str:
    """Drop // and /* */ comments that BeamNG's reader allows, outside strings."""
    out = []
    i = 0
    n = len(text)
    in_str = False
    esc = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i = min(n, i + 2)
            continue
        out.append(c)
        i += 1
    return "".join(out)


def parse_info(text: str, label: str) -> dict | None:
    raw = text.lstrip("\ufeff")
    cleaned = strip_jsonc(raw)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        # A few mod files leave a trailing comma.
        try:
            data = json.loads(_strip_trailing_commas(cleaned))
        except json.JSONDecodeError as exc:
            print(f"PARSE FAIL {label}: {exc}")
            return None
    if not isinstance(data, dict):
        print(f"PARSE FAIL {label}: not an object")
        return None
    return data


def _strip_trailing_commas(text: str) -> str:
    out = []
    i = 0
    n = len(text)
    in_str = False
    esc = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        if c == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in "}]":
                i += 1
                continue
        out.append(c)
        i += 1
    return "".join(out)


def unzip_names(zip_path: Path) -> list[str]:
    proc = subprocess.run(
        ["unzip", "-Z1", str(zip_path)],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        proc = subprocess.run(
            ["unzip", "-l", str(zip_path)],
            check=False,
            capture_output=True,
            text=True,
        )
        names = []
        for line in proc.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[0].isdigit():
                names.append(parts[-1])
        return names
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def unzip_text(zip_path: Path, member: str) -> str | None:
    proc = subprocess.run(
        ["unzip", "-p", str(zip_path), member],
        check=False,
        capture_output=True,
    )
    if proc.returncode != 0:
        print(f"UNZIP FAIL {zip_path.name} {member}: {proc.stderr.decode(errors='replace')[:200]}")
        return None
    return proc.stdout.decode("utf-8", errors="replace")


def lc(value) -> str:
    return value.lower() if isinstance(value, str) else ""


def is_police(key: str, cfg: dict) -> bool:
    k = lc(key)
    return (
        lc(cfg.get("Config Type")) == "police"
        or "police" in k
        or "sheriff" in k
        or "ranger" in k
    )


def is_offroad(model: dict, cfg: dict) -> bool:
    # Config field first, model info.json as fallback. Score stays config-only, matching the Lua.
    type_name = lc(cfg.get("Type") or model.get("Type"))
    if type_name not in ("car", "truck"):
        return False
    body = lc(cfg.get("Body Style") or model.get("Body Style"))
    drive = str(cfg.get("Drivetrain") or model.get("Drivetrain") or "").upper()
    score = cfg.get("Off-Road Score")
    try:
        score_n = float(score) if score is not None and score != "" else None
    except (TypeError, ValueError):
        score_n = None
    if body in OFF_BODY:
        return True
    if score_n is not None and score_n >= 50:
        return True
    if drive in DRIVE_4X and body in TOUGH_BODY:
        return True
    return False


def config_key_from_name(name: str) -> str | None:
    # vehicles/<model>/info_<config>.json
    base = name.rsplit("/", 1)[-1]
    if not base.startswith("info_") or not base.endswith(".json"):
        return None
    return base[len("info_") : -len(".json")]


def model_key_from_name(name: str) -> str | None:
    parts = name.split("/")
    if len(parts) >= 3 and parts[0] == "vehicles" and parts[-1].startswith("info"):
        return parts[1]
    return None


class Source:
    def __init__(self, label: str, zip_path: Path | None, root: Path | None):
        self.label = label
        self.zip_path = zip_path
        self.root = root

    def read(self, member: str) -> str | None:
        if self.zip_path is not None:
            return unzip_text(self.zip_path, member)
        path = self.root / member
        if not path.is_file():
            return None
        return path.read_text(encoding="utf-8", errors="replace")

    def names(self) -> list[str]:
        if self.zip_path is not None:
            return unzip_names(self.zip_path)
        names = []
        for dirpath, _dirs, files in os.walk(self.root):
            for fn in files:
                full = Path(dirpath) / fn
                names.append(str(full.relative_to(self.root)).replace(os.sep, "/"))
        return names


def load_models_ordered(source: Source) -> dict[str, dict]:
    """Like load_models, but embedded configs win over info_*.json, matching core_vehicles.getModel."""
    names = [n for n in source.names() if n.startswith("vehicles/") and n.endswith(".json") and "/info" in n]
    info_files = []
    config_files = []
    for name in names:
        if name.endswith("/info.json"):
            info_files.append(name)
        elif config_key_from_name(name):
            config_files.append(name)
    models: dict[str, dict] = {}
    embedded_models = set()
    for name in info_files:
        model_key = model_key_from_name(name)
        if not model_key:
            continue
        text = source.read(name)
        if text is None:
            continue
        data = parse_info(text, f"{source.label}:{name}")
        if data is None:
            continue
        configs = {}
        embedded = data.get("configs")
        if isinstance(embedded, dict) and embedded:
            embedded_models.add(model_key)
            for key, cfg in embedded.items():
                if isinstance(cfg, dict):
                    configs[str(key)] = cfg
            data = dict(data)
            data.pop("configs", None)
        models[model_key] = {"model": data, "configs": configs}
    for name in config_files:
        model_key = model_key_from_name(name)
        key = config_key_from_name(name)
        if not model_key or not key or model_key in embedded_models:
            continue
        text = source.read(name)
        if text is None:
            continue
        data = parse_info(text, f"{source.label}:{name}")
        if data is None:
            continue
        slot = models.setdefault(model_key, {"model": {}, "configs": {}})
        slot["configs"][key] = data
    return models


def iter_sources() -> list[Source]:
    sources = []
    vehicle_dir = GAME / "content" / "vehicles"
    if vehicle_dir.is_dir():
        for zip_path in sorted(vehicle_dir.glob("*.zip")):
            sources.append(Source(f"stock:{zip_path.name}", zip_path, None))
    mods = USER / "mods"
    if mods.is_dir():
        for zip_path in sorted(mods.glob("*.zip")):
            sources.append(Source(f"mod:{zip_path.name}", zip_path, None))
        unpacked = mods / "unpacked"
        if unpacked.is_dir():
            for child in sorted(unpacked.iterdir()):
                if (child / "vehicles").is_dir():
                    sources.append(Source(f"unpacked:{child.name}", None, child))
    return sources


def main() -> int:
    merged: dict[str, dict] = {}
    for source in iter_sources():
        found = load_models_ordered(source)
        if not found:
            continue
        print(f"SOURCE {source.label}: {len(found)} models")
        for key, slot in found.items():
            # Mods override stock of the same model key.
            merged[key] = slot

    rows = []
    car_truck = 0
    for model_key, slot in sorted(merged.items()):
        model = slot["model"]
        configs = slot["configs"] or {model_key: {}}
        for cfg_key, cfg in sorted(configs.items()):
            type_name = lc(cfg.get("Type") or model.get("Type"))
            if type_name in ("car", "truck"):
                car_truck += 1
            off = is_offroad(model, cfg)
            police = is_police(cfg_key, cfg)
            body = lc(cfg.get("Body Style") or model.get("Body Style"))
            drive = str(cfg.get("Drivetrain") or model.get("Drivetrain") or "").upper()
            score = cfg.get("Off-Road Score")
            rows.append({
                "model": model_key,
                "config": cfg_key,
                "off": off,
                "police": police,
                "body": body,
                "drive": drive,
                "score": score,
                "type": type_name,
            })

    traffic = [r for r in rows if r["off"] and not r["police"]]
    police = [r for r in rows if r["off"] and r["police"]]
    by_model = Counter(r["model"] for r in traffic)

    print(f"CAR_TRUCK {car_truck}")
    print(f"TRAFFIC_POOL {len(traffic)}")
    print(f"POLICE_POOL {len(police)}")
    print("BY_MODEL")
    for model, count in by_model.most_common():
        print(f"  {model} {count}")
    print("TRAFFIC_EXAMPLES")
    for r in traffic[:40]:
        print(f"  {r['model']}/{r['config']} body={r['body'] or '-'} drive={r['drive'] or '-'} score={r['score']}")
    if len(traffic) > 40:
        print(f"  ... {len(traffic) - 40} more")
    print("POLICE_EXAMPLES")
    for r in police:
        print(f"  {r['model']}/{r['config']} body={r['body'] or '-'} drive={r['drive'] or '-'} score={r['score']}")

    forbidden = [r for r in traffic if r["body"] in FORBIDDEN_BODY]
    print(f"FORBIDDEN {len(forbidden)}")
    for r in forbidden:
        print(f"  FORBIDDEN {r['model']}/{r['config']} body={r['body']}")

    t4 = [r for r in rows if r["model"] == "t4runnr"]
    t4_civil = [r for r in t4 if not r["police"]]
    t4_miss = [r for r in t4_civil if not r["off"]]
    print(f"T4RUNNER configs={len(t4)} non_police={len(t4_civil)} non_police_pass={len(t4_civil) - len(t4_miss)}")
    for r in t4:
        flag = "police" if r["police"] else "traffic"
        print(f"  t4runnr/{r['config']} {flag} off={r['off']} body={r['body'] or '-'} drive={r['drive'] or '-'} score={r['score']}")

    failed = False
    if not t4:
        print("CHECK fail: T4Runner model t4runnr was not read")
        failed = True
    if t4_miss:
        print(f"CHECK fail: {len(t4_miss)} non-police T4Runner configs did not pass")
        failed = True
    if forbidden:
        print("CHECK fail: sedan/coupe/sports/hatchback configs passed")
        failed = True
    if not traffic:
        print("CHECK fail: traffic pool is empty")
        failed = True
    if not failed:
        print("CHECK ok")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())

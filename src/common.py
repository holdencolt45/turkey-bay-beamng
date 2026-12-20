"""Shared terrain grid for the Turkey Bay OHV prep."""

import os
from pathlib import Path

from affine import Affine

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
TERRAIN = ROOT / "terrain"

# NAD83 / UTM zone 16N. Official LBL GIS and the MVUM use this CRS.
EPSG = 26916

# Southwest heightmap sample. 4096 samples at 1 m span 4095 m to the
# northeast sample. The nominal import square is 4096 m (size * squareSize).
ORIGIN_E = 400793.0
ORIGIN_N = 4066575.0
SIZE = 4096
SQUARE_SIZE_M = 1.0
NOMINAL_SIDE_M = SIZE * SQUARE_SIZE_M

# US survey foot, the horizontal and vertical unit of the KyFromAbove DEMs.
US_SURVEY_FOOT_M = 0.304800609601219

# Pixel centers sit on the BeamNG samples. Row 0 is north.
TRANSFORM = Affine(
    SQUARE_SIZE_M,
    0.0,
    ORIGIN_E - 0.5 * SQUARE_SIZE_M,
    0.0,
    -SQUARE_SIZE_M,
    ORIGIN_N + (SIZE - 1) * SQUARE_SIZE_M + 0.5 * SQUARE_SIZE_M,
)


def local_xy(easting, northing):
    """Meters from the southwest sample, x east and y north."""
    return easting - ORIGIN_E, northing - ORIGIN_N


def env_path(name, default):
    """Path from an environment variable, or default when it is unset."""
    value = os.environ.get(name)
    return Path(value).expanduser() if value else default


def beamng_game():
    """BeamNG.drive install. Override with BEAMNG_GAME."""
    return env_path(
        "BEAMNG_GAME",
        Path.home() / ".local/share/Steam/steamapps/common/BeamNG.drive",
    )


def beamng_prefix():
    """Proton prefix for app 284160. Override with BEAMNG_PREFIX."""
    return env_path(
        "BEAMNG_PREFIX",
        Path.home() / ".local/share/Steam/steamapps/compatdata/284160/pfx",
    )


def beamng_level():
    """Unpacked turkey_bay level inside the BeamNG user folder."""
    return beamng_prefix() / (
        "drive_c/users/steamuser/AppData/Local/BeamNG/BeamNG.drive/current/"
        "mods/unpacked/turkey_bay/levels/turkey_bay"
    )


def display_path(path):
    """Path for logs and stats. A home directory is written as '~'."""
    path = Path(path).expanduser()
    try:
        rel = path.relative_to(Path.home())
    except ValueError:
        return str(path)
    return "~/" + rel.as_posix()

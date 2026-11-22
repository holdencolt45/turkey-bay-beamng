"""Shared terrain grid for the Turkey Bay OHV prep."""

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

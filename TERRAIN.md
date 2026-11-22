# Turkey Bay terrain grid

The whole official OHV area fits in one BeamNG terrain at 1 meter per pixel.

The Forest Service polygon is 3,550 m east-west by 3,696 m north-south (2,176 acres). A 2048-pixel heightmap at 1 m would be only 2 km on a side and would cut the trail system in half. A 4096-pixel heightmap at 1 m is a 4,096 m square. That is the largest grid this pass was allowed to use, and it is the spacing the lidar can support. The polygon sits inside it with 273 m of spare ground on the west, 273 m on the east, 200 m on the south, and 200 m on the north. The west margin takes in Kentucky Lake, which is the legal west edge of the OHV area. The north margin takes in US 68 / KY 80. The east margin takes in the Trace and Turkey Creek Road.

## Square

| Item | Value |
| --- | --- |
| CRS | EPSG:26916, NAD83 / UTM zone 16N |
| Southwest corner | 400793 E, 4066575 N |
| Nominal side | 4096 m |
| Northeast corner of that square | 404889 E, 4070671 N |
| Southwest corner, WGS84 | 36.73972 N, 88.11119 W |
| Northeast corner, WGS84 | 36.77706 N, 88.06583 W |
| Heightmap | 4096 by 4096 pixels |
| Meters per pixel | 1 |

The center of the square is about 36.7584 N, 88.0885 W.

BeamNG stores one sample per pixel and spaces those samples by `squareSize`. With 4096 samples at 1 m, the first and last samples are 4095 m apart. The import still treats the world width as `4096 * squareSize`. The OHV polygon is at least 199 m inside the outer samples, so that one-meter difference does not clip the site.

Pixel centers are the BeamNG samples. Row 0 of the PNG is north. The world file `terrain/heightmap_u16.pgw` gives the center of the upper-left pixel as 400793 E, 4070670 N. The same grid is on `data/processed/dem_1m_utm16n.tif`.

## Elevation

Source values were US survey feet. They were multiplied by 0.304800609601219 and resampled with bilinear interpolation onto this grid. The square had no nodata after the mosaic, so nothing was invented to fill a hole.

| Item | Meters |
| --- | --- |
| Minimum ground, NAVD88 | 107.747 |
| Maximum ground, NAVD88 | 196.303 |
| Lake surface on the west side | 107.75 (353.5 ft) |
| Heightmap zero (`z_offset`) | 107 |
| BeamNG max height | 91 |

The peak is a broad hilltop, not a one-pixel spike. Half of the square is above 135 m. About 5 percent of the pixels are the flat lake.

## BeamNG import

Use `terrain/heightmap_u16.png`. It is a 16-bit grayscale PNG. It was written with GDAL and read back unchanged.

In the terrain import dialog, and on the TerrainBlock:

- Meters per pixel (`squareSize`): **1**
- Max height (`maxHeight`): **91**
- Position: **(0, 0, 0)** if the trail nodes in `data/processed/trails_local.json` should match world x and y

The engine converts a stored height with:

```
terrain_z_m = u16 * 91 / 65536
elevation_navd88_m = terrain_z_m + 107
```

Black is 107 m. The real lake is about 0.75 m above the terrain zero. The real hilltop is about 89.3 m above the terrain zero. Pure white would be 198 m NAVD88, which is above the peak, so the top of the hill is not clipped. One height step is 1.4 mm.

x is east and y is north, in meters from the southwest sample. If the editor places the terrain with its center on the origin instead, set the TerrainBlock position to (-2048, -2048, 0) and subtract 2048 from every trail x and y.

Pass 2 should confirm that the north edge of the imported terrain is US 68 / KY 80 and the west edge is the lake. If the editor treats the top of the PNG as south, flip the PNG vertically and replace each trail y with `4095 - y`.

Machine-readable copy of these numbers: `terrain/grid.json`.

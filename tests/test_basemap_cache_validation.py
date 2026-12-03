"""Cached basemap rasters that cannot be a real basemap are rejected."""

from __future__ import annotations

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
from rasterio.transform import from_bounds  # noqa: E402

from spatial_vtk.spatial.map.basemaps import _draw_cached_geotiff_basemap  # noqa: E402

BOUNDS = (-13306463.6, 3757338.5, -12836834.5, 4226967.6)


def _write(path, data, crs):
    transform = from_bounds(*BOUNDS, data.shape[2], data.shape[1])
    if crs is not None:
        try:
            rasterio.crs.CRS.from_user_input(crs)
        except Exception as exc:  # PROJ database of this install cannot resolve EPSG codes
            pytest.skip(f"rasterio cannot resolve {crs} in this environment: {exc}")
    with rasterio.open(path, "w", driver="GTiff", height=data.shape[1], width=data.shape[2], count=data.shape[0], dtype="uint8", crs=crs, transform=transform) as dst:
        dst.write(data)


def _draw(path):
    fig, ax = plt.subplots()
    ax.set_xlim(-119.5, -116.5)
    ax.set_ylim(33.0, 35.0)
    try:
        return _draw_cached_geotiff_basemap(ax, tif_path=path, xlim=(-119.5, -116.5), ylim=(33.0, 35.0), crs="EPSG:4326"), len(ax.images)
    finally:
        plt.close(fig)


def test_cached_raster_without_crs_is_rejected(tmp_path):
    path = tmp_path / "no_crs.tif"
    _write(path, np.full((3, 16, 16), 120, dtype="uint8"), None)
    assert _draw(path) == (False, 0)


def test_blank_cached_raster_is_rejected(tmp_path):
    path = tmp_path / "blank.tif"
    _write(path, np.zeros((3, 16, 16), dtype="uint8"), "EPSG:3857")
    assert _draw(path) == (False, 0)


def test_valid_cached_raster_is_drawn(tmp_path):
    path = tmp_path / "good.tif"
    _write(path, np.full((3, 16, 16), 120, dtype="uint8"), "EPSG:3857")
    assert _draw(path) == (True, 1)

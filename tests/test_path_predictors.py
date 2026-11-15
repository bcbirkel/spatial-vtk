from __future__ import annotations

import pandas as pd
from pyproj import Transformer
from shapely.geometry import Polygon

from spatial_vtk.spatial.calculate.path_predictors import (
    PathRegion,
    build_polygon_path_predictors,
    endpoint_path_class,
)


def test_endpoint_path_class_direction() -> None:
    assert endpoint_path_class(
        event_inside=False,
        station_inside=True,
        path_length_km=2.0,
        label="basin",
    ) == "inbound_basin"
    assert endpoint_path_class(
        event_inside=True,
        station_inside=False,
        path_length_km=2.0,
        label="basin",
    ) == "outbound_basin"


def test_build_polygon_path_predictors() -> None:
    transformer = Transformer.from_crs(
        "EPSG:4326",
        "EPSG:3857",
        always_xy=True,
    )
    geographic = Polygon([(-0.1, -0.1), (0.5, -0.1), (0.5, 0.1), (-0.1, 0.1)])
    projected = Polygon(
        [transformer.transform(x, y) for x, y in geographic.exterior.coords]
    )
    regions = [
        PathRegion(
            name="Test Basin",
            region_type="Basin",
            geographic_geometry=geographic,
            projected_geometry=projected,
        )
    ]
    pairs = pd.DataFrame(
        {
            "event_id": ["e1"],
            "station_key": ["XX.S1"],
            "event_lon": [-0.5],
            "event_lat": [0.0],
            "sta_lon": [0.25],
            "sta_lat": [0.0],
            "event_region": ["Outside"],
            "event_region_type": ["Other"],
            "station_region": ["Test Basin"],
            "station_region_type": ["Basin"],
        }
    )
    result = build_polygon_path_predictors(pairs, regions, transformer)
    assert len(result) == 1
    assert result.loc[0, "path_region_count"] == 1
    assert result.loc[0, "path_basin_fraction"] > 0.0
    assert result.loc[0, "path_basin_class"] == "inbound_basin"
    assert result.loc[0, "endpoint_region_flow"] == "Outside → Test Basin"

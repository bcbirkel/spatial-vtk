"""Polygon-intersection predictors for event-to-station paths."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import json
import re
from typing import Iterable

import numpy as np
import pandas as pd
from pyproj import Transformer
from shapely.geometry import LineString, Point, shape
from shapely.ops import transform as shapely_transform


@dataclass(frozen=True)
class PathRegion:
    """Named polygon in geographic and projected coordinates."""

    name: str
    region_type: str
    geographic_geometry: object
    projected_geometry: object


def slugify_region(value: str) -> str:
    """Return a stable lowercase field-name fragment."""

    slug = re.sub(r"[^a-z0-9]+", "_", str(value).lower()).strip("_")
    return slug or "unnamed"


def load_path_regions(
    geojson_path: str | Path,
    *,
    projected_crs: str = "EPSG:3310",
) -> tuple[list[PathRegion], Transformer]:
    """Load polygon features and project them to a metric CRS."""

    path = Path(geojson_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    transformer = Transformer.from_crs(
        "EPSG:4326",
        projected_crs,
        always_xy=True,
    )
    regions: list[PathRegion] = []
    for index, feature in enumerate(payload.get("features", [])):
        geometry_payload = feature.get("geometry")
        if not geometry_payload:
            continue
        properties = feature.get("properties") or {}
        geographic = shape(geometry_payload)
        if geographic.is_empty:
            continue
        name = str(
            properties.get("long_name")
            or properties.get("region_name")
            or properties.get("name")
            or properties.get("short_name")
            or f"region_{index}"
        )
        region_type = str(
            properties.get("region_type")
            or properties.get("mapped_region_type")
            or "Other"
        )
        regions.append(
            PathRegion(
                name=name,
                region_type=region_type,
                geographic_geometry=geographic,
                projected_geometry=shapely_transform(
                    transformer.transform,
                    geographic,
                ),
            )
        )
    if not regions:
        raise ValueError(f"No polygon features found in {path}")
    return regions, transformer


def endpoint_path_class(
    *,
    event_inside: bool,
    station_inside: bool,
    path_length_km: float,
    label: str,
) -> str:
    """Classify whether a path enters, leaves, remains in, or crosses a class."""

    if event_inside and station_inside:
        return f"local_{label}"
    if not event_inside and station_inside:
        return f"inbound_{label}"
    if event_inside and not station_inside:
        return f"outbound_{label}"
    if path_length_km > 0.05:
        return f"through_{label}"
    return f"avoids_{label}"


def _boundary_crossings(line: LineString, geometry: object) -> int:
    intersection = line.intersection(geometry.boundary)
    if intersection.is_empty:
        return 0
    if intersection.geom_type == "Point":
        return 1
    if hasattr(intersection, "geoms"):
        return sum(
            1
            for item in intersection.geoms
            if item.geom_type == "Point" and not item.is_empty
        )
    return 0


def build_polygon_path_predictors(
    pairs: pd.DataFrame,
    regions: Iterable[PathRegion],
    transformer: Transformer,
) -> pd.DataFrame:
    """Build one polygon-path predictor row per event/station pair."""

    required = {
        "event_id",
        "station_key",
        "event_lon",
        "event_lat",
        "sta_lon",
        "sta_lat",
    }
    missing = sorted(required.difference(pairs.columns))
    if missing:
        raise ValueError(f"Missing path columns: {missing}")
    base_columns = [
        "event_id",
        "station_key",
        "event_lon",
        "event_lat",
        "sta_lon",
        "sta_lat",
    ] + [
        column
        for column in (
            "event_region",
            "event_region_type",
            "station_region",
            "station_region_type",
        )
        if column in pairs.columns
    ]
    unique = pairs[base_columns].drop_duplicates(
        ["event_id", "station_key"]
    )
    if unique.duplicated(["event_id", "station_key"]).any():
        raise ValueError("Coordinates are not unique per event/station pair")
    region_list = list(regions)
    type_slugs = sorted(
        {slugify_region(region.region_type) for region in region_list}
    )
    records: list[dict[str, object]] = []
    for row in unique.itertuples(index=False):
        event_xy = transformer.transform(
            float(row.event_lon),
            float(row.event_lat),
        )
        station_xy = transformer.transform(
            float(row.sta_lon),
            float(row.sta_lat),
        )
        line = LineString([event_xy, station_xy])
        total_km = max(float(line.length) / 1000.0, 1e-9)
        event_point = Point(event_xy)
        station_point = Point(station_xy)
        record = {
            column: getattr(row, column) for column in unique.columns
        }
        record["path_projected_length_km"] = total_km
        by_name: dict[str, float] = {}
        by_type: dict[str, float] = {}
        type_event_inside: dict[str, bool] = {}
        type_station_inside: dict[str, bool] = {}
        type_crossings: dict[str, int] = {}
        ordered_regions: list[tuple[float, str]] = []
        for region in region_list:
            geometry = region.projected_geometry
            if not line.intersects(geometry):
                continue
            intersection = line.intersection(geometry)
            length_km = float(intersection.length) / 1000.0
            if length_km <= 1e-6:
                continue
            by_name[region.name] = by_name.get(region.name, 0.0) + length_km
            type_slug = slugify_region(region.region_type)
            by_type[type_slug] = by_type.get(type_slug, 0.0) + length_km
            type_event_inside[type_slug] = (
                type_event_inside.get(type_slug, False)
                or bool(geometry.covers(event_point))
            )
            type_station_inside[type_slug] = (
                type_station_inside.get(type_slug, False)
                or bool(geometry.covers(station_point))
            )
            type_crossings[type_slug] = (
                type_crossings.get(type_slug, 0)
                + _boundary_crossings(line, geometry)
            )
            midpoint = intersection.interpolate(0.5, normalized=True)
            ordered_regions.append((float(line.project(midpoint)), region.name))
        record["path_region_count"] = len(by_name)
        record["path_regions_sequence"] = " → ".join(
            name for _, name in sorted(ordered_regions)
        )
        if by_name:
            primary = max(by_name, key=by_name.get)
            record["path_primary_region"] = primary
            record["path_primary_region_fraction"] = float(
                np.clip(by_name[primary] / total_km, 0.0, 1.0)
            )
        else:
            record["path_primary_region"] = "unmapped"
            record["path_primary_region_fraction"] = 0.0
        for type_slug in type_slugs:
            length_km = float(by_type.get(type_slug, 0.0))
            record[f"path_{type_slug}_km"] = length_km
            record[f"path_{type_slug}_fraction"] = float(
                np.clip(length_km / total_km, 0.0, 1.0)
            )
            record[f"path_{type_slug}_boundary_crossings"] = int(
                type_crossings.get(type_slug, 0)
            )
            if type_slug in {"basin", "mountains"}:
                record[f"path_{type_slug}_class"] = endpoint_path_class(
                    event_inside=type_event_inside.get(type_slug, False),
                    station_inside=type_station_inside.get(type_slug, False),
                    path_length_km=length_km,
                    label=type_slug,
                )
        event_region = str(record.get("event_region", "__MISSING__"))
        station_region = str(record.get("station_region", "__MISSING__"))
        event_type = str(record.get("event_region_type", "__MISSING__"))
        station_type = str(record.get("station_region_type", "__MISSING__"))
        record["endpoint_region_flow"] = f"{event_region} → {station_region}"
        record["endpoint_region_type_flow"] = f"{event_type} → {station_type}"
        records.append(record)
    return pd.DataFrame.from_records(records)

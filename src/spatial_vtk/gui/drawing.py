"""Save regions and corridors drawn on the workbench map as GeoJSON.

The map page uses Leaflet's draw tools through ``streamlit-folium``. Drawn
shapes come back as GeoJSON features; this module gives them the property
schema the rest of Spatial-VTK reads, so the saved file can be passed straight
to :mod:`spatial_vtk.spatial.calculate.geojson` and
:mod:`spatial_vtk.spatial.calculate.corridors`.

Saved feature properties
------------------------
``name`` / ``short_name`` / ``long_name``
    Display name, safe token and long name. ``name`` is what polygon selectors
    and corridor helpers match on.
``feature_type``
    ``region`` (polygon used for path classification and summaries),
    ``corridor`` (polygon, or a line buffered to ``corridor_width_km``) or
    ``annotation`` (lines and points kept for context only; polygon loaders
    skip them).
``region_type``
    Free-text class, defaults to ``drawn``.
``source``
    Always ``svtk-gui`` so drawn features can be told apart from imported ones.

Nothing here imports Streamlit, so it is covered by ordinary tests.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
from pyproj import Transformer
import shapely
from shapely.geometry import LineString, mapping, shape

from spatial_vtk.spatial.calculate.polygon_edges import safe_name_token

FEATURE_TYPES = ("region", "corridor", "annotation")


def drawn_features_to_collection(
    drawings: Iterable[Mapping[str, Any]],
    *,
    feature_type: str = "region",
    names: Sequence[str] | None = None,
    region_type: str = "drawn",
    corridor_width_km: float | None = None,
) -> dict[str, Any]:
    """Convert drawn GeoJSON features into a Spatial-VTK FeatureCollection.

    Parameters
    ----------
    drawings
        Features from ``st_folium(...)["all_drawings"]`` (or any GeoJSON
        features in lon/lat).
    feature_type
        ``region``, ``corridor`` or ``annotation`` for the drawn shapes.
    names
        Optional names, one per drawing; missing names become
        ``<feature_type>_<n>``.
    region_type
        Value stored in ``region_type``.
    corridor_width_km
        For ``corridor`` features, lines are buffered into polygons this wide
        (total width, km). Lines are kept as annotations when not given.

    Returns
    -------
    dict
        GeoJSON FeatureCollection.
    """

    if feature_type not in FEATURE_TYPES:
        raise ValueError(f"feature_type must be one of {FEATURE_TYPES}, got {feature_type!r}")
    names = list(names or [])
    features: list[dict[str, Any]] = []
    for index, drawing in enumerate(drawings):
        geometry_payload = drawing.get("geometry") if isinstance(drawing, Mapping) else None
        if not geometry_payload:
            continue
        geom = shape(geometry_payload)
        if geom.is_empty:
            continue
        this_type = feature_type
        props: dict[str, Any] = {}
        if geom.geom_type in ("LineString", "MultiLineString"):
            if feature_type == "corridor" and corridor_width_km:
                geom = buffer_line_km(geom, float(corridor_width_km))
                props["corridor_width_km"] = float(corridor_width_km)
            else:
                this_type = "annotation"
        elif geom.geom_type in ("Point", "MultiPoint"):
            this_type = "annotation"
            radius = (drawing.get("properties") or {}).get("radius") if isinstance(drawing, Mapping) else None
            if radius:
                props["radius_m"] = float(radius)
        elif not geom.is_valid:
            geom = shapely.make_valid(geom)
        name = str(names[index]).strip() if index < len(names) and str(names[index]).strip() else f"{this_type}_{index + 1}"
        props.update(
            {
                "name": name,
                "short_name": safe_name_token(name),
                "long_name": name,
                "feature_type": this_type,
                "region_type": region_type if this_type != "annotation" else "annotation",
                "source": "svtk-gui",
            }
        )
        features.append({"type": "Feature", "properties": props, "geometry": mapping(geom)})
    return {"type": "FeatureCollection", "features": features}


def buffer_line_km(line: LineString, width_km: float) -> Any:
    """Buffer a lon/lat line into a polygon ``width_km`` wide in true distance.

    The line is projected into a local azimuthal-equidistant system centred on
    the line, buffered by half the width with flat ends, and projected back.
    """

    if width_km <= 0:
        raise ValueError("Corridor width must be positive.")
    center = line.centroid
    local = f"+proj=aeqd +lat_0={center.y} +lon_0={center.x} +datum=WGS84 +units=m +no_defs"
    forward = Transformer.from_crs("EPSG:4326", local, always_xy=True)
    backward = Transformer.from_crs(local, "EPSG:4326", always_xy=True)
    projected = shapely.transform(line, lambda xy: np.column_stack(forward.transform(xy[:, 0], xy[:, 1])))
    buffered = projected.buffer(width_km * 500.0, cap_style="flat")
    return shapely.transform(buffered, lambda xy: np.column_stack(backward.transform(xy[:, 0], xy[:, 1])))


def save_feature_collection(collection: Mapping[str, Any], path: str | Path, *, merge: bool = True) -> Path:
    """Write drawn features to GeoJSON, optionally merging into an existing file.

    When merging, features whose ``name`` matches a new feature are replaced;
    all other existing features are kept unchanged.

    Parameters
    ----------
    collection
        FeatureCollection from :func:`drawn_features_to_collection`.
    path
        Output ``.geojson`` path.
    merge
        Keep existing features in ``path`` (default) or overwrite the file.

    Returns
    -------
    pathlib.Path
        Written path.
    """

    out = Path(path).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    new_features = list(collection.get("features", []))
    existing: list[dict[str, Any]] = []
    if merge and out.exists():
        payload = json.loads(out.read_text(encoding="utf-8"))
        if payload.get("type") == "FeatureCollection":
            existing = list(payload.get("features", []))
        elif payload.get("type") == "Feature":
            existing = [payload]
    new_names = {str((feature.get("properties") or {}).get("name")) for feature in new_features}
    kept = [feature for feature in existing if str((feature.get("properties") or {}).get("name")) not in new_names]
    out.write_text(json.dumps({"type": "FeatureCollection", "features": kept + new_features}, indent=2), encoding="utf-8")
    return out


def check_geojson_for_spatial_vtk(path: str | Path) -> list[str]:
    """Load a GeoJSON file with Spatial-VTK's polygon loader and list names.

    Raises the loader's own error if the file cannot be used, so the GUI shows
    the same message a script would.
    """

    from spatial_vtk.spatial.calculate.geojson import load_geojson_polygons

    return [feature.name for feature in load_geojson_polygons(path)]


__all__ = [
    "FEATURE_TYPES",
    "buffer_line_km",
    "check_geojson_for_spatial_vtk",
    "drawn_features_to_collection",
    "save_feature_collection",
]

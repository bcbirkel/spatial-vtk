#!/usr/bin/env python3
"""Build the enriched, row-preserving authoritative metrics parquet.

The builder deliberately keeps the canonical metric-row grain unchanged. Station
metadata are joined through the authoritative station key/alias inventory, spatial
fields are recomputed from coordinates, and PSA/FAS values are widened by period
so that the spectral period grain cannot multiply canonical rows.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd

try:
    import pyarrow as pa
    import pyarrow.dataset as ds
    import pyarrow.parquet as pq
except ImportError as exc:  # pragma: no cover - environment-specific guidance
    raise SystemExit("pyarrow is required to build authoritative_metrics.parquet") from exc

try:
    from shapely.geometry import Point, shape
except ImportError as exc:  # pragma: no cover - environment-specific guidance
    raise SystemExit("shapely is required to apply the canonical GeoJSON") from exc


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CANONICAL = ROOT / "outputs/review/polygon_anderson_gof_maps_1_5s/source/metrics_final_canonical_phasenet_cycle.parquet"
DEFAULT_STATIONS = ROOT / "outputs/analysis/authoritative_station_metadata_20260814/authoritative_station_metadata.csv"
DEFAULT_EVENTS = ROOT / "outputs/analysis/authoritative_event_metadata_20260819/master_event_list.csv"
DEFAULT_PSA_INVENTORY = ROOT / "outputs/chapter_strengthening_tests_20260816/publication_revision_20260816/psa/complete_psa_metrics_lowpass1hz_20260818/psa_event_station_inventory.csv"
DEFAULT_FAS_COMPONENT_METRICS = ROOT / "outputs/chapter_strengthening_tests_20260816/publication_revision_20260816/fas/complete_fas_metrics_lowpass1hz_20260818/fas_component_period_metrics.csv"
DEFAULT_REGIONS = ROOT / "data/geospatial/canonical_regions_no_offshore.geojson"
DEFAULT_OUTPUT = ROOT / "outputs/analysis/authoritative_metrics_20260817/authoritative_metrics.parquet"

# Observed quantities are properties of the recording, not of the synthetic
# model against which the recording is compared.  The historical canonical
# table nevertheless stores one observed copy per model row.  Resolve those
# copies at the model-free grain below and write the same result to every model
# row.  CVM-SI is preferred because its source metric run post-dates the CVM-H
# run and agrees with direct reproduction using the current workflow; CVM-H is
# retained as an explicit fallback when no CVM-SI observation exists.
OBSERVATION_KEY = (
    "event_id",
    "station_key",
    "component",
    "passband",
    "metric",
)
OBSERVED_CORE_FIELDS = (
    "value_obs",
    "obs_qc_status",
    "obs_qc_reason",
    "obs_waveform_path",
    "observed_qc_rows_n",
    "observed_components_present",
    "observed_has_enz",
    "observed_waveform_root",
    "observed_available",
    "phasenet_obs_waveform_path",
)
MODEL_PRIORITY = {"cvmsi": 0, "cvmh": 1}
EVENT_METADATA_FIELDS = (
    "event_lat",
    "event_lon",
    "event_name",
    "start",
    "strike",
    "dip",
    "rake",
    "magnitude",
    "depth",
    "source",
    "event_depth_km",
)

STATION_PROVENANCE_FIELDS = [
    "vs30_source",
    "vs30_match_method",
    "vs30_match_distance_km",
    "vs30_confidence",
    "vs30_donor_station_key",
    "vs30_donor_source",
    "vs30_transfer_distance_km",
]
PSA_INVENTORY_FIELDS = [
    "r_status",
    "t_status",
    "r_failure_reason",
    "t_failure_reason",
    "r_common_duration_s",
    "t_common_duration_s",
    "valid_component_count",
    "component_basis",
    "complete_rt",
    "strict_joint_qc_pass",
]
REGION_GEOMORPHOLOGY = {
    "Basin": "Basin",
    "Mountains": "Mountain/hills",
    "Hills": "Mountain/hills",
    "Valley": "Valley",
    "Other": "Other",
    "outside": "Outside",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--canonical", type=Path, default=DEFAULT_CANONICAL)
    parser.add_argument("--station-metadata", type=Path, default=DEFAULT_STATIONS)
    parser.add_argument("--event-metadata", type=Path, default=DEFAULT_EVENTS)
    parser.add_argument("--psa-inventory", type=Path, default=DEFAULT_PSA_INVENTORY)
    parser.add_argument(
        "--psa-component-metrics",
        type=Path,
        help="Defaults to psa_component_period_metrics.csv beside --psa-inventory.",
    )
    parser.add_argument(
        "--fas-component-metrics",
        type=Path,
        default=DEFAULT_FAS_COMPONENT_METRICS,
    )
    parser.add_argument("--regions", type=Path, default=DEFAULT_REGIONS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--batch-size", type=int, default=250_000)
    parser.add_argument("--overwrite", action="store_true")
    return parser.parse_args()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def clean_text(value: Any) -> str | None:
    if value is None or pd.isna(value):
        return None
    text = str(value).strip()
    return text or None


def values_equal(left: Any, right: Any) -> bool:
    if pd.isna(left) and pd.isna(right):
        return True
    return left == right


def observed_invariant_fields(schema: pa.Schema) -> list[str]:
    """Return model-independent observed fields present in ``schema``."""

    fields: list[str] = []
    for name in schema.names:
        observed_name = (
            name in OBSERVED_CORE_FIELDS
            or name.startswith("obs_")
            or name.startswith("observed_")
            or name.startswith("phasenet_obs_")
            or name.endswith("_obs")
        )
        if observed_name and "syn" not in name and "residual" not in name:
            fields.append(name)
    return fields


def _finite_numeric(series: pd.Series) -> np.ndarray:
    return np.isfinite(pd.to_numeric(series, errors="coerce").to_numpy(float))


def load_observation_invariants(
    path: Path,
) -> tuple[pd.DataFrame, dict[str, Any], list[str]]:
    """Resolve one canonical observed record per model-free metric key.

    Non-null fields are coalesced in model-priority order.  A field therefore
    comes from CVM-SI when available and from CVM-H only when the preferred row
    is missing that field.  The returned frame is indexed by
    :data:`OBSERVATION_KEY` and is suitable for bounded-batch reindexing.
    """

    dataset = ds.dataset(path, format="parquet")
    fields = observed_invariant_fields(dataset.schema)
    required = [*OBSERVATION_KEY, "model", *fields]
    missing = sorted(set((*OBSERVATION_KEY, "model", "value_obs")) - set(dataset.schema.names))
    if missing:
        raise ValueError(f"Canonical parquet is missing observation-invariant fields: {missing}")

    # obs_qc_status marks real metric rows even when the observed value is
    # legitimately unavailable.  Including those rows lets observed QC and
    # pick metadata be coalesced as well as the scalar metric value.
    trigger_fields = [
        name for name in (
            "value_obs",
            "obs_qc_status",
            "pick_time_abs_s_obs",
            "obs_p_pick_abs",
            "phasenet_pick_time_abs_obs",
            "phasenet_p_outcome_obs",
            "phasenet_p_candidate_count_obs",
        )
        if name in dataset.schema.names
    ]
    predicate = ds.field(trigger_fields[0]).is_valid()
    for name in trigger_fields[1:]:
        predicate = predicate | ds.field(name).is_valid()
    table = dataset.to_table(columns=required, filter=predicate, use_threads=False)
    frame = table.to_pandas()
    frame["_model_rank"] = frame["model"].map(MODEL_PRIORITY).fillna(len(MODEL_PRIORITY)).astype(int)
    frame = frame.sort_values([*OBSERVATION_KEY, "_model_rank"], kind="mergesort")

    finite = frame.loc[_finite_numeric(frame["value_obs"]), [*OBSERVATION_KEY, "model", "value_obs"]].copy()
    finite["_model_rank"] = finite["model"].map(MODEL_PRIORITY).fillna(len(MODEL_PRIORITY)).astype(int)
    finite = finite.sort_values([*OBSERVATION_KEY, "_model_rank"], kind="mergesort")
    chosen_value = finite.drop_duplicates(list(OBSERVATION_KEY), keep="first").set_index(list(OBSERVATION_KEY))

    grouped = frame.groupby(list(OBSERVATION_KEY), sort=False, dropna=False)
    resolved = grouped[fields].first()
    if not chosen_value.empty:
        resolved.loc[chosen_value.index, "value_obs"] = chosen_value["value_obs"]
    resolved["value_obs_source_model"] = chosen_value["model"].reindex(resolved.index)

    value_summary = finite.groupby(list(OBSERVATION_KEY), sort=False, dropna=False)["value_obs"].agg(["count", "min", "max"])
    difference = value_summary["max"] - value_summary["min"]
    scale = np.maximum(np.maximum(value_summary["min"].abs(), value_summary["max"].abs()), 1.0)
    conflict = difference > 1.0e-12 * scale
    resolved["value_obs_cross_model_conflict"] = conflict.reindex(resolved.index).astype("boolean").fillna(False).astype(bool)
    resolved["value_obs_cross_model_abs_diff"] = difference.reindex(resolved.index)
    resolved["value_obs_resolution"] = np.where(
        resolved["value_obs_source_model"].eq("cvmsi"),
        "cvmsi_preferred",
        np.where(resolved["value_obs_source_model"].eq("cvmh"), "cvmh_fallback", "metadata_only"),
    )

    audit = {
        "source_rows_with_observed_content": int(len(frame)),
        "resolved_observation_keys": int(len(resolved)),
        "keys_with_finite_value_obs": int(len(value_summary)),
        "keys_with_multiple_finite_copies": int((value_summary["count"] > 1).sum()),
        "keys_with_cross_model_value_conflict": int(conflict.sum()),
        "preferred_cvmsi_keys": int(resolved["value_obs_source_model"].eq("cvmsi").sum()),
        "fallback_cvmh_keys": int(resolved["value_obs_source_model"].eq("cvmh").sum()),
        "maximum_original_value_obs_absolute_difference": float(difference.max()) if len(difference) else math.nan,
        "selection_rule": "first non-null field in cvmsi, cvmh priority order; finite value_obs explicitly selected with the same priority",
    }
    return resolved, audit, fields


def first_finite(primary: Any, fallback: Any) -> float:
    return float(primary) if pd.notna(primary) and np.isfinite(float(primary)) else float(fallback)


def add_alias(alias_map: dict[str, str], alias: Any, station_key: str) -> None:
    value = clean_text(alias)
    if value is None:
        return
    previous = alias_map.get(value)
    if previous is not None and previous != station_key:
        raise ValueError(f"Ambiguous station alias {value!r}: {previous!r} and {station_key!r}")
    alias_map[value] = station_key


def load_station_metadata(path: Path) -> tuple[pd.DataFrame, dict[str, str]]:
    metadata = pd.read_csv(path, low_memory=False)
    if metadata["station_key"].duplicated().any():
        raise ValueError("Authoritative station metadata has duplicate station_key values")
    metadata["station_key"] = metadata["station_key"].astype(str)
    metadata = metadata.set_index("station_key", drop=False)

    aliases: dict[str, str] = {}
    for row in metadata.itertuples(index=False):
        key = str(row.station_key)
        add_alias(aliases, key, key)
        for column in ("original_master_station_key", "master_station_aliases", "canonical_station_aliases"):
            value = getattr(row, column, None)
            if clean_text(value) is None:
                continue
            for alias in str(value).split("|"):
                add_alias(aliases, alias.strip(), key)
    return metadata, aliases


def apply_authoritative_event_metadata(
    event_context: dict[str, dict[str, Any]],
    path: Path,
) -> dict[str, Any]:
    """Override model-dependent event fields from the project master table."""

    metadata = pd.read_csv(path, low_memory=False)
    required = {"event_id", *(field for field in EVENT_METADATA_FIELDS if field != "event_depth_km")}
    missing = sorted(required - set(metadata.columns))
    if missing:
        raise ValueError(f"Authoritative event metadata is missing fields: {missing}")
    metadata["event_id"] = metadata["event_id"].astype(str)
    if metadata["event_id"].duplicated().any():
        raise ValueError("Authoritative event metadata has duplicate event_id values")
    metadata = metadata.set_index("event_id", drop=False)

    matched = 0
    overwritten: Counter = Counter()
    for event_id, record in event_context.items():
        if event_id not in metadata.index:
            record["event_metadata_match_method"] = "canonical_mode_fallback"
            continue
        source = metadata.loc[event_id]
        matched += 1
        for field in EVENT_METADATA_FIELDS:
            source_field = "depth" if field == "event_depth_km" else field
            value = source.get(source_field)
            if pd.isna(value):
                continue
            if not values_equal(record.get(field), value):
                overwritten[field] += 1
            if field == "start":
                parsed = pd.to_datetime(value, utc=True, errors="coerce")
                value = parsed.isoformat().replace("+00:00", "Z") if not pd.isna(parsed) else value
            record[field] = value
        record["event_metadata_match_method"] = "master_event_list_event_id"
    return {
        "authoritative_event_count": int(len(metadata)),
        "canonical_event_count": int(len(event_context)),
        "matched_event_count": int(matched),
        "unmatched_event_count": int(len(event_context) - matched),
        "overwritten_event_count_by_field": dict(sorted(overwritten.items())),
    }


def scan_context(
    parquet: pq.ParquetFile,
    aliases: dict[str, str],
    station_metadata: pd.DataFrame,
    batch_size: int,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    station_context: dict[str, dict[str, Any]] = {}
    event_candidates: dict[str, dict[str, Counter]] = {}
    columns = ["station_key", "network", "station", "sta_lat", "sta_lon", "elev", "event_id", *EVENT_METADATA_FIELDS]
    for batch in parquet.iter_batches(columns=columns, batch_size=batch_size):
        frame = batch.to_pandas()
        for row in frame.drop_duplicates("station_key").itertuples(index=False):
            record = {
                "network": row.network,
                "station": row.station,
                "sta_lat_input": row.sta_lat,
                "sta_lon_input": row.sta_lon,
                "elev_input": row.elev,
            }
            existing = station_context.get(str(row.station_key))
            if existing is not None:
                for key, value in record.items():
                    if not values_equal(existing[key], value):
                        raise ValueError(f"Conflicting canonical station metadata for {row.station_key}: {key}")
            else:
                station_context[str(row.station_key)] = record
        for field in EVENT_METADATA_FIELDS:
            counts = frame.loc[frame[field].notna(), ["event_id", field]].value_counts(sort=False)
            for (event_id, value), count in counts.items():
                event_candidates.setdefault(str(event_id), {}).setdefault(field, Counter())[value] += int(count)

    event_context: dict[str, dict[str, Any]] = {}
    for event_id, fields in event_candidates.items():
        record: dict[str, Any] = {"_conflicts": {}}
        for field in EVENT_METADATA_FIELDS:
            candidates = fields.get(field, Counter())
            if not candidates:
                record[field] = None
                continue
            record["_conflicts"][field] = max(0, len(candidates) - 1)
            if field == "source":
                preference = {"USGS": 0, "event.json": 1}
                selected = sorted(candidates, key=lambda value: (preference.get(str(value), 2), -candidates[value], str(value)))[0]
            else:
                selected = sorted(candidates, key=lambda value: (-candidates[value], str(value)))[0]
            if field == "start":
                parsed = pd.to_datetime(selected, utc=True, errors="coerce")
                if not pd.isna(parsed):
                    selected = parsed.isoformat().replace("+00:00", "Z")
            record[field] = selected
        event_context[event_id] = record

    for canonical_key, record in station_context.items():
        authoritative_key = aliases.get(canonical_key)
        record["authoritative_key"] = authoritative_key
        record["metadata_match_method"] = (
            "station_key" if authoritative_key == canonical_key else "canonical_station_alias"
        ) if authoritative_key else None
        if authoritative_key is None:
            record["sta_lat"] = record["sta_lat_input"]
            record["sta_lon"] = record["sta_lon_input"]
            record["elev"] = record["elev_input"]
            continue
        source = station_metadata.loc[authoritative_key]
        record["sta_lat"] = first_finite(source["latitude_deg"], record["sta_lat_input"])
        record["sta_lon"] = first_finite(source["longitude_deg"], record["sta_lon_input"])
        record["elev"] = first_finite(source["elevation_m"], record["elev_input"])
    return station_context, event_context


def load_regions(path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("type") != "FeatureCollection":
        raise ValueError("Canonical regions must be a GeoJSON FeatureCollection")
    features = []
    for position, feature in enumerate(payload.get("features", [])):
        properties = feature.get("properties") or {}
        geometry = feature.get("geometry")
        if not geometry:
            continue
        features.append(
            {
                "position": position,
                "name": str(properties.get("long_name") or properties.get("name") or properties.get("short_name")),
                "region_type": str(properties.get("region_type") or properties.get("mapped_region_type") or "Other"),
                "geometry": shape(geometry),
            }
        )
    if not features:
        raise ValueError("Canonical region GeoJSON has no usable features")
    return features, payload


def classify_point(lon: Any, lat: Any, features: list[dict[str, Any]]) -> dict[str, Any]:
    if pd.isna(lon) or pd.isna(lat) or not np.isfinite(float(lon)) or not np.isfinite(float(lat)):
        return {"region": None, "region_type": None, "geomorphology": None, "overlap_count": 0}
    point = Point(float(lon), float(lat))
    hits = [feature for feature in features if feature["geometry"].contains(point) or feature["geometry"].touches(point)]
    selected = hits[0] if hits else None
    region = "outside" if selected is None else selected["name"]
    region_type = "outside" if selected is None else selected["region_type"]
    return {
        "region": region,
        "region_type": region_type,
        "geomorphology": REGION_GEOMORPHOLOGY.get(region_type, "Other"),
        "overlap_count": len(hits),
    }


def add_spatial_context(
    station_context: dict[str, dict[str, Any]],
    event_context: dict[str, dict[str, Any]],
    features: list[dict[str, Any]],
) -> None:
    for record in station_context.values():
        record.update(classify_point(record["sta_lon"], record["sta_lat"], features))
    for record in event_context.values():
        record.update(classify_point(record["event_lon"], record["event_lat"], features))


def period_label(period: float) -> str:
    return f"p{period:.1f}".replace(".", "p") + "s"


def load_psa(
    inventory_path: Path,
    component_path: Path,
) -> tuple[pd.DataFrame, pd.DataFrame, list[float]]:
    inventory = pd.read_csv(inventory_path, low_memory=False)
    if inventory.duplicated(["event_id", "station_key"]).any():
        raise ValueError("PSA event-station inventory has duplicate keys")
    inventory["event_id"] = inventory["event_id"].astype(str)
    inventory["station_key"] = inventory["station_key"].astype(str)
    inventory = inventory.set_index(["event_id", "station_key"]).sort_index()

    component = pd.read_csv(component_path, low_memory=False)
    key = ["event_id", "station_key", "component", "period_s"]
    if component.duplicated(key).any():
        raise ValueError("PSA component-period table has duplicate keys")
    component["event_id"] = component["event_id"].astype(str)
    component["station_key"] = component["station_key"].astype(str)
    periods = sorted(float(value) for value in component["period_s"].dropna().unique())
    pieces = []
    for model in ("cvmsi", "cvmh"):
        piece = component.copy()
        piece["model"] = model
        piece["psa_synthetic_cm_s2"] = piece[f"{model}_psa_cm_s2"]
        piece["psa_residual_ln"] = piece[f"residual_ln_{model}"]
        pieces.append(piece)
    long = pd.concat(pieces, ignore_index=True)
    index_columns = ["event_id", "station_key", "component", "model"]
    value_columns = {
        "observed_psa_cm_s2": "psa_observed_cm_s2",
        "psa_synthetic_cm_s2": "psa_synthetic_cm_s2",
        "psa_residual_ln": "psa_residual_ln",
        "component_status": "psa_component_status",
        "failure_reason": "psa_failure_reason",
        "common_duration_s": "psa_common_duration_s",
        "meets_50s_duration_qc": "psa_meets_50s_duration_qc",
    }
    wide_parts = []
    for source_column, output_prefix in value_columns.items():
        pivot = long.pivot(index=index_columns, columns="period_s", values=source_column)
        pivot.columns = [f"{output_prefix}_{period_label(float(value))}" for value in pivot.columns]
        wide_parts.append(pivot)
    wide = pd.concat(wide_parts, axis=1).sort_index()
    return inventory, wide, periods


def load_fas(component_path: Path) -> tuple[pd.DataFrame, list[float]]:
    """Load and period-widen the complete component FAS product."""

    component = pd.read_csv(component_path, low_memory=False)
    key = ["event_id", "station_key", "component", "period_s"]
    required = {
        *key,
        "observed_fas_cm_s",
        "cvmsi_fas_cm_s",
        "cvmh_fas_cm_s",
        "residual_ln_cvmsi",
        "residual_ln_cvmh",
        "component_status",
        "common_duration_s",
    }
    missing = sorted(required - set(component.columns))
    if missing:
        raise ValueError(f"FAS component-period table is missing fields: {missing}")
    if component.duplicated(key).any():
        raise ValueError("FAS component-period table has duplicate keys")
    component["event_id"] = component["event_id"].astype(str)
    component["station_key"] = component["station_key"].astype(str)
    periods = sorted(float(value) for value in component["period_s"].dropna().unique())
    expected_periods = np.arange(1.0, 5.0 + 0.25, 0.5).tolist()
    if periods != expected_periods:
        raise ValueError(f"FAS periods must be 1.0--5.0 s by 0.5 s; found {periods}")

    pieces = []
    for model in ("cvmsi", "cvmh"):
        piece = component.copy()
        piece["model"] = model
        piece["fas_synthetic_cm_s"] = piece[f"{model}_fas_cm_s"]
        piece["fas_residual_ln"] = piece[f"residual_ln_{model}"]
        pieces.append(piece)
    long = pd.concat(pieces, ignore_index=True)
    index_columns = ["event_id", "station_key", "component", "model"]
    value_columns = {
        "observed_fas_cm_s": "fas_observed_cm_s",
        "fas_synthetic_cm_s": "fas_synthetic_cm_s",
        "fas_residual_ln": "fas_residual_ln",
        "component_status": "fas_component_status",
        "common_duration_s": "fas_common_duration_s",
    }
    wide_parts = []
    for source_column, output_prefix in value_columns.items():
        pivot = long.pivot(index=index_columns, columns="period_s", values=source_column)
        pivot.columns = [f"{output_prefix}_{period_label(float(value))}" for value in pivot.columns]
        wide_parts.append(pivot)
    return pd.concat(wide_parts, axis=1).sort_index(), periods


def geodesic_fields(
    event_lat: np.ndarray,
    event_lon: np.ndarray,
    station_lat: np.ndarray,
    station_lon: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return spherical epicentral distance and true forward/reverse bearings."""

    invalid = ~(np.isfinite(event_lat) & np.isfinite(event_lon) & np.isfinite(station_lat) & np.isfinite(station_lon))
    event_lat_rad = np.radians(event_lat)
    station_lat_rad = np.radians(station_lat)
    dlat = station_lat_rad - event_lat_rad
    dlon = np.radians(station_lon - event_lon)
    hav = np.sin(dlat / 2.0) ** 2 + np.cos(event_lat_rad) * np.cos(station_lat_rad) * np.sin(dlon / 2.0) ** 2
    distance = 6371.0088 * 2.0 * np.arctan2(np.sqrt(hav), np.sqrt(np.maximum(0.0, 1.0 - hav)))

    az_y = np.sin(dlon) * np.cos(station_lat_rad)
    az_x = np.cos(event_lat_rad) * np.sin(station_lat_rad) - np.sin(event_lat_rad) * np.cos(station_lat_rad) * np.cos(dlon)
    azimuth = (np.degrees(np.arctan2(az_y, az_x)) + 360.0) % 360.0

    reverse_dlon = -dlon
    baz_y = np.sin(reverse_dlon) * np.cos(event_lat_rad)
    baz_x = np.cos(station_lat_rad) * np.sin(event_lat_rad) - np.sin(station_lat_rad) * np.cos(event_lat_rad) * np.cos(reverse_dlon)
    backazimuth = (np.degrees(np.arctan2(baz_y, baz_x)) + 360.0) % 360.0
    distance[invalid] = np.nan
    azimuth[invalid] = np.nan
    backazimuth[invalid] = np.nan
    return distance, azimuth, backazimuth


def series_map(values: Iterable[Any], mapping: dict[str, Any]) -> np.ndarray:
    return pd.Series(values, copy=False).astype(str).map(mapping).to_numpy()


def append_or_replace(table: pa.Table, name: str, values: Any, data_type: pa.DataType) -> pa.Table:
    array = pa.array(values, type=data_type, from_pandas=True)
    position = table.schema.get_field_index(name)
    if position >= 0:
        return table.set_column(position, pa.field(name, data_type), array)
    return table.append_column(pa.field(name, data_type), array)


def apply_observation_invariants(
    table: pa.Table,
    resolved_observations: pd.DataFrame,
    observed_fields: list[str],
    counters: Counter,
) -> pa.Table:
    """Write model-independent observed values and metadata to every model row."""

    key_frame = table.select(list(OBSERVATION_KEY)).to_pandas()
    key_index = pd.MultiIndex.from_frame(key_frame, names=OBSERVATION_KEY)
    resolved = resolved_observations.reindex(key_index).reset_index(drop=True)

    old_value_obs = pd.to_numeric(table["value_obs"].to_pandas(), errors="coerce").to_numpy(float)
    for name in observed_fields:
        if name not in table.column_names or name not in resolved.columns:
            continue
        source_values = resolved[name]
        current_values = table[name].to_pandas()
        available = source_values.notna().to_numpy(bool)
        if not available.any():
            continue
        output_values = current_values.astype(object)
        output_values.loc[available] = source_values.loc[available]
        table = append_or_replace(table, name, output_values, table.schema.field(name).type)

    new_value_obs = pd.to_numeric(table["value_obs"].to_pandas(), errors="coerce").to_numpy(float)
    old_finite = np.isfinite(old_value_obs)
    new_finite = np.isfinite(new_value_obs)
    counters["value_obs_filled_from_shared_observation"] += int((~old_finite & new_finite).sum())
    counters["value_obs_replaced_by_shared_observation"] += int(
        (old_finite & new_finite & ~np.isclose(old_value_obs, new_value_obs, rtol=1.0e-12, atol=1.0e-12)).sum()
    )

    provenance_fields = {
        "value_obs_source_model": pa.string(),
        "value_obs_resolution": pa.string(),
        "value_obs_cross_model_conflict": pa.bool_(),
        "value_obs_cross_model_abs_diff": pa.float64(),
    }
    for name, data_type in provenance_fields.items():
        table = append_or_replace(table, name, resolved[name], data_type)

    value_syn = pd.to_numeric(table["value_syn"].to_pandas(), errors="coerce").to_numpy(float)
    comparison_pass = table["comparison_qc_status"].to_pandas().astype("string").eq("pass").fillna(False).to_numpy(bool)
    finite_pair = np.isfinite(new_value_obs) & np.isfinite(value_syn)

    if "residual" in table.column_names:
        # Copy: pandas copy-on-write / Arrow-backed arrays can be read-only.
        existing = pd.to_numeric(table["residual"].to_pandas(), errors="coerce").to_numpy(float, copy=True)
        update = np.isfinite(existing) & finite_pair
        existing[update] = new_value_obs[update] - value_syn[update]
        table = append_or_replace(table, "residual", existing, pa.float64())
    if "log2_residual" in table.column_names:
        log2_values = np.full(len(table), np.nan, dtype=float)
        valid = comparison_pass & finite_pair & (new_value_obs > 0.0) & (value_syn > 0.0)
        log2_values[valid] = np.log2(new_value_obs[valid] / value_syn[valid])
        table = append_or_replace(table, "log2_residual", log2_values, pa.float64())
        counters["log2_residual_rows_recomputed"] += int(valid.sum())
    return table


def metadata_maps(station_context: dict[str, dict[str, Any]], station_metadata: pd.DataFrame) -> dict[str, dict[str, Any]]:
    maps: dict[str, dict[str, Any]] = {
        "authoritative_key": {},
        "metadata_match_method": {},
        "sta_lat": {},
        "sta_lon": {},
        "elev": {},
        "region": {},
        "region_type": {},
        "geomorphology": {},
        "overlap_count": {},
    }
    metadata_fields = [
        "station_name",
        "vs30_m_s",
        "geologic_description",
        "geologic_description_source",
        "residuals_2022_basin_id",
        "residuals_2022_basin_label",
        "residuals_2022_match_distance_km",
        "residuals_2022_match_max_distance_km",
        "residuals_2022_source_station_count",
        "residuals_2022_source_station_ids",
        "residuals_2022_source_station_names",
        "residuals_2022_match_method",
        *STATION_PROVENANCE_FIELDS,
    ]
    for field in metadata_fields:
        maps[field] = {}
    for canonical_key, context in station_context.items():
        for field in ("authoritative_key", "metadata_match_method", "sta_lat", "sta_lon", "elev", "region", "region_type", "geomorphology", "overlap_count"):
            maps[field][canonical_key] = context.get(field)
        authoritative_key = context.get("authoritative_key")
        if authoritative_key is None:
            continue
        source = station_metadata.loc[authoritative_key]
        for field in metadata_fields:
            maps[field][canonical_key] = source.get(field)
    return maps


def event_maps(event_context: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        field: {event_id: record.get(field) for event_id, record in event_context.items()}
        for field in (*EVENT_METADATA_FIELDS, "event_metadata_match_method", "region", "region_type", "geomorphology", "overlap_count")
    }


def augment_batch(
    batch: pa.RecordBatch,
    station_maps: dict[str, dict[str, Any]],
    event_region_maps: dict[str, dict[str, Any]],
    psa_inventory: pd.DataFrame,
    psa_wide: pd.DataFrame,
    fas_wide: pd.DataFrame,
    resolved_observations: pd.DataFrame,
    observed_fields: list[str],
    region_version: str,
    counters: Counter,
) -> pa.Table:
    table = pa.Table.from_batches([batch])
    # The canonical source reserves period_s for long-form oscillator metrics,
    # but every source row is null and this artifact stores PSA periods in
    # explicit wide columns.  Keeping the empty placeholder would imply a
    # meaningful field at this row grain, so omit it from the authoritative
    # publication artifact while preserving every row.
    if "period_s" in table.column_names:
        table = table.drop(["period_s"])
    table = apply_observation_invariants(table, resolved_observations, observed_fields, counters)
    keys = table.select(["station_key", "event_id", "component", "model"]).to_pandas()
    station_keys = keys["station_key"].astype(str)
    event_ids = keys["event_id"].astype(str)

    for name in EVENT_METADATA_FIELDS:
        values = event_ids.map(event_region_maps[name])
        table = append_or_replace(table, name, values, table.schema.field(name).type)
    table = append_or_replace(
        table,
        "event_metadata_match_method",
        event_ids.map(event_region_maps["event_metadata_match_method"]),
        pa.string(),
    )

    original_lat = table["sta_lat"].to_numpy()
    original_lon = table["sta_lon"].to_numpy()
    sta_lat = pd.to_numeric(station_keys.map(station_maps["sta_lat"]), errors="coerce").to_numpy(float)
    sta_lon = pd.to_numeric(station_keys.map(station_maps["sta_lon"]), errors="coerce").to_numpy(float)
    elev = pd.to_numeric(station_keys.map(station_maps["elev"]), errors="coerce").to_numpy(float)
    event_lat = pd.to_numeric(event_ids.map(event_region_maps["event_lat"]), errors="coerce").to_numpy(float)
    event_lon = pd.to_numeric(event_ids.map(event_region_maps["event_lon"]), errors="coerce").to_numpy(float)
    distance, azimuth, backazimuth = geodesic_fields(event_lat, event_lon, sta_lat, sta_lon)

    counters["rows"] += len(table)
    counters["sta_lat_filled"] += int(np.sum(~np.isfinite(original_lat) & np.isfinite(sta_lat)))
    counters["sta_lon_filled"] += int(np.sum(~np.isfinite(original_lon) & np.isfinite(sta_lon)))
    original_distance = table["distance_km"].to_numpy().astype(float)
    counters["distance_filled"] += int(np.sum(~np.isfinite(original_distance) & np.isfinite(distance)))
    counters["distance_changed_gt_1m"] += int(np.sum(np.isfinite(original_distance) & np.isfinite(distance) & (np.abs(original_distance - distance) > 0.001)))

    for name, values in (("sta_lat", sta_lat), ("sta_lon", sta_lon), ("elev", elev), ("distance_km", distance), ("azimuth_deg", azimuth), ("backazimuth_deg", backazimuth)):
        table = append_or_replace(table, name, values, pa.float64())

    authoritative_key = station_keys.map(station_maps["authoritative_key"])
    table = append_or_replace(table, "station_metadata_key", authoritative_key, pa.string())
    table = append_or_replace(table, "station_metadata_match_method", station_keys.map(station_maps["metadata_match_method"]), pa.string())
    table = append_or_replace(table, "station_name", station_keys.map(station_maps["station_name"]), pa.string())
    table = append_or_replace(
        table,
        "station_coordinate_source",
        np.where(authoritative_key.notna(), "authoritative_station_metadata", "canonical_parquet"),
        pa.string(),
    )

    original_vs30 = table["Vs30"].to_numpy().astype(float)
    metadata_vs30 = pd.to_numeric(station_keys.map(station_maps["vs30_m_s"]), errors="coerce").to_numpy(float)
    resolved_vs30 = np.where(np.isfinite(metadata_vs30), metadata_vs30, original_vs30)
    counters["vs30_filled"] += int(np.sum(~np.isfinite(original_vs30) & np.isfinite(resolved_vs30)))
    counters["vs30_authoritative_rows"] += int(np.sum(np.isfinite(metadata_vs30)))
    table = append_or_replace(table, "Vs30", resolved_vs30, pa.float64())
    for field in STATION_PROVENANCE_FIELDS:
        values = station_keys.map(station_maps[field])
        if field == "vs30_source":
            values = values.where(np.isfinite(metadata_vs30), np.where(np.isfinite(original_vs30), "canonical parquet fallback", None))
        elif field == "vs30_match_method":
            values = values.where(np.isfinite(metadata_vs30), np.where(np.isfinite(original_vs30), "canonical_row_value_fallback", None))
        elif field == "vs30_confidence":
            values = values.where(np.isfinite(metadata_vs30), np.where(np.isfinite(original_vs30), "legacy_unspecified", None))
        if field.endswith("_km"):
            table = append_or_replace(table, field, pd.to_numeric(values, errors="coerce"), pa.float64())
        else:
            table = append_or_replace(table, field, values, pa.string())

    original_geology = table["geologic_description"].to_pandas()
    metadata_geology = station_keys.map(station_maps["geologic_description"])
    geology = metadata_geology.where(metadata_geology.notna(), original_geology)
    counters["geology_filled"] += int((original_geology.isna() & geology.notna()).sum())
    table = append_or_replace(table, "geologic_description", geology, pa.string())
    geology_source = station_keys.map(station_maps.get("geologic_description_source", {}))
    geology_source = geology_source.where(metadata_geology.notna(), np.where(original_geology.notna(), "canonical parquet fallback", None))
    table = append_or_replace(table, "geologic_description_source", geology_source, pa.string())

    station_region_values = station_keys.map(station_maps["region"])
    station_type_values = station_keys.map(station_maps["region_type"])
    event_region_values = event_ids.map(event_region_maps["region"])
    event_type_values = event_ids.map(event_region_maps["region_type"])
    for name, values in (
        ("station_region", station_region_values),
        ("station_region_type", station_type_values),
        ("station_geomorphology", station_keys.map(station_maps["geomorphology"])),
        ("event_region", event_region_values),
        ("event_region_type", event_type_values),
        ("event_geomorphology", event_ids.map(event_region_maps["geomorphology"])),
    ):
        table = append_or_replace(table, name, values, pa.string())
    table = append_or_replace(table, "station_region_overlap_count", pd.to_numeric(station_keys.map(station_maps["overlap_count"]), errors="coerce"), pa.int16())
    table = append_or_replace(table, "event_region_overlap_count", pd.to_numeric(event_ids.map(event_region_maps["overlap_count"]), errors="coerce"), pa.int16())
    table = append_or_replace(table, "region_source", np.repeat("canonical_regions_no_offshore.geojson point-in-polygon", len(table)), pa.string())
    table = append_or_replace(table, "region_type_version", np.repeat(region_version, len(table)), pa.string())
    for name, expected in (("Glendale", "Valley"), ("East LA", "Hills"), ("Riverside", "Hills")):
        counters[f"station_override_{name}"] += int(((station_region_values == name) & (station_type_values == expected)).sum())
        counters[f"event_override_{name}"] += int(((event_region_values == name) & (event_type_values == expected)).sum())

    basin_id = pd.to_numeric(station_keys.map(station_maps["residuals_2022_basin_id"]), errors="coerce")
    basin_label = station_keys.map(station_maps["residuals_2022_basin_label"])
    table = append_or_replace(table, "basin_id", basin_id, pa.int16())
    table = append_or_replace(table, "basin_label", basin_label, pa.string())
    basin_fields = {
        "basin_match_distance_km": ("residuals_2022_match_distance_km", pa.float64()),
        "basin_match_max_distance_km": ("residuals_2022_match_max_distance_km", pa.float64()),
        "basin_source_station_count": ("residuals_2022_source_station_count", pa.int16()),
        "basin_source_station_ids": ("residuals_2022_source_station_ids", pa.string()),
        "basin_source_station_names": ("residuals_2022_source_station_names", pa.string()),
        "basin_match_method": ("residuals_2022_match_method", pa.string()),
    }
    for output_name, (source_name, data_type) in basin_fields.items():
        values = station_keys.map(station_maps[source_name])
        if pa.types.is_integer(data_type) or pa.types.is_floating(data_type):
            values = pd.to_numeric(values, errors="coerce")
        table = append_or_replace(table, output_name, values, data_type)

    pair_index = pd.MultiIndex.from_arrays([event_ids, station_keys], names=psa_inventory.index.names)
    pair_values = psa_inventory.reindex(pair_index)
    counters["psa_inventory_rows"] += int(pair_values["component_basis"].notna().sum())
    for field in PSA_INVENTORY_FIELDS:
        values = pair_values[field].reset_index(drop=True)
        output_name = f"psa_{field}"
        if field in ("valid_component_count",):
            data_type = pa.int8()
        elif field in ("r_common_duration_s", "t_common_duration_s"):
            data_type = pa.float64()
        elif field in ("complete_rt", "strict_joint_qc_pass"):
            data_type = pa.bool_()
        else:
            data_type = pa.string()
        table = append_or_replace(table, output_name, values, data_type)
    table = append_or_replace(
        table,
        "psa_inventory_source",
        np.repeat("psa_event_station_inventory.csv", len(table)),
        pa.string(),
    )

    component_index = pd.MultiIndex.from_arrays(
        [event_ids, station_keys, keys["component"].astype(str), keys["model"].astype(str)],
        names=psa_wide.index.names,
    )
    component_values = psa_wide.reindex(component_index).reset_index(drop=True)
    status_columns = [column for column in component_values if column.startswith("psa_component_status_")]
    if status_columns:
        counters["psa_component_model_rows"] += int(component_values[status_columns[0]].notna().sum())
    for field in component_values.columns:
        values = component_values[field]
        if field.startswith("psa_meets_50s_duration_qc_"):
            data_type = pa.bool_()
        elif field.startswith("psa_component_status_") or field.startswith("psa_failure_reason_"):
            data_type = pa.string()
        else:
            data_type = pa.float64()
        table = append_or_replace(table, field, values, data_type)
    table = append_or_replace(
        table,
        "psa_value_source",
        np.repeat("psa_component_period_metrics.csv", len(table)),
        pa.string(),
    )

    fas_values = fas_wide.reindex(component_index).reset_index(drop=True)
    status_columns = [column for column in fas_values if column.startswith("fas_component_status_")]
    if status_columns:
        counters["fas_component_model_rows"] += int(fas_values[status_columns[0]].notna().sum())
    for field in fas_values.columns:
        data_type = pa.string() if field.startswith("fas_component_status_") else pa.float64()
        table = append_or_replace(table, field, fas_values[field], data_type)
    table = append_or_replace(
        table,
        "fas_value_source",
        np.repeat("fas_component_period_metrics.csv", len(table)),
        pa.string(),
    )

    # These assertions encode the "clearly fillable" audit: when a source value
    # exists for a row, the corresponding output must not remain null.
    counters["fillable_coordinate_violations"] += int(np.sum(np.isfinite(sta_lat) & ~np.isfinite(table["sta_lat"].to_numpy())))
    counters["fillable_distance_violations"] += int(np.sum(np.isfinite(sta_lat) & np.isfinite(sta_lon) & np.isfinite(event_lat) & np.isfinite(event_lon) & ~np.isfinite(distance)))
    counters["fillable_vs30_violations"] += int(np.sum(np.isfinite(metadata_vs30) & ~np.isfinite(resolved_vs30)))
    counters["fillable_basin_violations"] += int((basin_id.notna() & basin_label.isna()).sum())
    return table


def missing_classification(column: str) -> str:
    if column in {"distance_km", "azimuth_deg", "backazimuth_deg", "sta_lat", "sta_lon", "elev", "Vs30", "geologic_description", "station_region", "station_region_type", "station_geomorphology", "event_region", "event_region_type", "event_geomorphology", "basin_id", "basin_label"}:
        return "source-limited after all authoritative fills"
    if column == "period_s" or column.startswith("psa_") or column.startswith("fas_"):
        return "structural/not applicable at every canonical metric row"
    if column.startswith("phasenet_") or column.startswith("pick_") or column.startswith("obs_p_") or column.startswith("syn_p_"):
        return "metric- or workflow-specific"
    if column in {"value", "value_obs", "value_syn", "residual", "log2_residual", "task_id", "metric_group", "band"}:
        return "metric-specific"
    return "source/workflow-specific; no unambiguous fill source identified"


def write_audit_artifacts(
    output: Path,
    sources: dict[str, Path],
    source_rows: int,
    output_schema: pa.Schema,
    null_counts: Counter,
    counters: Counter,
    station_context: dict[str, dict[str, Any]],
    event_context: dict[str, dict[str, Any]],
    psa_inventory: pd.DataFrame,
    psa_periods: list[float],
    fas_periods: list[float],
    region_payload: dict[str, Any],
    observation_audit: dict[str, Any],
    event_metadata_audit: dict[str, Any],
) -> None:
    total_rows = counters["rows"]
    audit_rows = []
    for field in output_schema:
        missing = int(null_counts[field.name])
        audit_rows.append(
            {
                "column": field.name,
                "arrow_type": str(field.type),
                "missing_count": missing,
                "missing_rate": missing / total_rows if total_rows else math.nan,
                "audit_classification": "complete" if missing == 0 else missing_classification(field.name),
            }
        )
    audit_csv = output.with_name("authoritative_metrics_field_audit.csv")
    pd.DataFrame(audit_rows).to_csv(audit_csv, index=False)

    source_hashes = {name: {"path": str(path.resolve()), "sha256": sha256(path)} for name, path in sources.items()}
    event_metadata_conflicts = {
        field: int(sum(record.get("_conflicts", {}).get(field, 0) > 0 for record in event_context.values()))
        for field in EVENT_METADATA_FIELDS
    }
    manifest = {
        "artifact": str(output.resolve()),
        "artifact_sha256": sha256(output),
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "builder": str(Path(__file__).resolve()),
        "row_grain": "canonical metric row; exactly row-preserving",
        "removed_structurally_empty_columns": ["period_s"],
        "source_row_count": source_rows,
        "output_row_count": total_rows,
        "output_column_count": len(output_schema),
        "sources": source_hashes,
        "station_join": {
            "method": "authoritative station_key, then explicit canonical_station_aliases",
            "canonical_station_count": len(station_context),
            "matched_station_count": sum(record.get("authoritative_key") is not None for record in station_context.values()),
            "unmatched_station_count": sum(record.get("authoritative_key") is None for record in station_context.values()),
        },
        "distance_and_bearings": {
            "distance": "spherical haversine epicentral distance; Earth radius 6371.0088 km",
            "azimuth": "event-to-station initial bearing",
            "backazimuth": "station-to-event initial bearing (independently calculated)",
        },
        "vs30": {
            "authoritative_field": "vs30_m_s",
            "fallback": "existing canonical Vs30 only when authoritative vs30_m_s is unavailable",
            "provenance_fields": STATION_PROVENANCE_FIELDS,
        },
        "basin": {
            "basin_id_source": "residuals_2022_basin_id",
            "basin_label_source": "residuals_2022_basin_label",
            "reason": "these are the paired basin_id/basin_label fields in the requested station metadata",
        },
        "regions": {
            "method": "point-in-polygon; first feature in canonical GeoJSON order when polygons overlap",
            "canonical_version": region_payload.get("canonical_version"),
            "classification_revision": region_payload.get("classification_revision"),
        },
        "psa": {
            "inventory_pair_count": len(psa_inventory),
            "periods_s": psa_periods,
            "representation": "period-widened component/model columns to preserve canonical row count",
            "note": "The requested inventory supplies pair status and duration fields; numerical PSA values come from its sibling psa_component_period_metrics.csv.",
        },
        "fas": {
            "periods_s": fas_periods,
            "frequencies_hz": [1.0 / period for period in fas_periods],
            "units": "cm/s (acceleration Fourier amplitude spectrum)",
            "residual": "natural logarithm of observed FAS divided by model FAS",
            "representation": "period-widened component/model columns to preserve canonical row count",
            "cohort": "same complete-R/T event-station cohort as the corrected PSA product",
        },
        "observed_invariants": observation_audit,
        "event_metadata_invariants": {
            "selection_rule": "most frequent non-null value per event and field; USGS preferred to event.json for source; timestamps normalized to UTC ISO-8601",
            "events_with_multiple_source_values_by_field": event_metadata_conflicts,
            "authoritative_override": event_metadata_audit,
        },
        "audit_counters": dict(sorted(counters.items())),
        "field_audit": str(audit_csv.resolve()),
    }
    manifest_path = output.with_name("authoritative_metrics_manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    missing_station_keys = sorted(key for key, value in station_context.items() if value.get("authoritative_key") is None)
    coordinate_missing_keys = sorted(
        key for key, value in station_context.items()
        if pd.isna(value.get("sta_lat")) or pd.isna(value.get("sta_lon"))
    )
    fillable_violations = sum(value for key, value in counters.items() if key.startswith("fillable_") and key.endswith("_violations"))
    report = f"""# Authoritative metrics parquet audit

## Technical summary

`authoritative_metrics.parquet` preserves all **{total_rows:,}** canonical rows and contains **{len(output_schema)}** columns. The requested coordinate, Vs30, basin, PSA, FAS, and canonical-region enrichments were applied without changing row grain. The automated clear-fill audit found **{fillable_violations:,}** violations.

## Key findings

- **Geometry:** filled {counters['distance_filled']:,} previously missing distances and recomputed distance, azimuth, and true reverse backazimuth for every row with valid endpoint coordinates. {null_counts['distance_km']:,} rows remain without distance because an endpoint coordinate is unavailable.
- **Station coordinates:** filled {counters['sta_lat_filled']:,} missing latitude rows and {counters['sta_lon_filled']:,} missing longitude rows through authoritative station aliases.
- **Vs30:** filled {counters['vs30_filled']:,} previously missing row values; {counters['vs30_authoritative_rows']:,} rows now use the consolidated authoritative `vs30_m_s` value. {null_counts['Vs30']:,} rows remain source-limited.
- **Basins:** populated `basin_id` and `basin_label` for {total_rows - null_counts['basin_id']:,} rows from the paired residuals-2022 basin fields in the requested station inventory.
- **PSA:** matched inventory metadata to {counters['psa_inventory_rows']:,} canonical rows and component/model period values to {counters['psa_component_model_rows']:,} rows. Numerical PSA values cover periods {', '.join(f'{value:g}' for value in psa_periods)} s.
- **FAS:** matched component/model Fourier amplitude values and ln(observed/model) residuals to {counters['fas_component_model_rows']:,} canonical rows. Numerical FAS values cover periods {', '.join(f'{value:g}' for value in fas_periods)} s.
- **Regions:** reassigned station and event regions from the canonical GeoJSON. Glendale is Valley; East LA and Riverside are Hills wherever those polygons contain the endpoint.
- **Observed invariants:** resolved {observation_audit['keys_with_finite_value_obs']:,} model-free observed metric keys. The source contained {observation_audit['keys_with_cross_model_value_conflict']:,} cross-model value conflicts; all output model rows now use the same preferred observed value, and residuals were recomputed from it. CVM-SI supplied {observation_audit['preferred_cvmsi_keys']:,} keys and CVM-H supplied {observation_audit['fallback_cvmh_keys']:,} fallback keys.
- **Event metadata:** normalized each event to one shared location, origin time, magnitude, mechanism, depth, name, and source. Source/origin-format conflicts are retained in the manifest as counts, not as model-dependent row values.

## Scope, data, and definitions

- Grain: one input canonical metric row; no rows were appended or multiplied.
- Stations: {len(station_context):,} canonical station keys, of which {sum(value.get('authoritative_key') is not None for value in station_context.values()):,} matched the authoritative station inventory by exact key or its explicit canonical aliases.
- Events: {len(event_context):,} event identifiers.
- PSA inventory grain: event × station. Numerical PSA grain: event × station × component × model × oscillator period, widened into columns.
- Numerical FAS grain: event × station × component × model × Fourier period, widened into columns.

## Methodology and robustness checks

The builder performs a pre-scan to establish one coordinate record per station and event, validates uniqueness in every source join, resolves observed-only fields at event × station × component × passband × metric without `model`, then writes the output in bounded batches. CVM-SI is the preferred historical observed calculation because its source run is later and agrees with current direct reproduction; CVM-H is used only when CVM-SI has no finite observed value. Distance uses the haversine formula with a 6,371.0088 km mean Earth radius. Forward azimuth and backazimuth are calculated independently so backazimuth is not approximated as azimuth plus 180 degrees. Output row count is asserted equal to the source row count.

The complete per-column missingness audit is in `authoritative_metrics_field_audit.csv`. Fields that remain sparse are classified as source-limited, metric-specific, or structurally not applicable; no source-backed value tested by the clear-fill assertions was left blank.

## Limitations and remaining source gaps

- {len(coordinate_missing_keys):,} station keys still lack usable coordinates, so their geometry-derived fields cannot be calculated. Examples: {', '.join(coordinate_missing_keys[:12]) or 'none'}.
- {len(missing_station_keys):,} canonical station keys have no exact or explicit alias in the authoritative station inventory. Examples: {', '.join(missing_station_keys[:12]) or 'none'}.
- The requested PSA inventory contains status/duration fields but no numerical oscillator values; values were therefore sourced from the sibling `psa_component_period_metrics.csv` in the same validated product directory.
- PSA and FAS columns are intentionally null for rows whose component/model/pair has no corresponding spectral result. The structurally empty canonical `period_s` placeholder was removed because spectral periods are represented by named wide columns.
- The historical metric inputs did not record executable-environment and waveform-content hashes for every scalar calculation. The repair therefore selects one documented observed copy rather than averaging conflicting values; it does not claim that the discarded model-specific copy is independently reproducible.

## Recommended next steps

Use the manifest hashes when moving or publishing the parquet. Treat the remaining coordinate, Vs30, basin, and PSA gaps as source coverage gaps rather than values safe to infer. If new station metadata become available, rerun the tracked builder rather than patching the parquet manually.

## Further questions

The principal unresolved question is whether the unmatched station identifiers should receive new, independently verified aliases in the authoritative station inventory. This build does not infer such aliases from station code alone.
"""
    output.with_name("authoritative_metrics_audit.md").write_text(report, encoding="utf-8")


def main() -> None:
    args = parse_args()
    canonical = args.canonical.resolve()
    station_path = args.station_metadata.resolve()
    event_path = args.event_metadata.resolve()
    inventory_path = args.psa_inventory.resolve()
    component_path = (args.psa_component_metrics or inventory_path.with_name("psa_component_period_metrics.csv")).resolve()
    fas_component_path = args.fas_component_metrics.resolve()
    regions_path = args.regions.resolve()
    output = args.output.resolve()
    sources = {
        "canonical_parquet": canonical,
        "authoritative_station_metadata": station_path,
        "authoritative_event_metadata": event_path,
        "psa_event_station_inventory": inventory_path,
        "psa_component_period_metrics": component_path,
        "fas_component_period_metrics": fas_component_path,
        "canonical_regions_geojson": regions_path,
    }
    for name, path in sources.items():
        if not path.exists():
            raise FileNotFoundError(f"Missing {name}: {path}")
    if output.exists() and not args.overwrite:
        raise FileExistsError(f"Output exists; pass --overwrite to replace it: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".incomplete")
    if temporary.exists():
        temporary.unlink()

    station_metadata, aliases = load_station_metadata(station_path)
    parquet = pq.ParquetFile(canonical)
    source_rows = parquet.metadata.num_rows
    station_context, event_context = scan_context(parquet, aliases, station_metadata, args.batch_size)
    event_metadata_audit = apply_authoritative_event_metadata(event_context, event_path)
    regions, region_payload = load_regions(regions_path)
    add_spatial_context(station_context, event_context, regions)
    station_maps = metadata_maps(station_context, station_metadata)
    event_region_maps = event_maps(event_context)
    psa_inventory, psa_wide, psa_periods = load_psa(inventory_path, component_path)
    fas_wide, fas_periods = load_fas(fas_component_path)
    resolved_observations, observation_audit, observed_fields = load_observation_invariants(canonical)
    region_version = str(region_payload.get("canonical_version") or "unknown")

    counters: Counter = Counter()
    null_counts: Counter = Counter()
    writer: pq.ParquetWriter | None = None
    output_schema: pa.Schema | None = None
    try:
        for batch_number, batch in enumerate(parquet.iter_batches(batch_size=args.batch_size), start=1):
            table = augment_batch(
                batch,
                station_maps,
                event_region_maps,
                psa_inventory,
                psa_wide,
                fas_wide,
                resolved_observations,
                observed_fields,
                region_version,
                counters,
            )
            if writer is None:
                existing_metadata = dict(table.schema.metadata or {})
                existing_metadata.update(
                    {
                        b"spatial_vtk_artifact": b"authoritative_metrics",
                        b"spatial_vtk_builder": str(Path(__file__).resolve()).encode(),
                        b"spatial_vtk_created_utc": datetime.now(timezone.utc).isoformat().encode(),
                        b"spatial_vtk_source_sha256": sha256(canonical).encode(),
                    }
                )
                table = table.replace_schema_metadata(existing_metadata)
                output_schema = table.schema
                writer = pq.ParquetWriter(
                    temporary,
                    output_schema,
                    compression="zstd",
                    compression_level=6,
                    use_dictionary=True,
                    write_statistics=True,
                )
            else:
                table = table.replace_schema_metadata(output_schema.metadata)
                if table.schema != output_schema:
                    raise ValueError(f"Schema changed at batch {batch_number}")
            writer.write_table(table, row_group_size=args.batch_size)
            for field, column in zip(table.schema, table.columns):
                null_counts[field.name] += column.null_count
            print(json.dumps({"batch": batch_number, "rows_written": counters["rows"]}), flush=True)
    finally:
        if writer is not None:
            writer.close()

    if counters["rows"] != source_rows:
        raise RuntimeError(f"Row preservation failed: source={source_rows}, output={counters['rows']}")
    fillable_violations = sum(value for key, value in counters.items() if key.startswith("fillable_") and key.endswith("_violations"))
    if fillable_violations:
        raise RuntimeError(f"Clear-fill audit failed with {fillable_violations} violations")
    os.replace(temporary, output)
    written = pq.ParquetFile(output)
    if written.metadata.num_rows != source_rows:
        raise RuntimeError("Written parquet row count does not match the canonical source")
    if output_schema is None:
        raise RuntimeError("No output schema was produced")
    write_audit_artifacts(
        output,
        sources,
        source_rows,
        output_schema,
        null_counts,
        counters,
        station_context,
        event_context,
        psa_inventory,
        psa_periods,
        fas_periods,
        region_payload,
        observation_audit,
        event_metadata_audit,
    )
    print(json.dumps({"output": str(output), "rows": source_rows, "columns": len(output_schema), "sha256": sha256(output)}, indent=2))


if __name__ == "__main__":
    main()

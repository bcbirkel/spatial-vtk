from __future__ import annotations

import ast
import csv
import importlib
from pathlib import Path
import socket

import pandas as pd
import pytest

from spatial_vtk.config import SpatialVTKConfig, clear_active_config
from spatial_vtk.visualize.dashboard import (
    available_dashboard_value_columns,
    band_display_label,
    build_event_folium_map,
    build_metric_heatmap_figure,
    build_path_heatmap_figure,
    build_qc_histogram_figure,
    build_station_folium_map,
    build_streamlit_command,
    DashboardOutputReadiness,
    dashboard_chart_columns_or_message,
    dashboard_empty_rows_message,
    dashboard_map_readiness,
    dashboard_missing_columns_message,
    dashboard_output_namespace,
    dashboard_output_paths,
    dashboard_output_status_frame,
    dashboard_qc_trace_readiness_frame,
    dashboard_readiness_summary_frame,
    dashboard_ready_value,
    dashboard_summary_readiness_frame,
    dashboard_summary_table_contracts,
    dashboard_summary_table_paths,
    dashboard_value_columns_or_message,
    dashboard_value_column_families,
    display_table,
    filter_dashboard_metrics,
    filter_qc_dashboard_rows,
    metric_display_name,
    normalize_manual_review_queue,
    queue_to_csv_bytes,
    validate_dashboard_tables,
    validate_trace_qc_dashboard_table,
    write_manual_review_queue,
)
from spatial_vtk.visualize.dashboard.tables import build_dashboard_summaries
from spatial_vtk.visualize.dashboard.streamlit_metrics import _available_nonempty_value_columns
import spatial_vtk.visualize.dashboard.streamlit_metrics as streamlit_metrics
import spatial_vtk.visualize.dashboard.contracts as dashboard_contracts
import spatial_vtk.visualize.dashboard.export as dashboard_export
from spatial_vtk.visualize.dashboard.streamlit_metrics import _metrics_dashboard_startup_blocker
from spatial_vtk.visualize.dashboard.streamlit_metrics import _bounded_summary_display_frame
from spatial_vtk.visualize.dashboard.streamlit_metrics import _metric_dataset_readiness_message
from spatial_vtk.visualize.dashboard.streamlit_metrics import _metrics_dashboard_summary_display_limit
from spatial_vtk.visualize.dashboard.streamlit_metrics import _row_level_dataset_notice_message
from spatial_vtk.visualize.dashboard.streamlit_metrics import _select_readiness_columns
from spatial_vtk.visualize.dashboard.streamlit_metrics import METRIC_DATASET_READINESS_DISPLAY_COLUMNS
from spatial_vtk.visualize.dashboard.streamlit_metrics import SUMMARY_READINESS_DISPLAY_COLUMNS
from spatial_vtk.visualize.dashboard.streamlit_metrics import _summary_readiness_message
from spatial_vtk.visualize.dashboard.streamlit_qc import _qc_chart_columns_or_message
from spatial_vtk.visualize.dashboard.streamlit_qc import _qc_dashboard_startup_blocker
from spatial_vtk.visualize.dashboard.streamlit_qc import _qc_download_limit_message
from spatial_vtk.visualize.dashboard.streamlit_qc import _qc_row_limit_message
from spatial_vtk.visualize.dashboard.streamlit_qc import _qc_dashboard_download_limit
from spatial_vtk.visualize.dashboard.streamlit_qc import _qc_dashboard_row_limit
from spatial_vtk.visualize.dashboard.streamlit_qc import _qc_loaded_row_summary
from spatial_vtk.visualize.dashboard.streamlit_qc import _select_qc_readiness_columns
import spatial_vtk.visualize.dashboard.streamlit_qc as streamlit_qc
import spatial_vtk.visualize.dashboard.launch as dashboard_launch
from spatial_vtk.visualize.dashboard.launch import _raise_if_port_in_use
import spatial_vtk.visualize.qc.overview as qc_overview
from spatial_vtk.visualize.qc.overview import load_trace_qc_summary
from spatial_vtk.visualize.selection import FigureSelection, configured_band_options


def _metric_rows() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "model": ["m1", "m1", "m2", "m2"],
            "metric": ["PGA", "PGA", "PGA", "PGA"],
            "band": ["2-4", "2-4", "2-4", "2-4"],
            "component": ["R", "T", "R", "T"],
            "station": ["STA1", "STA2", "STA1", "STA2"],
            "event_id": ["ev1", "ev1", "ev2", "ev2"],
            "sta_lat": [34.0, 34.1, 34.0, 34.1],
            "sta_lon": [-118.1, -118.2, -118.1, -118.2],
            "event_lat": [33.9, 33.9, 34.2, 34.2],
            "event_lon": [-118.3, -118.3, -117.9, -117.9],
            "distance_km": [10.0, 20.0, 30.0, 40.0],
            "azimuth_deg": [45.0, 90.0, 135.0, 180.0],
            "Vs30": [350.0, 500.0, 350.0, 500.0],
            "value_obs": [2.0, 3.0, 2.5, 3.5],
            "value_syn": [1.0, 4.0, 2.0, 2.5],
            "residual": [1.0, -1.0, 0.5, 1.0],
            "log2_residual": [1.0, -0.415, 0.322, 0.485],
            "ln_residual": [0.693, -0.288, 0.223, 0.336],
            "anderson_2004_gof": [8.0, 7.0, 9.0, 6.0],
            "olsen_mayhew_gof": [80.0, 70.0, 90.0, 60.0],
            "score": [0.8, 0.7, 0.9, 0.6],
        }
    )


def _qc_rows() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "event_id": ["ev1", "ev1", "ev2"],
            "station": ["STA1", "STA1", "STA2"],
            "component": ["R", "T", "R"],
            "network": ["CI", "CI", "CI"],
            "station_family": ["broadband", "broadband", "strong_motion"],
            "magnitude": [4.0, 4.0, 5.0],
            "distance_km": [20.0, 20.0, 50.0],
            "event_date": ["2026-01-01", "2026-01-01", "2026-01-02"],
            "raw_peak_abs": [1.0, 2.0, 3.0],
            "band_peak_abs_2_4s": [0.5, 0.8, 1.2],
            "energy_frac_2_4s": [0.2, 0.3, 0.4],
            "dominant_band_label": ["2-4", "2-4", "4-8"],
            "metadata_warning": ["", "timing", ""],
            "event_lat": [34.0, 34.0, 34.1],
            "event_lon": [-118.0, -118.0, -118.2],
            "station_lat": [34.2, 34.2, 34.3],
            "station_lon": [-118.4, -118.4, -118.5],
            "source_context_count": [1, 1, 2],
            "source_contexts": ["example", "example", "example2"],
        }
    )


def test_dashboard_summaries_preserve_transform_columns():
    summaries = validate_dashboard_tables(build_dashboard_summaries(_metric_rows(), hex_dist=10.0, hex_az=45.0))
    station = summaries["station_rollup"]
    columns = available_dashboard_value_columns(station)
    assert "med_value_obs" in columns
    assert "med_log2_residual" in columns
    assert "med_anderson_2004_gof" in columns
    assert "med_olsen_mayhew_gof" in columns
    assert "component" in station.columns


def test_dashboard_summaries_report_contribution_and_coverage_counts():
    """Dashboard summaries should expose the rows/events/stations behind aggregates."""

    rows = pd.DataFrame(
        {
            "model": ["m1", "m1", "m1", "m1"],
            "metric": ["PGA", "PGA", "PGA", "PGA"],
            "band": ["1-2 sec", "1-2 sec", "1-2 sec", "1-2 sec"],
            "component": ["R", "R", "R", "R"],
            "station": ["STA1", "STA1", "STA2", "STA2"],
            "event_id": ["ev1", "ev2", "ev1", "ev3"],
            "sta_lat": [34.0, 34.0, 34.2, 34.2],
            "sta_lon": [-118.0, -118.0, -118.2, -118.2],
            "event_lat": [33.9, 34.1, 33.9, 34.3],
            "event_lon": [-118.3, -118.1, -118.3, -117.9],
            "distance_km": [12.0, 18.0, 15.0, 19.0],
            "azimuth_deg": [41.0, 42.0, 43.0, 44.0],
            "log2_residual": [0.5, 1.0, -0.5, 0.25],
        }
    )

    summaries = validate_dashboard_tables(build_dashboard_summaries(rows, hex_dist=10.0, hex_az=10.0))

    model_row = summaries["model_metric_band"].iloc[0]
    assert model_row["n"] == 4
    assert model_row["event_count"] == 3
    assert model_row["station_count"] == 2

    station_rollup = summaries["station_rollup"].set_index("station")
    assert station_rollup.loc["STA1", "n"] == 2
    assert station_rollup.loc["STA1", "event_count"] == 2
    assert station_rollup.loc["STA2", "n"] == 2
    assert station_rollup.loc["STA2", "event_count"] == 2

    event_rollup = summaries["event_rollup"].set_index("event_id")
    assert event_rollup.loc["ev1", "n"] == 2
    assert event_rollup.loc["ev1", "station_count"] == 2
    assert event_rollup.loc["ev2", "station_count"] == 1

    # Path bins use distance/azimuth recomputed from event and station coordinates,
    # so these four paths land in separate bins; counts still cover every row.
    path_hex = summaries["path_hex"]
    assert int(path_hex["n"].sum()) == 4
    assert (path_hex["event_count"] >= 1).all()
    assert (path_hex["station_count"] >= 1).all()
    assert (path_hex["event_count"] <= path_hex["n"]).all()


def test_dashboard_output_helpers_use_configured_roots(tmp_path):
    config_path = tmp_path / "spatial-vtk.yaml"
    config_path.write_text(
        f"""
project:
  root_dir: {tmp_path}
outputs:
  tables: outputs/tables
  dashboards: outputs/dashboards
""",
        encoding="utf-8",
    )
    clear_active_config()

    paths = dashboard_output_paths(cfg=config_path)
    namespace = dashboard_output_namespace(cfg=config_path)
    assert paths["metrics_long_path"] == tmp_path / "outputs" / "tables" / "metrics_long.parquet"
    assert namespace.metrics_long_path == paths["metrics_long_path"]
    assert paths["metrics_dashboard_root"] == tmp_path / "outputs" / "dashboards" / "metrics_dashboard"
    assert namespace.metrics_dashboard_root == paths["metrics_dashboard_root"]
    assert paths["dashboard_summary_root"] == tmp_path / "outputs" / "dashboards" / "dashboard_summaries"
    assert namespace.dashboard_summary_root == paths["dashboard_summary_root"]
    assert paths["station_rollup_summary_path"] == tmp_path / "outputs" / "dashboards" / "dashboard_summaries" / "station_rollup.parquet"
    assert paths["qc_trace_summary_path"] == tmp_path / "outputs" / "tables" / "qc_trace_summary.csv"

    existing = paths["dashboard_summary_root"] / "station_rollup.csv"
    existing.write_text("station,model,metric,band,n\nSTA,m1,PGA,1-2 sec,1\n", encoding="utf-8")
    ready_summary = paths["dashboard_summary_root"] / "model_metric_band.csv"
    ready_summary.write_text("model,metric,band,n,med_log2_residual\nm1,PGA,1-2 sec,1,0.25\n", encoding="utf-8")
    summary_paths = dashboard_summary_table_paths(paths["dashboard_summary_root"])
    assert summary_paths["station_rollup_summary_path"] == existing
    paths["metrics_dashboard_root"].mkdir(parents=True, exist_ok=True)

    status = dashboard_output_status_frame(cfg=config_path)
    assert "name" in status.columns
    assert "artifact_role" in status.columns
    assert "artifact_label" in status.columns
    assert "resolved_path" in status.columns
    assert "suggested_action" in status.columns
    assert "metrics_dashboard_root" in set(status["name"])
    assert "qc_trace_summary_path" in set(status["name"])
    assert "path_hex_summary_path" in set(status["name"])
    assert "dashboard_tabs" in status.columns
    metrics_dataset_status = status.loc[status["name"].eq("metrics_dashboard_root")].iloc[0]
    assert metrics_dataset_status["artifact_role"] == "dashboard_dataset"
    assert metrics_dataset_status["artifact_label"] == "metrics dashboard row dataset"
    assert metrics_dataset_status["resolved_path"] == metrics_dataset_status["path"]
    assert metrics_dataset_status["dashboard_table"] == "metrics_dashboard_dataset"
    assert metrics_dataset_status["dashboard_tabs"] == "Overview, Compare Models, Stations, Events, Paths"
    assert metrics_dataset_status["ready"] is False
    assert metrics_dataset_status["readiness"] == "missing_dataset_files"
    assert metrics_dataset_status["file_count"] == 0
    assert "recognized files" in metrics_dataset_status["message"]
    assert "Step 7 dashboard workflow" in metrics_dataset_status["suggested_action"]

    station_status = status.loc[status["name"].eq("station_rollup_summary_path")].iloc[0]
    assert station_status["artifact_role"] == "dashboard_summary_table"
    assert station_status["artifact_label"] == "station_rollup dashboard summary table"
    assert station_status["resolved_path"] == station_status["path"]
    assert station_status["dashboard_table"] == "station_rollup"
    assert station_status["dashboard_tabs"] == "Stations"
    assert "station" in station_status["required_columns"]
    assert station_status["ready"] is False
    assert station_status["readiness"] == "no_value_data"
    assert station_status["row_count"] == 1
    assert "finite dashboard value" in station_status["message"]
    assert station_status["map_ready"] is False
    assert "coordinate columns" in station_status["map_message"]
    assert "rebuild station_rollup" in station_status["suggested_action"]

    pd.DataFrame(
        {
            "model": ["m1"],
            "metric": ["PGA"],
            "band": ["1-2 sec"],
            "log2_residual": [0.25],
        }
    ).to_parquet(paths["metrics_dashboard_root"] / "metrics_long.parquet", index=False)
    status_with_dataset = dashboard_output_status_frame(cfg=config_path)
    ready_dataset_status = status_with_dataset.loc[status_with_dataset["name"].eq("metrics_dashboard_root")].iloc[0]
    assert ready_dataset_status["ready"] is True
    assert ready_dataset_status["readiness"] == "ready"
    assert ready_dataset_status["file_count"] == 1
    assert ready_dataset_status["row_count"] == 1
    assert ready_dataset_status["value_columns"] == "log2_residual"
    assert ready_dataset_status["value_families"] == "residual"
    assert ready_dataset_status["suggested_action"] == ""

    model_status = status.loc[status["name"].eq("model_metric_band_summary_path")].iloc[0]

    assert model_status["ready"] is True
    assert model_status["readiness"] == "ready"
    assert model_status["nonempty_value_columns"] == "med_log2_residual"
    assert model_status["value_families"] == "residual"
    assert model_status["nonempty_value_families"] == "residual"

    missing_status = status.loc[status["name"].eq("path_hex_summary_path")].iloc[0]
    assert missing_status["ready"] is False
    assert missing_status["readiness"] == "missing"
    assert "dist_bin_km" in missing_status["missing_columns"]

    qc_status = status.loc[status["name"].eq("qc_trace_summary_path")].iloc[0]
    assert qc_status["artifact_role"] == "qc_table"
    assert qc_status["artifact_label"] == "QC trace-summary table"
    assert qc_status["dashboard_table"] == "qc_trace_summary"
    assert qc_status["dashboard_tabs"] == "QC Overview, Charts, Review Queue"
    assert qc_status["ready"] is False
    assert qc_status["readiness"] == "missing"
    assert "event_id" in qc_status["required_columns"]
    assert "Step 2 QC workflow" in qc_status["suggested_action"]

    summary = dashboard_readiness_summary_frame(cfg=config_path)
    assert "artifact" in summary.columns
    assert "artifact_role" in summary.columns
    assert "artifact_label" in summary.columns
    assert "dashboard_table" in summary.columns
    assert "required_columns" in summary.columns
    assert "missing_columns" in summary.columns
    assert "missing_map_columns" in summary.columns
    assert "tab_ready" in summary.columns
    assert "tab_message" in summary.columns
    assert "value_columns" in summary.columns
    assert "nonempty_value_columns" in summary.columns
    assert "resolved_path" in summary.columns
    assert "suggested_action" in summary.columns
    labels = set(summary["artifact_label"])
    assert "metrics_long source table" in labels
    assert "metrics dashboard row dataset" in labels
    assert "station_rollup dashboard summary table" in labels
    assert "QC trace-summary table" in labels

    summary_by_item = summary.set_index("item")
    assert "metrics_long_path" not in summary_by_item.index
    assert summary_by_item.loc["metrics_long source table", "artifact"] == "metrics_long"
    assert summary_by_item.loc["metrics_long source table", "artifact_label"] == "metrics_long source table"
    assert summary_by_item.loc["metrics_long source table", "message"] == "metrics_long source table is missing."
    assert summary_by_item.loc["metrics_dashboard_dataset", "artifact"] == "metrics_dashboard"
    assert summary_by_item.loc["station_rollup", "dashboard_table"] == "station_rollup"
    assert summary_by_item.loc["station_rollup", "artifact"] == "station_rollup_summary"
    assert "station" in summary_by_item.loc["station_rollup", "required_columns"]
    assert "coordinate columns" in summary_by_item.loc["station_rollup", "map_message"]
    assert "sta_lat" in summary_by_item.loc["station_rollup", "missing_map_columns"]
    assert summary_by_item.loc["station_rollup", "tab_ready"] is False
    assert summary_by_item.loc["station_rollup", "tab_message"] == summary_by_item.loc["station_rollup", "message"]
    assert summary_by_item.loc["model_metric_band", "value_columns"] == "med_log2_residual"
    assert summary_by_item.loc["model_metric_band", "nonempty_value_columns"] == "med_log2_residual"
    assert "dist_bin_km" in summary_by_item.loc["path_hex", "missing_columns"]
    assert "event_id" in summary_by_item.loc["qc_trace_summary", "missing_columns"]

    summary_display = _select_readiness_columns(summary, SUMMARY_READINESS_DISPLAY_COLUMNS)
    assert "artifact_label" in summary_display.columns
    assert "dashboard_table" in summary_display.columns
    assert "required_columns" in summary_display.columns
    assert "optional_columns" in summary_display.columns
    assert "map_coordinate_columns" in summary_display.columns
    assert "missing_columns" in summary_display.columns
    assert "missing_map_columns" in summary_display.columns
    assert "tab_ready" in summary_display.columns
    assert "tab_message" in summary_display.columns
    assert "status_reason" in summary_display.columns
    assert "value_columns" in summary_display.columns
    assert "nonempty_value_families" in summary_display.columns
    assert "nonempty_value_columns" in summary_display.columns
    assert "suggested_action" in summary_display.columns
    assert "resolved_path" in summary_display.columns
    assert "path" not in summary_display.columns
    assert "station_rollup dashboard summary table" in set(summary_display["artifact_label"])
    station_display = summary_display.loc[summary_display["dashboard_table"].eq("station_rollup")].iloc[0]
    assert "period_s" in station_display["optional_columns"]
    assert "sta_lon" in station_display["map_coordinate_columns"]
    assert "sta_lat" in station_display["map_coordinate_columns"]
    metric_display = _select_readiness_columns(status_with_dataset, METRIC_DATASET_READINESS_DISPLAY_COLUMNS)
    assert "artifact_label" in metric_display.columns
    assert "status_reason" in metric_display.columns
    assert "value_families" in metric_display.columns
    assert "optional_columns" in metric_display.columns
    assert "suggested_action" in metric_display.columns
    assert "resolved_path" in metric_display.columns
    assert "path" not in metric_display.columns
    assert "metrics dashboard row dataset" in set(metric_display["artifact_label"])
    assert "QC trace-summary table is missing" in qc_status["message"]

    readiness = dashboard_summary_readiness_frame(paths["dashboard_summary_root"])
    assert set(readiness["dashboard_table"]) == {"model_metric_band", "station_rollup", "event_rollup", "path_hex"}
    assert readiness.loc[readiness["dashboard_table"].eq("model_metric_band"), "ready"].iloc[0] is True
    assert readiness.loc[readiness["dashboard_table"].eq("model_metric_band"), "status_reason"].iloc[0] == "ready"
    assert _metrics_dashboard_startup_blocker(readiness) is None

    blocked = readiness.copy()
    blocked.loc[blocked["dashboard_table"].eq("model_metric_band"), "ready"] = False
    blocked.loc[blocked["dashboard_table"].eq("model_metric_band"), "message"] = "model table is empty"
    assert _metrics_dashboard_startup_blocker(blocked) == "model table is empty"

    contracts = dashboard_summary_table_contracts()
    assert set(contracts["table"]) == {"model_metric_band", "station_rollup", "event_rollup", "path_hex"}
    assert "Compare Models" in contracts.loc[contracts["table"].eq("model_metric_band"), "tabs"].iloc[0]
    assert "oscillator-period" in contracts.loc[contracts["table"].eq("model_metric_band"), "purpose"].iloc[0]
    station_contract = contracts.loc[contracts["table"].eq("station_rollup")].iloc[0]
    event_contract = contracts.loc[contracts["table"].eq("event_rollup")].iloc[0]
    assert "sta_lon" in station_contract["map_coordinate_columns"]
    assert "sta_lat" in station_contract["map_coordinate_columns"]
    assert "event_lon" in event_contract["map_coordinate_columns"]
    assert "event_lat" in event_contract["map_coordinate_columns"]
    assert "Vs30" in station_contract["optional_columns"]

    station_map_status = dashboard_map_readiness(
        pd.DataFrame({"station": ["STA"], "model": ["m1"], "metric": ["PGA"], "band": ["1-2 sec"], "n": [1], "med_log2_residual": [0.1]}),
        "station_rollup",
    )
    assert station_map_status["ready"] is False
    assert "longitude" in station_map_status["missing_columns"]


def test_dashboard_summary_readiness_uses_chunked_projected_scans(tmp_path, monkeypatch):
    """Summary readiness should not materialize full value or coordinate tables."""

    summary_root = tmp_path / "dashboard_summaries"
    summary_root.mkdir()
    pd.DataFrame(
        {
            "model": ["m1"],
            "metric": ["PGA"],
            "band": ["1-2 sec"],
            "n": [2],
            "med_log2_residual": [0.25],
        }
    ).to_csv(summary_root / "model_metric_band.csv", index=False)
    pd.DataFrame(
        {
            "station": ["STA1", "STA2"],
            "model": ["m1", "m1"],
            "metric": ["PGA", "PGA"],
            "band": ["1-2 sec", "1-2 sec"],
            "n": [1, 1],
            "sta_lon": [-118.1, -118.2],
            "sta_lat": [34.0, 34.1],
            "med_log2_residual": [0.1, 0.2],
        }
    ).to_csv(summary_root / "station_rollup.csv", index=False)

    def fail_full_projected_read(*args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        raise AssertionError("readiness should use chunked projected scans")

    monkeypatch.setattr(dashboard_contracts, "_read_dashboard_table_columns", fail_full_projected_read)

    readiness = dashboard_summary_readiness_frame(summary_root)
    station = readiness.loc[readiness["dashboard_table"].eq("station_rollup")].iloc[0]

    assert station["ready"] is True
    assert station["map_ready"] is True
    assert station["nonempty_value_columns"] == "med_log2_residual"
    assert station["nonempty_value_families"] == "residual"
    assert "Vs30" in station["optional_columns"]
    assert "sta_lon" in station["map_coordinate_columns"]


def test_dashboard_value_column_families_are_schema_level_status():
    """Dashboard readiness should expose which metric value families are present."""

    families = dashboard_value_column_families(
        [
            "value_obs",
            "mean_value_syn",
            "med_log2_residual",
            "anderson_2004_gof",
            "med_score",
            "median_value",
            "not_a_metric",
        ]
    )

    assert families == ("residual", "score/gof", "observed", "synthetic", "metric value")


def test_filtered_dashboard_summary_loader_filters_without_full_table_read(tmp_path, monkeypatch):
    """Optional dashboard summaries should be loadable by filter in chunks."""

    summary_root = tmp_path / "dashboard_summaries"
    summary_root.mkdir()
    pd.DataFrame(
        {
            "station": ["STA1", "STA2", "STA3"],
            "model": ["m1", "m1", "m2"],
            "metric": ["PGA", "PGV", "PGA"],
            "band": ["1-2 sec", "1-2 sec", "2-3 sec"],
            "component": ["R", "R", "T"],
            "n": [4, 5, 6],
            "sta_lon": [-118.0, -118.1, -118.2],
            "sta_lat": [34.0, 34.1, 34.2],
            "med_log2_residual": [0.1, 0.2, 0.3],
        }
    ).to_csv(summary_root / "station_rollup.csv", index=False)

    def fail_full_read(*args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        raise AssertionError("filtered optional summaries should use chunked reads")

    monkeypatch.setattr(dashboard_contracts, "read_dashboard_table", fail_full_read)

    filtered = dashboard_contracts.load_filtered_dashboard_summary_table(
        summary_root,
        "station_rollup",
        models=("m1",),
        metric="PGA",
        bands=("1-2 sec",),
        component="R",
        value_column="med_log2_residual",
        chunksize=1,
    )

    assert filtered["station"].tolist() == ["STA1"]
    assert filtered["med_log2_residual"].tolist() == [0.1]


def test_metrics_dashboard_row_level_loader_uses_selected_filters(monkeypatch):
    """Row-level dashboard loads should be scoped to the active UI filters."""

    captured = {}

    def fake_load(
        metrics_dataset_dir,
        columns,
        models,
        metric,
        bands,
        periods_s,
        component,
        distance_range_km,
        vs30_range,
        max_rows,
    ):  # noqa: ANN001
        captured["metrics_dataset_dir"] = metrics_dataset_dir
        captured["columns"] = columns
        captured["models"] = models
        captured["metric"] = metric
        captured["bands"] = bands
        captured["periods_s"] = periods_s
        captured["component"] = component
        captured["distance_range_km"] = distance_range_km
        captured["vs30_range"] = vs30_range
        captured["max_rows"] = max_rows
        return pd.DataFrame({"model": ["m1"], "metric": ["PGA"], "band": ["1-2 sec"], "log2_residual": [0.25]})

    monkeypatch.setattr(streamlit_metrics, "_load_long_metrics_cached", fake_load)

    columns = streamlit_metrics._row_level_columns_for_selection("log2_residual")
    rows = streamlit_metrics._try_load_filtered_long_metrics(
        "/tmp/dashboard_metrics",
        columns=columns,
        models=["m1"],
        metric="PGA",
        bands=["1-2 sec"],
        periods_s=[1.0],
        component="R",
        distance_range_km=(10.0, 50.0),
        vs30_range=(250.0, 760.0),
        max_rows=1234,
    )

    assert rows["log2_residual"].tolist() == [0.25]
    assert captured["metrics_dataset_dir"] == "/tmp/dashboard_metrics"
    assert captured["models"] == ("m1",)
    assert captured["metric"] == "PGA"
    assert captured["bands"] == ("1-2 sec",)
    assert captured["periods_s"] == (1.0,)
    assert captured["component"] == "R"
    assert captured["distance_range_km"] == (10.0, 50.0)
    assert captured["vs30_range"] == (250.0, 760.0)
    assert captured["max_rows"] == 1234
    assert "log2_residual" in captured["columns"]
    assert "event_id" in captured["columns"]
    assert "unused_payload" not in captured["columns"]


def test_metrics_dashboard_filtered_summary_explains_blank_tabs():
    """Metrics Data Status should expose current-filter row counts by tab."""

    heat = pd.DataFrame(
        {
            "model": ["m1"],
            "metric": ["PGA"],
            "band": ["1-2 sec"],
            "event_count": [2],
            "station_count": [3],
            "med_log2_residual": [0.1],
        }
    )
    stations = pd.DataFrame(
        {
            "station": ["STA1", "STA2"],
            "model": ["m1", "m1"],
            "metric": ["PGA", "PGA"],
            "med_log2_residual": [0.1, 0.2],
        }
    )
    events = pd.DataFrame(columns=["event_id", "model", "metric", "med_log2_residual"])
    paths = pd.DataFrame({"model": ["m1"], "metric": ["PGA"], "dist_bin_km": [10.0], "az_bin_deg": [45.0]})

    summary = streamlit_metrics._dashboard_filtered_row_summary(
        heat=heat,
        stations=stations,
        events=events,
        paths=paths,
        rows=None,
    ).set_index("dashboard_tab")

    assert summary.loc["Overview / Compare Models", "row_count"] == 1
    assert summary.loc["Stations", "station_count"] == 2
    assert summary.loc["Events", "row_count"] == 0
    assert summary.loc["Events", "message"] == "No rows match the current filters."
    assert summary.loc["Distributions", "dashboard_table"] == "metrics_dashboard_dataset"
    assert "not loaded" in summary.loc["Distributions", "message"]


def test_metrics_dashboard_filtered_summary_uses_readiness_for_skipped_tabs():
    """Data Status should report readiness causes for skipped optional summaries."""

    readiness = pd.DataFrame(
        {
            "dashboard_table": ["station_rollup", "event_rollup", "path_hex"],
            "dashboard_tabs": ["Stations", "Events", "Paths"],
            "ready": [False, True, pd.NA],
            "message": ["station_rollup summary file is missing.", "event_rollup summary is ready.", ""],
        }
    )

    summary = streamlit_metrics._dashboard_filtered_row_summary(
        heat=pd.DataFrame({"model": ["m1"], "metric": ["PGA"]}),
        stations=pd.DataFrame(columns=["station", "model", "metric"]),
        events=pd.DataFrame(columns=["event_id", "model", "metric"]),
        paths=pd.DataFrame(columns=["model", "metric", "dist_bin_km", "az_bin_deg"]),
        rows=None,
        readiness=readiness,
    ).set_index("dashboard_tab")

    assert summary.loc["Stations", "message"] == "station_rollup summary file is missing."
    assert summary.loc["Events", "message"] == "No rows match the current filters."
    assert summary.loc["Paths", "message"] == "path_hex summary is not ready for Paths. Rebuild dashboard summaries for this run."


def test_metrics_dashboard_filtered_summary_reports_metric_dataset_readiness():
    """Data Status should report why row-level distributions are unavailable."""

    metric_dataset_readiness = pd.DataFrame(
        {
            "name": ["metrics_long"],
            "ready": [False],
            "readiness": ["missing_dataset_files"],
            "message": ["Dashboard metric dataset contains no recognized files."],
        }
    )

    summary = streamlit_metrics._dashboard_filtered_row_summary(
        heat=pd.DataFrame({"model": ["m1"], "metric": ["PGA"]}),
        stations=pd.DataFrame({"station": ["STA1"], "model": ["m1"], "metric": ["PGA"]}),
        events=pd.DataFrame({"event_id": ["ev1"], "model": ["m1"], "metric": ["PGA"]}),
        paths=pd.DataFrame({"model": ["m1"], "metric": ["PGA"], "dist_bin_km": [10.0], "az_bin_deg": [45.0]}),
        rows=None,
        metric_dataset_readiness=metric_dataset_readiness,
    ).set_index("dashboard_tab")

    assert summary.loc["Distributions", "message"] == "Dashboard metric dataset contains no recognized files."


def test_dashboard_qc_trace_readiness_is_bounded_and_schema_aware(tmp_path):
    ready_path = tmp_path / "qc_trace_summary.csv"
    ready_path.write_text("event_id,station,component,qc_status\nev1,STA,R,pass\n", encoding="utf-8")

    ready = dashboard_qc_trace_readiness_frame(ready_path)
    ready_row = ready.iloc[0]
    assert ready_row["ready"] is True
    assert ready_row["readiness"] == "ready"
    assert ready_row["row_count"] == 1
    assert ready_row["dashboard_table"] == "qc_trace_summary"

    missing_column_path = tmp_path / "bad_qc_trace_summary.csv"
    missing_column_path.write_text("event_id,component\nev1,R\n", encoding="utf-8")

    missing_column = dashboard_qc_trace_readiness_frame(missing_column_path)
    missing_row = missing_column.iloc[0]
    assert missing_row["ready"] is False
    assert missing_row["readiness"] == "missing_columns"
    assert missing_row["status_reason"] == "missing_columns"
    assert missing_row["row_count"] == 1
    assert missing_row["missing_columns"] == "station"


def test_dashboard_output_readiness_status_frame_preserves_detailed_reason():
    readiness = DashboardOutputReadiness(
        should_run=True,
        reason="missing_outputs",
        message="Dashboard summaries need to be rebuilt.",
        input_status=pd.DataFrame(),
        metrics_status=pd.DataFrame(),
        summary_status=pd.DataFrame(
            [
                {
                    "name": "station_rollup_summary_path",
                    "artifact_role": "dashboard_summary_table",
                    "artifact_label": "station_rollup dashboard summary table",
                    "dashboard_table": "station_rollup",
                    "ready": False,
                    "readiness": "missing_columns",
                    "message": "station_rollup summary is missing required columns: sta_lon.",
                }
            ]
        ),
    )

    status = readiness.status_frame().iloc[0]

    assert status["readiness"] == "missing_columns"
    assert status["status_reason"] == "missing_columns"
    assert status["message"] == "station_rollup summary is missing required columns: sta_lon."


def test_qc_dashboard_preflights_trace_summary_before_full_load(tmp_path, monkeypatch):
    """QC dashboard startup should block schema-bad inputs before full table reads."""

    missing_column_path = tmp_path / "bad_qc_trace_summary.csv"
    missing_column_path.write_text("event_id,component\nev1,R\n", encoding="utf-8")
    calls: list[tuple[str, tuple[str, ...]]] = []

    class FakeStreamlit:
        query_params: dict[str, str] = {}

        def __init__(self) -> None:
            self.warnings: list[str] = []
            self.frames: list[pd.DataFrame] = []

        def set_page_config(self, **kwargs):  # noqa: ANN001, ANN003
            return None

        def title(self, text):  # noqa: ANN001
            return None

        def info(self, text):  # noqa: ANN001
            return None

        def warning(self, text):  # noqa: ANN001
            self.warnings.append(str(text))

        def error(self, text):  # noqa: ANN001
            raise AssertionError(f"unexpected Streamlit error: {text}")

        def dataframe(self, frame, **kwargs):  # noqa: ANN001, ANN003
            self.frames.append(frame)

    fake_st = FakeStreamlit()

    def fail_if_loaded(path: str) -> pd.DataFrame:
        calls.append(path)
        raise AssertionError("full trace summary loader should not run for schema-bad input")

    monkeypatch.setenv("SVTK_TRACE_SUMMARY", str(missing_column_path))
    monkeypatch.delenv("SVTK_CONFIG_FILE", raising=False)
    monkeypatch.setattr(streamlit_qc, "st", fake_st)
    monkeypatch.setattr(streamlit_qc, "_load_trace_summary_cached", fail_if_loaded)

    streamlit_qc.main()

    assert calls == []
    assert len(fake_st.warnings) == 1
    assert "not ready" in fake_st.warnings[0]
    assert "station" in fake_st.warnings[0]
    assert fake_st.frames
    assert fake_st.frames[0].loc[0, "Readiness"] == "missing_columns"
    assert fake_st.frames[0].loc[0, "Missing Columns"] == "station"


def test_qc_dashboard_startup_blocker_uses_readiness_message(tmp_path):
    """QC dashboard blocker should expose the bounded readiness message."""

    missing_column_path = tmp_path / "bad_qc_trace_summary.csv"
    missing_column_path.write_text("event_id,component\nev1,R\n", encoding="utf-8")
    readiness = dashboard_qc_trace_readiness_frame(missing_column_path)

    message = _qc_dashboard_startup_blocker(readiness)

    assert message is not None
    assert "station" in message


def test_qc_dashboard_readiness_display_columns_are_bounded():
    """QC status displays should not expose unrelated wide-table columns."""

    readiness = pd.DataFrame(
        {
            "artifact_label": ["QC trace-summary table"],
            "dashboard_table": ["qc_trace_summary"],
            "ready": [True],
            "readiness": ["ready"],
            "row_count": [3],
            "missing_columns": [""],
            "message": ["QC trace-summary table is ready."],
            "suggested_action": [""],
            "resolved_path": ["/example/run/outputs/qc_trace_summary.parquet"],
            "path": ["/legacy/alias/should/not/display.csv"],
            "unexpected_large_column": ["not displayed"],
        }
    )

    display = _select_qc_readiness_columns(readiness)

    assert list(display.columns) == [
        "artifact_label",
        "dashboard_table",
        "ready",
        "readiness",
        "row_count",
        "missing_columns",
        "message",
        "suggested_action",
        "resolved_path",
    ]
    assert display["artifact_label"].iloc[0] == "QC trace-summary table"
    assert display["resolved_path"].iloc[0] == "/example/run/outputs/qc_trace_summary.parquet"
    assert "unexpected_large_column" not in display.columns
    assert "path" not in display.columns


def test_qc_dashboard_readiness_renderer_warns_for_empty_status(monkeypatch):
    """QC startup blockers should still render when readiness rows are missing."""

    warnings: list[str] = []
    rendered: list[pd.DataFrame] = []

    monkeypatch.setattr(streamlit_qc.st, "warning", lambda message: warnings.append(str(message)))
    monkeypatch.setattr(streamlit_qc.st, "dataframe", lambda frame, **kwargs: rendered.append(frame))

    streamlit_qc._render_qc_readiness(
        pd.DataFrame(),
        message="The QC trace-summary readiness check did not return a status row.",
    )

    assert warnings == ["The QC trace-summary readiness check did not return a status row."]
    assert rendered == []


def test_qc_dashboard_readiness_renderer_warns_for_malformed_status(monkeypatch):
    """QC startup blockers should render when readiness schema is malformed."""

    warnings: list[str] = []
    rendered: list[pd.DataFrame] = []

    monkeypatch.setattr(streamlit_qc.st, "warning", lambda message: warnings.append(str(message)))
    monkeypatch.setattr(streamlit_qc.st, "dataframe", lambda frame, **kwargs: rendered.append(frame))

    streamlit_qc._render_qc_readiness(
        pd.DataFrame({"readiness": ["unknown"]}),
        message="QC readiness status is missing the ready column.",
    )

    assert warnings == ["QC readiness status is missing the ready column."]
    assert rendered == []


def test_qc_dashboard_loaded_row_summary_reports_filtered_scope():
    """QC Data Status should show both loaded and filtered row counts."""

    loaded = _qc_rows()
    filtered = loaded.loc[loaded["station"].eq("STA1")].copy()

    summary = _qc_loaded_row_summary(loaded, filtered).set_index("scope")

    assert summary.loc["loaded", "trace_rows"] == 3
    assert summary.loc["filtered", "trace_rows"] == 2
    assert summary.loc["loaded", "events"] == 2
    assert summary.loc["filtered", "events"] == 1
    assert summary.loc["filtered", "stations"] == 1
    assert summary.loc["loaded", "message"] == "All available trace-summary rows are loaded."
    assert summary.loc["filtered", "message"] == "Ready for current filters."


def test_load_trace_qc_summary_respects_csv_row_limit(tmp_path):
    """QC overview reads should support bounded previews of large CSV tables."""

    path = tmp_path / "qc_trace_summary.csv"
    _qc_rows().to_csv(path, index=False)

    loaded = load_trace_qc_summary(path, max_rows=2)

    assert len(loaded) == 2
    assert loaded["event_id"].tolist() == ["ev1", "ev1"]


def test_load_trace_qc_summary_clamps_negative_dataframe_row_limit():
    """Invalid negative preview limits should not expand in-memory QC tables."""

    loaded = load_trace_qc_summary(_qc_rows(), max_rows=-1)

    assert loaded.empty


def test_load_trace_qc_summary_uses_bounded_path_preview(monkeypatch, tmp_path):
    """Parquet previews should use the bounded table reader instead of full reads."""

    path = tmp_path / "qc_trace_summary.parquet"
    calls: dict[str, object] = {}

    def fake_read_bounded_table(input_path: Path, max_rows: int) -> pd.DataFrame:
        calls["path"] = Path(input_path)
        calls["max_rows"] = max_rows
        return pd.DataFrame({"event_id": ["ev1"], "distance_km": ["12.5"]})

    def fail_full_parquet_read(*args: object, **kwargs: object) -> pd.DataFrame:
        raise AssertionError("bounded preview unexpectedly performed a full parquet read")

    monkeypatch.setattr(qc_overview, "read_bounded_table", fake_read_bounded_table)
    monkeypatch.setattr(qc_overview.pd, "read_parquet", fail_full_parquet_read)

    loaded = load_trace_qc_summary(path, max_rows=1)

    assert calls == {"path": path, "max_rows": 1}
    assert loaded["distance_km"].tolist() == [12.5]


def test_qc_dashboard_row_and_download_limits_from_environment(monkeypatch):
    """QC dashboard limits should be configurable and support explicit full loads."""

    monkeypatch.setenv("SVTK_QC_DASHBOARD_MAX_ROWS", "123")
    monkeypatch.setenv("SVTK_QC_DASHBOARD_DOWNLOAD_ROWS", "all")
    source = Path(streamlit_qc.__file__).read_text(encoding="utf-8")

    assert _qc_dashboard_row_limit() == 123
    assert _qc_dashboard_download_limit() is None
    assert "all currently filtered" in _qc_download_limit_message(None)
    assert "Maximum trace-summary rows" in source
    assert "SVTK_QC_DASHBOARD_MAX_ROWS=all" in source


def test_qc_dashboard_numeric_limits_reject_unbounded_sentinels(monkeypatch):
    """Mistyped numeric QC dashboard limits should not imply full-table loads."""

    monkeypatch.setenv("SVTK_QC_DASHBOARD_MAX_ROWS", "0")
    with pytest.raises(ValueError, match="positive integer or 'all'"):
        _qc_dashboard_row_limit()

    monkeypatch.setenv("SVTK_QC_DASHBOARD_MAX_ROWS", "-10")
    with pytest.raises(ValueError, match="positive integer or 'all'"):
        _qc_dashboard_row_limit()


def test_qc_dashboard_status_reports_loaded_subset():
    """QC Data Status should say when filters/charts use a bounded table prefix."""

    loaded = _qc_rows().head(2)
    filtered = loaded.head(1)
    readiness = pd.DataFrame({"row_count": [3]})

    summary = _qc_loaded_row_summary(loaded, filtered, readiness=readiness, row_limit=2).set_index("scope")
    message = _qc_row_limit_message(readiness, loaded, row_limit=2)

    assert summary.loc["loaded", "table_rows"] == 3
    assert summary.loc["loaded", "row_limit"] == 2
    assert bool(summary.loc["loaded", "loaded_subset"]) is True
    assert "Loaded 2 of 3" in summary.loc["loaded", "message"]
    assert summary.loc["filtered", "message"] == "Ready for current filters."
    assert message is not None
    assert "Loaded 2 of 3" in message


def test_qc_dashboard_status_reports_empty_filtered_scope():
    """QC Data Status should explain when filters remove all loaded rows."""

    loaded = _qc_rows()
    filtered = loaded.iloc[0:0].copy()

    summary = _qc_loaded_row_summary(loaded, filtered).set_index("scope")

    assert summary.loc["filtered", "trace_rows"] == 0
    assert summary.loc["filtered", "message"].startswith("No trace QC rows match the selected filters.")
    assert "Data Status tab" in summary.loc["filtered", "message"]


def test_dashboard_summaries_do_not_require_residual_column():
    rows = _metric_rows().drop(columns=["residual", "score"])
    summaries = validate_dashboard_tables(build_dashboard_summaries(rows, hex_dist=10.0, hex_az=45.0))
    assert summaries["model_metric_band"]["n"].sum() == len(rows)
    columns = available_dashboard_value_columns(summaries["model_metric_band"])
    assert "med_value_obs" in columns
    assert "med_log2_residual" in columns
    with_residual = validate_dashboard_tables(build_dashboard_summaries(_metric_rows(), hex_dist=10.0, hex_az=45.0))
    residual_columns = available_dashboard_value_columns(with_residual["model_metric_band"])
    assert "med_resid" in residual_columns
    assert "med_residual" in residual_columns


def test_dashboard_csv_table_reads_disable_chunked_dtype_inference(tmp_path, monkeypatch):
    """Dashboard full CSV reads should avoid mixed-type DtypeWarning surprises."""

    csv_path = tmp_path / "summary.csv"
    csv_path.write_text("station,value\n001,1\nSTA2,2\n", encoding="utf-8")
    calls: list[dict[str, object]] = []

    def fake_read_csv(path, **kwargs):  # noqa: ANN001
        calls.append(dict(kwargs))
        return pd.DataFrame({"station": ["001", "STA2"], "value": [1, 2]})

    monkeypatch.setattr(dashboard_contracts.pd, "read_csv", fake_read_csv)

    dashboard_contracts.read_dashboard_table(csv_path)

    assert calls == [{"low_memory": False}]


def test_dashboard_metric_csv_loads_disable_chunked_dtype_inference(tmp_path, monkeypatch):
    """Metric dashboard CSV loaders should use stable dtype inference for full reads."""

    csv_path = tmp_path / "metrics_long.csv"
    csv_path.write_text("model,metric,station,value\nm1,PGA,001,1\nm1,PGA,STA2,2\n", encoding="utf-8")
    calls: list[dict[str, object]] = []

    def fake_read_csv(path, **kwargs):  # noqa: ANN001
        calls.append(dict(kwargs))
        return pd.DataFrame(
            {
                "model": ["m1", "m1"],
                "metric": ["PGA", "PGA"],
                "station": ["001", "STA2"],
                "value": [1, 2],
            }
        )

    monkeypatch.setattr(dashboard_export.pd, "read_csv", fake_read_csv)

    dashboard_export.load_dashboard_metric_dataset(csv_path)

    assert calls == [{"low_memory": False}]


def test_dashboard_summaries_preserve_pair_only_value_column():
    rows = pd.DataFrame(
        {
            "model": ["m1", "m1"],
            "metric": ["original_cc", "traveltime_delay"],
            "band": ["2-4s", "2-4s"],
            "component": ["R", "R"],
            "station": ["STA1", "STA1"],
            "event_id": ["ev1", "ev1"],
            "value": [0.91, 0.35],
        }
    )
    summaries = validate_dashboard_tables(build_dashboard_summaries(rows))
    columns = available_dashboard_value_columns(summaries["model_metric_band"])
    assert "med_value" in columns
    nonempty = _available_nonempty_value_columns(summaries["model_metric_band"])
    assert nonempty == ["med_value"]
    assert set(summaries["model_metric_band"]["n"]) == {1}
    assert summaries["model_metric_band"]["med_value"].notna().all()


def test_dashboard_labels_and_filters_are_public_facing():
    assert metric_display_name("C5") == "Peak acceleration (PGA)"
    assert metric_display_name("arias_duration") == "Arias duration (5-95%)"
    assert band_display_label("2-4") == "2-4 sec"
    filtered = filter_dashboard_metrics(_metric_rows(), metric="C5", bands=["2-4 sec"], value_column="log2_residual", distance_range_km=(0, 25))
    assert set(filtered["station"]) == {"STA1", "STA2"}
    assert set(filtered["metric"]) == {"PGA"}

    mixed_periods = pd.DataFrame(
        {
            "model": ["m1", "m1", "m1"],
            "metric": ["PSA", "PSA", "PGA"],
            "band": ["", "", "1-2 sec"],
            "period_s": [1.0, 2.0, pd.NA],
            "log2_residual": [0.1, 0.2, -0.3],
        }
    )
    period_filtered = filter_dashboard_metrics(
        mixed_periods,
        bands=["1-2 sec"],
        periods_s=[2.0],
        value_column="log2_residual",
    )
    assert period_filtered["metric"].tolist() == ["PSA", "PGA"]
    assert period_filtered["period_s"].iloc[0] == 2.0
    assert pd.isna(period_filtered["period_s"].iloc[1])

    preview = display_table(
        filtered,
        columns=["event_id", "station", "component", "band", "metric", "value_obs", "value_syn", "log2_residual", "anderson_2004_gof"],
        max_rows=1,
    )
    assert list(preview.columns) == [
        "Event ID",
        "Station",
        "Component",
        "Period Band",
        "Metric",
        "Observed Value",
        "Synthetic Value",
        "Log2 Residual",
        "Anderson 2004 GOF",
    ]
    assert preview["Metric"].iloc[0] == "Peak acceleration (PGA)"
    assert preview["Period Band"].iloc[0] == "2-4 sec"


def test_figure_selection_uses_config_for_bands_components_and_sublists(tmp_path):
    config_path = tmp_path / "spatial-vtk.yaml"
    config_path.write_text(
        """
run_defaults:
  commands:
    metrics.dashboard:
      components: [R]
      passbands: ["2-4"]
      events: [ev1]
      stations: [STA1]
      bounds: la
bounds:
  presets:
    la:
      lon_min: -119
      lon_max: -117
      lat_min: 33
      lat_max: 35
""",
        encoding="utf-8",
    )
    selection = FigureSelection.from_config(config_path, command="metrics.dashboard")
    filtered = selection.apply(_metric_rows())
    assert len(filtered) == 1
    assert filtered.iloc[0]["station"] == "STA1"
    assert selection.bounds == (-119.0, -117.0, 33.0, 35.0)
    assert configured_band_options(config_path, command="metrics.dashboard") == ["2-4"]


def test_dashboard_maps_and_charts_render_html_and_figures():
    summaries = build_dashboard_summaries(_metric_rows(), hex_dist=10.0, hex_az=45.0)
    station_map = build_station_folium_map(summaries["station_rollup"], value_col="med_log2_residual", basemap="Carto Light", marker_cluster=False)
    event_map = build_event_folium_map(summaries["event_rollup"], value_col="med_anderson_2004_gof", basemap="Carto Light", marker_cluster=False)
    assert "leaflet" in station_map.get_root().render().lower()
    assert "leaflet" in event_map.get_root().render().lower()
    heat = build_metric_heatmap_figure(summaries["model_metric_band"], value_col="med_log2_residual")
    path = build_path_heatmap_figure(summaries["path_hex"], value_col="med_log2_residual")
    assert heat.layout.title.text
    assert path.layout.title.text


def test_qc_filter_histogram_and_manual_queue_export(tmp_path):
    qc = validate_trace_qc_dashboard_table(_qc_rows())
    filtered = filter_qc_dashboard_rows(qc, component_filter="R", band="2-4 sec")
    assert len(filtered) == 1
    figure = build_qc_histogram_figure(filtered, value_col="band_peak_abs_2_4s")
    assert figure.layout.title.text
    queue = normalize_manual_review_queue([{"event_id": "ev1", "station": "sta1"}])
    assert queue == [
        {
            "event_id": "ev1",
            "station": "STA1",
            "event_title": "",
            "event_lat": "",
            "event_lon": "",
            "station_lat": "",
            "station_lon": "",
            "network": "",
            "distance_km": "",
            "source_context_count": "",
            "source_contexts": "",
        }
    ]
    path = write_manual_review_queue(filtered, tmp_path / "queue.csv")
    with path.open(newline="") as fp:
        rows = list(csv.DictReader(fp))
    assert rows[0]["event_id"] == "ev1"
    assert rows[0]["station"] == "STA1"
    assert set(rows[0]) >= {"event_id", "station", "event_lat", "station_lat", "distance_km"}
    assert b"event_id,station" in queue_to_csv_bytes(queue)


def test_qc_filter_accepts_timezone_aware_event_dates():
    qc = validate_trace_qc_dashboard_table(_qc_rows())
    qc["event_date"] = pd.to_datetime(qc["event_date"], utc=True)
    filtered = filter_qc_dashboard_rows(qc, date_range=(pd.Timestamp("2026-01-01"), pd.Timestamp("2026-01-01")))
    assert set(filtered["event_id"]) == {"ev1"}


def test_streamlit_entrypoints_import_and_launch_command():
    importlib.import_module("spatial_vtk.visualize.dashboard.streamlit_metrics")
    importlib.import_module("spatial_vtk.visualize.dashboard.streamlit_qc")
    command = build_streamlit_command("/tmp/app.py", server_address="0.0.0.0", server_port=8509, show=False, proxy_mode=True)
    assert command[:4][-2:] == ["streamlit", "run"]
    assert "--server.port" in command
    assert "8509" in command
    assert "--server.enableCORS=false" in command
    assert "--server.enableXsrfProtection=false" in command
    assert "--browser.gatherUsageStats=false" in command


def test_dashboard_empty_state_messages_are_explicit():
    assert dashboard_empty_rows_message("station").startswith("No station rows match the selected filters.")
    assert "Data Status tab" in dashboard_empty_rows_message("station")
    assert dashboard_empty_rows_message("trace QC").startswith("No trace QC rows match the selected filters.")
    assert dashboard_empty_rows_message("manual review queue").startswith(
        "No manual review queue rows match the selected filters."
    )
    assert (
        dashboard_missing_columns_message("timing", table_label="loaded trace-summary table")
    ).startswith("No timing columns are available in the loaded trace-summary table.")
    assert (
        "rebuild the dashboard summaries"
        in dashboard_missing_columns_message("timing", table_label="loaded trace-summary table")
    )

    empty = pd.DataFrame(columns=["value"])
    columns, message = dashboard_chart_columns_or_message(
        empty,
        ["value"],
        "value",
        row_label="example",
        table_label="example table",
    )
    assert columns == []
    assert message is not None
    assert message.startswith("No example rows match the selected filters.")
    assert "Data Status tab" in message

    missing = pd.DataFrame({"event_id": ["ev1"]})
    columns, message = dashboard_chart_columns_or_message(
        missing,
        [],
        "timing",
        row_label="example",
        table_label="example table",
    )
    assert columns == []
    assert message is not None
    assert message.startswith("No timing columns are available in the example table.")
    assert "rebuild the dashboard summaries" in message


def test_metrics_dashboard_path_setting_accepts_clear_and_legacy_query_keys(monkeypatch):
    """Metrics dashboard URLs should prefer clear query keys but preserve legacy links."""

    monkeypatch.setenv("SVTK_METRICS_ROOT", "env-metrics")
    monkeypatch.setenv("SVTK_SUMMARY_ROOT", "env-summaries")

    monkeypatch.setattr(
        streamlit_metrics.st,
        "query_params",
        {
            "metrics_dataset_dir": "clear-metrics",
            "metrics_root": "legacy-metrics",
            "dashboard_summary_table_dir": ["clear-summaries"],
            "summary_root": "legacy-summaries",
        },
    )
    assert (
        streamlit_metrics._path_setting("metrics_dataset_dir", "SVTK_METRICS_ROOT", aliases=("metrics_root",))
        == "clear-metrics"
    )
    assert (
        streamlit_metrics._path_setting(
            "dashboard_summary_table_dir",
            "SVTK_SUMMARY_ROOT",
            aliases=("summary_root", "dashboard_summary_dir"),
        )
        == "clear-summaries"
    )

    monkeypatch.setattr(streamlit_metrics.st, "query_params", {"metrics_root": "legacy-metrics", "summary_root": "legacy-summaries"})
    assert (
        streamlit_metrics._path_setting("metrics_dataset_dir", "SVTK_METRICS_ROOT", aliases=("metrics_root",))
        == "legacy-metrics"
    )
    assert (
        streamlit_metrics._path_setting("dashboard_summary_table_dir", "SVTK_SUMMARY_ROOT", aliases=("summary_root",))
        == "legacy-summaries"
    )

    monkeypatch.setattr(streamlit_metrics.st, "query_params", {"metrics_dataset_dir": "", "metrics_root": ""})
    assert streamlit_metrics._path_setting("metrics_dataset_dir", "SVTK_METRICS_ROOT", aliases=("metrics_root",)) == "env-metrics"


def test_metrics_dashboard_internals_use_current_path_names():
    """Streamlit internals should not drift back to legacy root variable names."""

    tree = ast.parse(Path(streamlit_metrics.__file__).read_text(encoding="utf-8"))
    legacy_names = {"metrics_root", "summary_root"}
    offenders: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in legacy_names:
            offenders.append(node.id)
        elif isinstance(node, ast.arg) and node.arg in legacy_names:
            offenders.append(node.arg)
        elif isinstance(node, ast.keyword) and node.arg in legacy_names:
            offenders.append(node.arg)
    assert offenders == []


def test_qc_dashboard_path_setting_accepts_clear_and_legacy_query_keys(monkeypatch):
    """QC dashboard URLs should prefer qc_trace_summary but preserve trace_summary."""

    monkeypatch.setenv("SVTK_TRACE_SUMMARY", "env-qc")

    monkeypatch.setattr(streamlit_qc.st, "query_params", {"qc_trace_summary": "clear-qc", "trace_summary": "legacy-qc"})
    assert streamlit_qc._path_setting("qc_trace_summary", "SVTK_TRACE_SUMMARY", aliases=("trace_summary",)) == "clear-qc"

    monkeypatch.setattr(streamlit_qc.st, "query_params", {"trace_summary": ["legacy-qc"]})
    assert streamlit_qc._path_setting("qc_trace_summary", "SVTK_TRACE_SUMMARY", aliases=("trace_summary",)) == "legacy-qc"

    monkeypatch.setattr(streamlit_qc.st, "query_params", {"qc_trace_summary": " ", "trace_summary": ""})
    assert streamlit_qc._path_setting("qc_trace_summary", "SVTK_TRACE_SUMMARY", aliases=("trace_summary",)) == "env-qc"


def test_metrics_value_selector_reports_why_no_value_can_be_selected():
    empty = pd.DataFrame(columns=["model", "metric", "band", "med_log2_residual"])
    columns, message = dashboard_value_columns_or_message(empty)
    assert columns == []
    assert message is not None
    assert message.startswith("No model/metric/passband-or-period rows match the selected filters.")
    assert "Data Status tab" in message

    missing_values = pd.DataFrame({"model": ["m1"], "metric": ["PGA"], "band": ["2-4"]})
    columns, message = dashboard_value_columns_or_message(missing_values)
    assert columns == []
    assert message == "No observed, synthetic, residual, or score value columns are present in the model/metric/passband-or-period summary."

    all_missing = pd.DataFrame({"model": ["m1"], "metric": ["PGA"], "band": ["2-4"], "med_log2_residual": [pd.NA]})
    columns, message = dashboard_value_columns_or_message(all_missing)
    assert columns == ["med_log2_residual"]
    assert message == "The selected model/metric/passband-or-period rows have dashboard value columns, but all selected values are missing or non-finite."

    ready = pd.DataFrame({"model": ["m1"], "metric": ["PGA"], "band": ["2-4"], "med_log2_residual": [0.5]})
    columns, message = dashboard_value_columns_or_message(ready)
    assert columns == ["med_log2_residual"]
    assert message is None


def test_metrics_dashboard_main_uses_cached_summary_loader(monkeypatch):
    """Streamlit reruns should use the cached summary-table loader."""

    summaries = {
        "model_metric_band": pd.DataFrame({"model": ["m1"], "metric": ["PGA"], "band": ["2-4"], "n": [1], "med_log2_residual": [0.5]}),
        "station_rollup": pd.DataFrame({"station": ["STA"], "model": ["m1"], "metric": ["PGA"], "band": ["2-4"], "n": [1], "med_log2_residual": [0.5]}),
        "event_rollup": pd.DataFrame({"event_id": ["ev1"], "model": ["m1"], "metric": ["PGA"], "band": ["2-4"], "n": [1], "med_log2_residual": [0.5]}),
        "path_hex": pd.DataFrame({"model": ["m1"], "metric": ["PGA"], "band": ["2-4"], "dist_bin_km": [10.0], "az_bin_deg": [45.0], "n": [1], "med_log2_residual": [0.5]}),
    }
    readiness = pd.DataFrame({"dashboard_table": ["model_metric_band"], "ready": [True], "message": ["ready"]})
    calls: list[str] = []
    rendered: dict[str, object] = {}

    def fake_path_setting(query_key: str, env_key: str, **kwargs) -> str:  # noqa: ANN003, ARG001
        return {
            "metrics_dataset_dir": "metrics-root",
            "metrics_root": "metrics-root",
            "dashboard_summary_table_dir": "summary-root",
            "summary_root": "summary-root",
            "config": "",
        }.get(query_key, "")

    def fake_cached_loader(dashboard_summary_table_dir: str, skip_tables: tuple[str, ...] = ()) -> dict[str, pd.DataFrame]:
        calls.append((dashboard_summary_table_dir, skip_tables))
        return summaries

    def fail_uncached_loader(dashboard_summary_table_dir: str):  # noqa: ANN001, ARG001
        raise AssertionError("main should use _load_summary_tables_cached")

    def fake_render_dashboard(  # noqa: ANN001
        loaded,
        metrics_dataset_dir,
        config,
        *,
        dashboard_summary_table_dir=None,
        optional_skip_tables=(),
        readiness,
        metric_dataset_readiness=None,
    ):
        rendered["summaries"] = loaded
        rendered["metrics_dataset_dir"] = metrics_dataset_dir
        rendered["config"] = config
        rendered["dashboard_summary_table_dir"] = dashboard_summary_table_dir
        rendered["optional_skip_tables"] = optional_skip_tables
        rendered["readiness"] = readiness
        rendered["metric_dataset_readiness"] = metric_dataset_readiness

    monkeypatch.setattr(streamlit_metrics, "_path_setting", fake_path_setting)
    monkeypatch.setattr(streamlit_metrics, "_load_summary_tables_cached", fake_cached_loader)
    monkeypatch.setattr(streamlit_metrics, "load_dashboard_summary_tables", fail_uncached_loader)
    monkeypatch.setattr(streamlit_metrics, "dashboard_summary_readiness_frame", lambda *args, **kwargs: readiness)
    monkeypatch.setattr(streamlit_metrics, "_load_optional_config", lambda config_path: None)
    monkeypatch.setattr(streamlit_metrics, "_render_dashboard_readiness", lambda frame, **kwargs: None)
    monkeypatch.setattr(streamlit_metrics, "_render_metric_dataset_readiness", lambda frame: None)
    monkeypatch.setattr(streamlit_metrics, "dashboard_metric_dataset_readiness_frame", lambda metrics_dataset_dir: pd.DataFrame({"ready": [True], "message": ["ready"]}))
    monkeypatch.setattr(streamlit_metrics, "_metrics_dashboard_startup_blocker", lambda frame: None)
    monkeypatch.setattr(streamlit_metrics, "_render_metrics_dashboard", fake_render_dashboard)
    monkeypatch.setattr(streamlit_metrics.st, "set_page_config", lambda **kwargs: None)
    monkeypatch.setattr(streamlit_metrics.st, "title", lambda *args, **kwargs: None)
    monkeypatch.setattr(streamlit_metrics.st, "error", lambda message: (_ for _ in ()).throw(AssertionError(message)))

    streamlit_metrics.main()

    assert calls == [("summary-root", ("event_rollup", "path_hex", "station_rollup"))]
    assert rendered["summaries"] is summaries
    assert rendered["metrics_dataset_dir"] == "metrics-root"
    assert rendered["dashboard_summary_table_dir"] == "summary-root"
    assert rendered["optional_skip_tables"] == ()
    assert rendered["readiness"] is readiness
    assert list(rendered["metric_dataset_readiness"]["ready"]) == [True]


def test_metrics_dashboard_main_preflights_before_summary_load(monkeypatch):
    """A missing primary summary should block before full summary tables load."""

    readiness = pd.DataFrame(
        {
            "dashboard_table": ["model_metric_band"],
            "ready": [False],
            "message": ["model_metric_band summary file is missing."],
        }
    )
    warnings: list[str] = []
    rendered_readiness: list[pd.DataFrame] = []

    def fake_path_setting(query_key: str, env_key: str, **kwargs) -> str:  # noqa: ANN003, ARG001
        return {
            "metrics_dataset_dir": "metrics-root",
            "metrics_root": "metrics-root",
            "dashboard_summary_table_dir": "summary-root",
            "summary_root": "summary-root",
            "config": "",
        }.get(query_key, "")

    def fail_cached_loader(*args, **kwargs):  # noqa: ANN002, ANN003
        raise AssertionError("main should not load full summaries when readiness blocks startup")

    monkeypatch.setattr(streamlit_metrics, "_path_setting", fake_path_setting)
    monkeypatch.setattr(streamlit_metrics, "dashboard_summary_readiness_frame", lambda *args, **kwargs: readiness)
    monkeypatch.setattr(streamlit_metrics, "_load_summary_tables_cached", fail_cached_loader)
    monkeypatch.setattr(streamlit_metrics, "_render_metrics_dashboard", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("dashboard should not render")))
    monkeypatch.setattr(streamlit_metrics.st, "set_page_config", lambda **kwargs: None)
    monkeypatch.setattr(streamlit_metrics.st, "title", lambda *args, **kwargs: None)
    monkeypatch.setattr(streamlit_metrics.st, "warning", lambda message: warnings.append(str(message)))
    monkeypatch.setattr(streamlit_metrics.st, "dataframe", lambda frame, **kwargs: rendered_readiness.append(frame))
    monkeypatch.setattr(streamlit_metrics.st, "error", lambda message: (_ for _ in ()).throw(AssertionError(message)))

    streamlit_metrics.main()

    assert len(rendered_readiness) == 1
    assert rendered_readiness[0].loc[0, "Message"] == "model_metric_band summary file is missing."
    assert warnings == ["Some dashboard inputs or tabs are not ready. model_metric_band summary file is missing."]


def test_metrics_dashboard_readiness_warning_uses_tab_ready(monkeypatch):
    """Value-ready summaries with map blockers should still warn before launch."""

    readiness = pd.DataFrame(
        {
            "dashboard_table": ["station_rollup"],
            "ready": [True],
            "readiness": ["ready"],
            "tab_ready": [False],
            "message": ["station_rollup summary is ready."],
            "tab_message": ["station_rollup summary can populate its table, but its map needs coordinate columns."],
        }
    )
    warnings: list[str] = []
    rendered: list[pd.DataFrame] = []

    monkeypatch.setattr(streamlit_metrics.st, "warning", lambda message: warnings.append(str(message)))
    monkeypatch.setattr(streamlit_metrics.st, "dataframe", lambda frame, **kwargs: rendered.append(frame))

    streamlit_metrics._render_dashboard_readiness(readiness)

    assert warnings == [
        "Some dashboard inputs or tabs are not ready. station_rollup summary can populate its table, but its map needs coordinate columns."
    ]
    assert len(rendered) == 1
    assert rendered[0].loc[0, "Tab Ready"] == False  # noqa: E712 - pandas returns numpy bools
    assert "coordinate columns" in rendered[0].loc[0, "Tab Message"]


def test_metrics_dashboard_readiness_warning_summarizes_multiple_tab_messages(monkeypatch):
    """Readiness warnings should be specific but bounded for many broken tabs."""

    readiness = pd.DataFrame(
        {
            "dashboard_table": ["station_rollup", "event_rollup", "path_hex", "extra"],
            "ready": [True, True, False, False],
            "tab_ready": [False, False, False, False],
            "message": ["ready", "ready", "path_hex summary is missing.", "extra summary is missing."],
            "tab_message": [
                "station map needs coordinates.",
                "event map needs coordinates.",
                "path_hex summary is missing.",
                "extra summary is missing.",
            ],
        }
    )
    warnings: list[str] = []

    monkeypatch.setattr(streamlit_metrics.st, "warning", lambda message: warnings.append(str(message)))
    monkeypatch.setattr(streamlit_metrics.st, "dataframe", lambda frame, **kwargs: None)

    streamlit_metrics._render_dashboard_readiness(readiness)

    assert warnings == [
        "Some dashboard inputs or tabs are not ready. station map needs coordinates. "
        "event map needs coordinates. path_hex summary is missing. 1 more issue(s) are listed in Data Status."
    ]


def test_metrics_dashboard_main_skips_not_ready_optional_summaries(monkeypatch):
    """Optional summaries with data blockers should not be loaded eagerly."""

    summaries = {
        "model_metric_band": pd.DataFrame({"model": ["m1"], "metric": ["PGA"], "band": ["2-4"], "n": [1], "med_log2_residual": [0.5]}),
        "station_rollup": pd.DataFrame(columns=["station", "model", "metric", "band", "n"]),
        "event_rollup": pd.DataFrame({"event_id": ["ev1"], "model": ["m1"], "metric": ["PGA"], "band": ["2-4"], "n": [1], "med_log2_residual": [0.5]}),
        "path_hex": pd.DataFrame(columns=["model", "metric", "band", "dist_bin_km", "az_bin_deg", "n"]),
    }
    readiness = pd.DataFrame(
        {
            "dashboard_table": ["model_metric_band", "station_rollup", "event_rollup", "path_hex"],
            "ready": [True, False, True, pd.NA],
            "tab_ready": [True, False, False, pd.NA],
            "message": ["ready", "station_rollup schema is not ready.", "ready", "path_hex summary file is missing."],
            "tab_message": [
                "ready",
                "station_rollup schema is not ready.",
                "event_rollup can populate its table, but its map needs coordinate columns.",
                "path_hex summary file is missing.",
            ],
        }
    )
    calls: list[tuple[str, tuple[str, ...]]] = []
    rendered: dict[str, object] = {}

    def fake_path_setting(query_key: str, env_key: str, **kwargs) -> str:  # noqa: ANN003, ARG001
        return {
            "metrics_dataset_dir": "",
            "metrics_root": "",
            "dashboard_summary_table_dir": "summary-root",
            "summary_root": "summary-root",
            "config": "",
        }.get(query_key, "")

    def fake_cached_loader(dashboard_summary_table_dir: str, skip_tables: tuple[str, ...] = ()) -> dict[str, pd.DataFrame]:
        calls.append((dashboard_summary_table_dir, skip_tables))
        return summaries

    def fake_render_dashboard(  # noqa: ANN001
        loaded,
        metrics_dataset_dir,
        config,
        *,
        dashboard_summary_table_dir=None,
        optional_skip_tables=(),
        readiness,
        metric_dataset_readiness=None,
    ):
        rendered["summaries"] = loaded
        rendered["metrics_dataset_dir"] = metrics_dataset_dir
        rendered["config"] = config
        rendered["dashboard_summary_table_dir"] = dashboard_summary_table_dir
        rendered["optional_skip_tables"] = optional_skip_tables
        rendered["readiness"] = readiness
        rendered["metric_dataset_readiness"] = metric_dataset_readiness

    monkeypatch.setattr(streamlit_metrics, "_path_setting", fake_path_setting)
    monkeypatch.setattr(streamlit_metrics, "dashboard_summary_readiness_frame", lambda *args, **kwargs: readiness)
    monkeypatch.setattr(streamlit_metrics, "_load_summary_tables_cached", fake_cached_loader)
    monkeypatch.setattr(streamlit_metrics, "_load_optional_config", lambda config_path: None)
    monkeypatch.setattr(streamlit_metrics, "_render_dashboard_readiness", lambda frame, **kwargs: None)
    monkeypatch.setattr(streamlit_metrics, "_render_metrics_dashboard", fake_render_dashboard)
    monkeypatch.setattr(streamlit_metrics.st, "set_page_config", lambda **kwargs: None)
    monkeypatch.setattr(streamlit_metrics.st, "title", lambda *args, **kwargs: None)
    monkeypatch.setattr(streamlit_metrics.st, "error", lambda message: (_ for _ in ()).throw(AssertionError(message)))

    streamlit_metrics.main()

    assert calls == [("summary-root", ("event_rollup", "path_hex", "station_rollup"))]
    assert rendered["summaries"] is summaries
    assert rendered["metrics_dataset_dir"] == ""
    assert rendered["dashboard_summary_table_dir"] == "summary-root"
    assert rendered["optional_skip_tables"] == ("path_hex", "station_rollup")
    assert rendered["readiness"] is readiness
    assert rendered["metric_dataset_readiness"].empty


def test_metrics_dashboard_optional_skip_keeps_map_blocked_tables_loadable():
    """Map-only tab blockers should still allow lazy table loading."""

    readiness = pd.DataFrame(
        {
            "dashboard_table": ["station_rollup", "event_rollup", "path_hex"],
            "ready": [False, True, pd.NA],
            "tab_ready": [False, False, pd.NA],
            "message": [
                "station_rollup schema is not ready.",
                "event_rollup summary is ready.",
                "path_hex summary file is missing.",
            ],
            "tab_message": [
                "station_rollup schema is not ready.",
                "event_rollup can populate its table, but its map needs coordinate columns.",
                "path_hex summary file is missing.",
            ],
        }
    )

    assert streamlit_metrics._not_ready_optional_summary_tables(readiness) == ["path_hex", "station_rollup"]


def test_metrics_tab_readiness_message_explains_optional_summary_gaps():
    """Metrics tabs should show table-readiness causes before generic empty states."""

    readiness = pd.DataFrame(
        {
            "dashboard_table": ["station_rollup", "event_rollup", "path_hex"],
            "dashboard_tabs": ["Stations", "Events", "Paths"],
            "ready": ["False", "True", pd.NA],
            "tab_ready": ["False", "False", pd.NA],
            "message": ["station_rollup summary file is missing.", "event_rollup summary is ready.", ""],
            "tab_message": [
                "station_rollup table is missing.",
                "event_rollup summary can populate its table, but its map needs coordinate columns.",
                "",
            ],
        }
    )

    assert dashboard_ready_value("False") is False
    assert _summary_readiness_message(readiness, "station_rollup") == "station_rollup table is missing."
    assert (
        _summary_readiness_message(readiness, "event_rollup")
        == "event_rollup summary can populate its table, but its map needs coordinate columns."
    )
    assert _summary_readiness_message(readiness, "path_hex") == "path_hex summary is not ready for Paths. Rebuild dashboard summaries for this run."
    assert _summary_readiness_message(readiness, "model_metric_band") is None
    assert _summary_readiness_message(None, "station_rollup") is None


def test_metrics_dashboard_row_dataset_readiness_message():
    """Row-level metric dataset readiness should explain missing distribution data."""

    ready = pd.DataFrame({"ready": [True], "message": ["ready"]})
    missing = pd.DataFrame(
        {
            "ready": [False],
            "readiness": ["missing_dataset_files"],
            "message": ["Dashboard metric dataset contains no recognized files."],
        }
    )
    blank = pd.DataFrame({"ready": [False], "message": [""]})

    assert _metric_dataset_readiness_message(ready) is None
    assert _metric_dataset_readiness_message(None) is None
    assert _metric_dataset_readiness_message(missing) == "Dashboard metric dataset contains no recognized files."
    assert _metric_dataset_readiness_message(blank) == "The row-level metrics dashboard dataset is not ready."


def test_metrics_dashboard_body_reports_unavailable_row_level_dataset():
    """Dashboard body should explain when summary tabs work but row-level rows are unavailable."""

    rows = pd.DataFrame({"metric": ["PGA"]})

    assert _row_level_dataset_notice_message("Dashboard metric dataset contains no recognized files.", None) == (
        "Dashboard metric dataset contains no recognized files."
    )
    assert _row_level_dataset_notice_message("", None).startswith("Row-level metric rows are not loaded")
    assert _row_level_dataset_notice_message("ignored", rows) is None


def test_metrics_dashboard_download_limits_from_environment(monkeypatch):
    """Metrics dashboard downloads should be separately bounded from row loading."""

    monkeypatch.setenv("SVTK_METRICS_DASHBOARD_DOWNLOAD_ROWS", "123")
    assert streamlit_metrics._metrics_dashboard_download_limit() == 123
    assert "123" in streamlit_metrics._metrics_download_limit_message(123)

    monkeypatch.setenv("SVTK_METRICS_DASHBOARD_DOWNLOAD_ROWS", "all")
    assert streamlit_metrics._metrics_dashboard_download_limit() is None
    assert "all currently filtered" in streamlit_metrics._metrics_download_limit_message(None)


def test_metrics_dashboard_row_limit_and_chunksize_validate_environment(monkeypatch):
    """Metric dashboard row/chunk settings should reject invalid env values."""

    monkeypatch.setenv("SVTK_METRICS_DASHBOARD_ROW_LIMIT", "500")
    assert streamlit_metrics._metrics_dashboard_row_limit() == 1_000

    monkeypatch.setenv("SVTK_METRICS_DASHBOARD_ROW_LIMIT", "all")
    with pytest.raises(ValueError, match="must be a positive integer"):
        streamlit_metrics._metrics_dashboard_row_limit()

    monkeypatch.delenv("SVTK_METRICS_DASHBOARD_ROW_LIMIT")
    monkeypatch.setenv("SVTK_METRICS_DASHBOARD_SUMMARY_CHUNKSIZE", "500")
    assert streamlit_metrics._metrics_dashboard_summary_chunksize() == 1_000

    monkeypatch.setenv("SVTK_METRICS_DASHBOARD_SUMMARY_CHUNKSIZE", "0")
    with pytest.raises(ValueError, match="must be a positive integer"):
        streamlit_metrics._metrics_dashboard_summary_chunksize()


def test_metrics_dashboard_numeric_limits_reject_unbounded_sentinels(monkeypatch):
    """Mistyped numeric metrics dashboard limits should not imply full-table loads."""

    monkeypatch.setenv("SVTK_METRICS_DASHBOARD_DOWNLOAD_ROWS", "0")
    with pytest.raises(ValueError, match="positive integer or 'all'"):
        streamlit_metrics._metrics_dashboard_download_limit()

    monkeypatch.setenv("SVTK_METRICS_DASHBOARD_DOWNLOAD_ROWS", "-10")
    with pytest.raises(ValueError, match="positive integer or 'all'"):
        streamlit_metrics._metrics_dashboard_download_limit()


def test_metrics_dashboard_download_frame_is_bounded():
    """Metric row downloads should not serialize every loaded row by default."""

    rows = pd.DataFrame({"event_id": ["e1", "e2", "e3"], "value": [1.0, 2.0, 3.0]})

    bounded, message = streamlit_metrics._bounded_metric_download_frame(rows, 2)

    assert bounded["event_id"].tolist() == ["e1", "e2"]
    assert "first 2 of 3" in str(message)

    unbounded, unbounded_message = streamlit_metrics._bounded_metric_download_frame(rows, None)

    assert len(unbounded) == 3
    assert unbounded_message is None


def test_metrics_dashboard_summary_display_limits_from_environment(monkeypatch):
    """Metrics dashboard summary table displays should be separately bounded."""

    monkeypatch.setenv("SVTK_METRICS_DASHBOARD_SUMMARY_DISPLAY_ROWS", "321")
    assert _metrics_dashboard_summary_display_limit() == 321

    monkeypatch.setenv("SVTK_METRICS_DASHBOARD_SUMMARY_DISPLAY_ROWS", "all")
    assert _metrics_dashboard_summary_display_limit() is None


def test_metrics_dashboard_summary_display_frame_is_bounded():
    """Summary tables should not serialize every filtered row by default."""

    rows = pd.DataFrame({"station": ["STA1", "STA2", "STA3"], "value": [1.0, 2.0, 3.0]})

    bounded, message = _bounded_summary_display_frame(rows, 2)

    assert bounded["station"].tolist() == ["STA1", "STA2"]
    assert "first 2 of 3" in str(message)

    unbounded, unbounded_message = _bounded_summary_display_frame(rows, None)

    assert len(unbounded) == 3
    assert unbounded_message is None


def test_metrics_dashboard_readiness_display_columns_are_bounded():
    """Dashboard status displays should not expose unrelated wide-table columns."""

    readiness = pd.DataFrame(
        {
            "dashboard_table": ["station_rollup"],
            "dashboard_tabs": ["Stations"],
            "optional_columns": ["period_s, component"],
            "map_coordinate_columns": ["lon: sta_lon | station_lon; lat: sta_lat | station_lat"],
            "ready": [False],
            "readiness": ["missing_columns"],
            "row_count": [10],
            "missing_columns": ["sta_lat"],
            "message": ["station_rollup is missing columns"],
            "path": ["/large/private/path/station_rollup.parquet"],
            "unexpected_large_column": ["not displayed"],
        }
    )

    display = _select_readiness_columns(
        readiness,
        (
            "dashboard_table",
            "dashboard_tabs",
            "ready",
            "readiness",
            "optional_columns",
            "map_coordinate_columns",
            "row_count",
            "missing_columns",
            "message",
        ),
    )

    assert list(display.columns) == [
        "dashboard_table",
        "dashboard_tabs",
        "ready",
        "readiness",
        "optional_columns",
        "map_coordinate_columns",
        "row_count",
        "missing_columns",
        "message",
    ]
    assert "unexpected_large_column" not in display.columns
    assert "path" not in display.columns


def test_qc_chart_tab_state_prioritizes_empty_filtered_rows():
    """QC chart tabs should not render blank charts when filters remove all rows."""

    empty = pd.DataFrame(columns=["raw_peak_abs", "dominant_band_label"])
    columns, message = _qc_chart_columns_or_message(empty, ["raw_peak_abs"], "amplitude")
    assert columns == []
    assert message is not None
    assert message.startswith("No trace QC rows match the selected filters.")
    assert "Data Status tab" in message

    missing = pd.DataFrame({"event_id": ["ev1"]})
    columns, message = _qc_chart_columns_or_message(missing, [], "timing")
    assert columns == []
    assert message is not None
    assert message.startswith("No timing columns are available in the loaded trace-summary table.")
    assert "rebuild the dashboard summaries" in message

    ready = pd.DataFrame({"raw_peak_abs": [1.0]})
    columns, message = _qc_chart_columns_or_message(ready, ["raw_peak_abs"], "amplitude")
    assert columns == ["raw_peak_abs"]
    assert message is None


def test_qc_dashboard_uses_existing_qc_summary_columns_for_amplitude_and_band_tabs():
    """QC tabs should remain useful for summaries built before spectral columns existed."""

    legacy = pd.DataFrame(
        {
            "passband": ["1-2 sec", "2-3 sec"],
            "signal_rms": [2.0, 3.0],
            "noise_rms": [0.5, 0.75],
            "snr_rms": [4.0, 4.0],
        }
    )

    amp_columns = streamlit_qc._amplitude_columns(legacy)
    amp_columns, amp_message = _qc_chart_columns_or_message(legacy, amp_columns, "amplitude")
    assert amp_message is None
    assert {"signal_rms", "noise_rms", "snr_rms"} <= set(amp_columns)

    assert streamlit_qc._band_label_column(legacy) == "passband"
    band_columns = [streamlit_qc._band_label_column(legacy), *streamlit_qc._band_content_columns(legacy)]
    band_columns, band_message = _qc_chart_columns_or_message(legacy, band_columns, "band-content")
    assert band_message is None
    assert "passband" in band_columns
    assert "snr_rms" in band_columns


def test_qc_dashboard_launcher_defaults_to_trace_summary_output(tmp_path, monkeypatch):
    config_path = tmp_path / "spatial-vtk.yaml"
    config_path.write_text(
        f"""
project:
  root_dir: {tmp_path}
outputs:
  tables: outputs/tables
""",
        encoding="utf-8",
    )
    SpatialVTKConfig.from_file(config_path).activate()
    launched = {}

    class FakeProcess:
        pid = 222

    def fake_launch_streamlit_dashboard(entrypoint, **kwargs):
        launched["entrypoint"] = entrypoint
        launched.update(kwargs)
        return FakeProcess()

    monkeypatch.setattr(dashboard_launch, "launch_streamlit_dashboard", fake_launch_streamlit_dashboard)
    try:
        process = dashboard_launch.launch_qc_dashboard(show=False)
    finally:
        clear_active_config()

    assert process.pid == 222
    env = launched["env"]
    assert Path(env["SVTK_TRACE_SUMMARY"]) == tmp_path / "outputs" / "tables" / "qc_trace_summary.csv"
    assert Path(env["SVTK_CONFIG_FILE"]) == config_path.resolve()


def test_qc_dashboard_launcher_uses_explicit_config_path(tmp_path, monkeypatch):
    config_path = tmp_path / "spatial-vtk.yaml"
    config_path.write_text(
        f"""
project:
  root_dir: {tmp_path}
outputs:
  tables: outputs/tables
""",
        encoding="utf-8",
    )
    clear_active_config()
    launched = {}

    class FakeProcess:
        pid = 223

    def fake_launch_streamlit_dashboard(entrypoint, **kwargs):
        launched["entrypoint"] = entrypoint
        launched.update(kwargs)
        return FakeProcess()

    monkeypatch.setattr(dashboard_launch, "launch_streamlit_dashboard", fake_launch_streamlit_dashboard)
    process = dashboard_launch.launch_qc_dashboard(config_path=config_path, show=False)

    assert process.pid == 223
    env = launched["env"]
    assert Path(env["SVTK_TRACE_SUMMARY"]) == tmp_path / "outputs" / "tables" / "qc_trace_summary.csv"
    assert Path(env["SVTK_CONFIG_FILE"]) == config_path.resolve()


def test_configured_dashboard_launchers_resolve_output_registry_paths(tmp_path, monkeypatch):
    config_path = tmp_path / "spatial-vtk.yaml"
    config_path.write_text(
        f"""
project:
  root_dir: {tmp_path}
outputs:
  tables: outputs/tables
  dashboards: outputs/dashboards
""",
        encoding="utf-8",
    )
    launched = []

    class FakeProcess:
        pid = 224

    def fake_launch_streamlit_dashboard(entrypoint, **kwargs):
        launched.append({"entrypoint": entrypoint, **kwargs})
        return FakeProcess()

    monkeypatch.setattr(dashboard_launch, "launch_streamlit_dashboard", fake_launch_streamlit_dashboard)
    metrics_process = dashboard_launch.launch_configured_metrics_dashboard(
        config_path=config_path,
        server_port=8701,
        auto_port=True,
        show=False,
        row_limit=250000,
        summary_display_rows=7500,
        download_rows=125000,
    )
    qc_process = dashboard_launch.launch_configured_qc_dashboard(
        config_path=config_path,
        server_port=8702,
        auto_port=True,
        show=False,
    )

    assert metrics_process.pid == 224
    assert qc_process.pid == 224
    metrics_env = launched[0]["env"]
    qc_env = launched[1]["env"]
    assert Path(metrics_env["SVTK_METRICS_ROOT"]) == tmp_path / "outputs" / "dashboards" / "metrics_dashboard"
    assert Path(metrics_env["SVTK_SUMMARY_ROOT"]) == tmp_path / "outputs" / "dashboards" / "dashboard_summaries"
    assert Path(metrics_env["SVTK_CONFIG_FILE"]) == config_path.resolve()
    assert metrics_env["SVTK_METRICS_DASHBOARD_ROW_LIMIT"] == "250000"
    assert metrics_env["SVTK_METRICS_DASHBOARD_SUMMARY_DISPLAY_ROWS"] == "7500"
    assert metrics_env["SVTK_METRICS_DASHBOARD_DOWNLOAD_ROWS"] == "125000"
    assert launched[0]["server_port"] == 8701
    assert launched[0]["auto_port"] is True
    assert Path(qc_env["SVTK_TRACE_SUMMARY"]) == tmp_path / "outputs" / "tables" / "qc_trace_summary.csv"
    assert Path(qc_env["SVTK_CONFIG_FILE"]) == config_path.resolve()
    assert launched[1]["server_port"] == 8702
    assert launched[1]["auto_port"] is True


def test_metrics_dashboard_launcher_accepts_clear_and_legacy_path_keywords(tmp_path, monkeypatch):
    """Python callers should use clear dashboard path names, with legacy aliases preserved."""

    launched: list[dict[str, object]] = []

    class FakeProcess:
        pid = 226

    def fake_launch_streamlit_dashboard(entrypoint, **kwargs):
        launched.append({"entrypoint": entrypoint, **kwargs})
        return FakeProcess()

    monkeypatch.setattr(dashboard_launch, "launch_streamlit_dashboard", fake_launch_streamlit_dashboard)

    process = dashboard_launch.launch_metrics_dashboard(
        metrics_dataset_dir=tmp_path / "metrics_dashboard",
        dashboard_summary_table_dir=tmp_path / "dashboard_summaries",
        show=False,
    )
    legacy_process = dashboard_launch.launch_metrics_dashboard(
        metrics_root=tmp_path / "legacy_metrics_dashboard",
        summary_root=tmp_path / "legacy_dashboard_summaries",
        show=False,
    )

    assert process.pid == 226
    assert legacy_process.pid == 226
    clear_env = launched[0]["env"]
    legacy_env = launched[1]["env"]
    assert Path(clear_env["SVTK_METRICS_ROOT"]) == tmp_path / "metrics_dashboard"
    assert Path(clear_env["SVTK_SUMMARY_ROOT"]) == tmp_path / "dashboard_summaries"
    assert Path(legacy_env["SVTK_METRICS_ROOT"]) == tmp_path / "legacy_metrics_dashboard"
    assert Path(legacy_env["SVTK_SUMMARY_ROOT"]) == tmp_path / "legacy_dashboard_summaries"


def test_metrics_dashboard_launcher_rejects_conflicting_path_aliases(tmp_path):
    """Passing clear and legacy names with different paths should fail early."""

    with pytest.raises(ValueError, match="metrics_dataset_dir"):
        dashboard_launch.launch_metrics_dashboard(
            metrics_dataset_dir=tmp_path / "metrics_dashboard",
            metrics_root=tmp_path / "other_metrics_dashboard",
            dashboard_summary_table_dir=tmp_path / "dashboard_summaries",
        )

    with pytest.raises(ValueError, match="dashboard_summary_table_dir"):
        dashboard_launch.launch_metrics_dashboard(
            metrics_dataset_dir=tmp_path / "metrics_dashboard",
            dashboard_summary_table_dir=tmp_path / "dashboard_summaries",
            summary_root=tmp_path / "other_dashboard_summaries",
        )


def test_qc_dashboard_launcher_accepts_clear_and_legacy_path_keywords(tmp_path, monkeypatch):
    """Python callers should use qc_trace_summary_table, with trace_summary preserved."""

    launched: list[dict[str, object]] = []

    class FakeProcess:
        pid = 227

    def fake_launch_streamlit_dashboard(entrypoint, **kwargs):
        launched.append({"entrypoint": entrypoint, **kwargs})
        return FakeProcess()

    monkeypatch.setattr(dashboard_launch, "launch_streamlit_dashboard", fake_launch_streamlit_dashboard)

    process = dashboard_launch.launch_qc_dashboard(
        qc_trace_summary_table=tmp_path / "qc_trace_summary.parquet",
        show=False,
    )
    legacy_process = dashboard_launch.launch_qc_dashboard(
        trace_summary=tmp_path / "legacy_trace_summary.csv",
        show=False,
    )

    assert process.pid == 227
    assert legacy_process.pid == 227
    assert Path(launched[0]["env"]["SVTK_TRACE_SUMMARY"]) == tmp_path / "qc_trace_summary.parquet"
    assert Path(launched[1]["env"]["SVTK_TRACE_SUMMARY"]) == tmp_path / "legacy_trace_summary.csv"


def test_qc_dashboard_launcher_rejects_conflicting_path_aliases(tmp_path):
    """Passing clear and legacy QC trace-summary names with different paths should fail early."""

    with pytest.raises(ValueError, match="qc_trace_summary_table"):
        dashboard_launch.launch_qc_dashboard(
            qc_trace_summary_table=tmp_path / "qc_trace_summary.parquet",
            trace_summary=tmp_path / "other_trace_summary.csv",
        )


def test_dashboard_port_availability_detects_listening_socket() -> None:
    """Dashboard launch preflight should reject ports that already accept connections."""

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = int(server.getsockname()[1])

        assert dashboard_launch._port_is_available("127.0.0.1", port) is False
        with pytest.raises(RuntimeError, match=f"Port {port} is already in use"):
            dashboard_launch._raise_if_port_in_use("127.0.0.1", port)


def test_streamlit_launcher_reports_delayed_startup_failure(monkeypatch) -> None:
    """The launcher should not print a running dashboard after Streamlit exits during startup."""

    class FakeProcess:
        pid = 227
        returncode = 1

        def __init__(self) -> None:
            self.polls = 0

        def poll(self) -> int | None:
            self.polls += 1
            return None if self.polls == 1 else self.returncode

    launched = {}

    def fake_popen(command, env):
        launched["command"] = command
        launched["env"] = env
        return FakeProcess()

    monkeypatch.setattr(dashboard_launch, "_require_streamlit", lambda: None)
    monkeypatch.setattr(dashboard_launch, "_raise_if_port_in_use", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(dashboard_launch.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(dashboard_launch.time, "sleep", lambda _seconds: None)

    with pytest.raises(RuntimeError, match="exited during startup"):
        dashboard_launch.launch_streamlit_dashboard("app.py", server_port=8765, show=False, startup_timeout_s=1.0)

    assert launched["command"][:4] == [dashboard_launch.sys.executable, "-m", "streamlit", "run"]


def test_notebook_dashboard_launch_helper_returns_running_and_command_rows(monkeypatch):
    """Notebook launch orchestration should hide per-dashboard branching."""

    class FakeProcess:
        pid = 225
        spatial_vtk_server_port = 8751

    class FakeLaunchSettings:
        launch_metrics_dashboard = True
        launch_qc_dashboard = False
        metrics_port = 8750
        qc_port = 8752
        metrics_command = "svtk dashboard metrics --port 8750"
        qc_command = "svtk dashboard qc --port 8752"

        def metrics_launch_kwargs(self, *, show=True):
            return {
                "config_path": "config.yaml",
                "server_address": "0.0.0.0",
                "server_port": self.metrics_port,
                "auto_port": True,
                "proxy_mode": True,
                "show": show,
            }

        def qc_launch_kwargs(self, *, show=True):
            return {"config_path": "config.yaml", "server_port": self.qc_port, "show": show}

    called = {}

    def fake_launch_metrics_dashboard(**kwargs):
        called["metrics"] = kwargs
        return FakeProcess()

    monkeypatch.setattr(dashboard_launch, "launch_configured_metrics_dashboard", fake_launch_metrics_dashboard)
    result = dashboard_launch.launch_configured_dashboards_from_notebook_settings(FakeLaunchSettings(), show=False)
    status = result.status_frame()

    assert result.metrics_process is not None
    assert result.qc_process is None
    assert called["metrics"]["show"] is False
    assert {"item_type", "artifact_role", "artifact_label", "resolved_path", "path", "exists"} <= set(
        status.columns
    )
    assert status["item_type"].tolist() == ["dashboard_launch", "dashboard_launch"]
    assert status.loc[status["dashboard"].eq("metrics"), "name"].item() == "metrics_dashboard"
    assert status.loc[status["dashboard"].eq("metrics"), "artifact"].item() == "metrics_dashboard"
    assert status.loc[status["dashboard"].eq("metrics"), "artifact_label"].item() == "metrics dashboard"
    assert status.loc[status["dashboard"].eq("metrics"), "artifact_role"].item() == "dashboard_process"
    assert status.loc[status["dashboard"].eq("metrics"), "status"].item() == "running"
    assert status.loc[status["dashboard"].eq("metrics"), "resolved_path"].item() == ""
    assert status.loc[status["dashboard"].eq("metrics"), "path"].item() == ""
    assert bool(status.loc[status["dashboard"].eq("metrics"), "exists"].item()) is False
    assert status.loc[status["dashboard"].eq("metrics"), "resolved_port"].item() == 8751
    assert status.loc[status["dashboard"].eq("metrics"), "server_address"].item() == "0.0.0.0"
    assert bool(status.loc[status["dashboard"].eq("metrics"), "auto_port"].item()) is True
    assert bool(status.loc[status["dashboard"].eq("metrics"), "proxy_mode"].item()) is True
    assert bool(status.loc[status["dashboard"].eq("metrics"), "show"].item()) is False
    assert status.loc[status["dashboard"].eq("metrics"), "url"].item() == "http://127.0.0.1:8751"
    assert status.loc[status["dashboard"].eq("qc"), "status"].item() == "command"
    assert status.loc[status["dashboard"].eq("qc"), "server_address"].item() == "127.0.0.1"
    assert bool(status.loc[status["dashboard"].eq("qc"), "auto_port"].item()) is False
    assert bool(status.loc[status["dashboard"].eq("qc"), "proxy_mode"].item()) is False
    assert bool(status.loc[status["dashboard"].eq("qc"), "show"].item()) is False
    assert "svtk dashboard qc" in status.loc[status["dashboard"].eq("qc"), "terminal_command"].item()
    assert status.loc[status["dashboard"].eq("qc"), "name"].item() == "qc_dashboard"
    assert status.loc[status["dashboard"].eq("qc"), "artifact"].item() == "qc_dashboard"
    assert status.loc[status["dashboard"].eq("qc"), "artifact_label"].item() == "qc dashboard"
    assert status.loc[status["dashboard"].eq("qc"), "artifact_role"].item() == "dashboard_command"


def test_notebook_dashboard_launch_helper_reports_launch_errors(monkeypatch):
    """Launch failures should be displayable in notebooks when requested."""

    class FakeLaunchSettings:
        launch_metrics_dashboard = True
        launch_qc_dashboard = False
        metrics_port = 8750
        qc_port = 8752
        metrics_command = "svtk dashboard metrics --port 8750"
        qc_command = "svtk dashboard qc --port 8752"

        def metrics_launch_kwargs(self, *, show=True):
            return {"show": show}

        def qc_launch_kwargs(self, *, show=True):
            return {"show": show}

    def fake_launch_metrics_dashboard(**_kwargs):
        raise RuntimeError("port busy")

    monkeypatch.setattr(dashboard_launch, "launch_configured_metrics_dashboard", fake_launch_metrics_dashboard)
    result = dashboard_launch.launch_configured_dashboards_from_notebook_settings(FakeLaunchSettings())
    status = result.status_frame()

    assert result.metrics_process is None
    assert status.loc[status["dashboard"].eq("metrics"), "status"].item() == "error"
    assert "port busy" in status.loc[status["dashboard"].eq("metrics"), "message"].item()


def test_notebook_dashboard_launch_helper_can_report_qc_only():
    """QC-only notebooks should not show metrics dashboard fallback rows."""

    class FakeLaunchSettings:
        launch_metrics_dashboard = False
        launch_qc_dashboard = False
        metrics_port = 8750
        qc_port = 8752
        metrics_command = "svtk dashboard metrics --port 8750"
        qc_command = "svtk dashboard qc --port 8752"

        def metrics_launch_kwargs(self, *, show=True):
            return {"show": show}

        def qc_launch_kwargs(self, *, show=True):
            return {"show": show}

    result = dashboard_launch.launch_configured_dashboards_from_notebook_settings(
        FakeLaunchSettings(),
        dashboards=("qc",),
    )
    status = result.status_frame()

    assert result.metrics_process is None
    assert result.qc_process is None
    assert status["dashboard"].tolist() == ["qc"]
    assert status.loc[0, "status"] == "command"
    assert "svtk dashboard qc" in status.loc[0, "terminal_command"]


def test_dashboard_launch_detects_busy_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        with pytest.raises(RuntimeError, match="already in use"):
            _raise_if_port_in_use("127.0.0.1", port)

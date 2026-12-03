"""High-level QC table builders for public workflows.

Purpose
-------
This module creates the standard QC tables used by notebooks, CLI commands,
figures, metric filtering, dashboards, and manual-review exports.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
import re
import time
import warnings

import numpy as np
import pandas as pd

from spatial_vtk.config.metric_catalog import metric_group_for
from spatial_vtk.io import OutputReadiness, output_group
from spatial_vtk.io.inventory import build_file_inventory
from spatial_vtk.io.waveforms import WaveformPreprocessing, read_waveform_file, select_waveform_trace
from spatial_vtk.visualize.dashboard import write_manual_review_queue
from spatial_vtk.visualize.dashboard.exports import QUEUE_COLUMNS

if TYPE_CHECKING:
    from spatial_vtk.config.runtime import SpatialVTKConfig

_COMPARISON_METADATA_COLUMNS = (
    "event_title",
    "event_lat",
    "event_lon",
    "station_lat",
    "station_lon",
    "network",
    "magnitude",
    "distance_km",
    "azimuth_deg",
    "backazimuth_deg",
    "depth_km",
    "event_depth_km",
    "lat",
    "lon",
    "sta_lat",
    "sta_lon",
)

_TRACE_QC_REQUIRED_COLUMNS = (
    "source",
    "event_id",
    "station",
    "component",
    "passband",
    "qc_status",
    "qc_reason",
)

_TRACE_QC_PAYLOAD_COLUMNS = (
    "trace_start_s",
    "sample_interval_s",
    "valid_start_rel_s",
    "valid_end_rel_s",
    "valid_start_sample",
    "valid_end_sample",
)
_STRUCTURAL_MISSING_QC_REASONS = {
    "missing_component",
    "missing_station",
    "missing_trace",
    "missing_waveform_file",
    "missing_waveform_path",
}


@dataclass(frozen=True)
class QCSummaryWorkflowResult:
    """Result returned by :func:`run_qc_summary_workflow`.

    Parameters
    ----------
    paths
        Written output paths keyed by standard output table name.
    rows
        Row counts for tables materialized in memory during the workflow.
    elapsed_s
        Total wall time in seconds.
    """

    paths: dict[str, Path]
    rows: dict[str, int]
    elapsed_s: float

    def status_frame(self) -> pd.DataFrame:
        """Return one compact row per compact QC summary output."""

        records: list[dict[str, object]] = []
        for name, path in self.paths.items():
            exists = Path(path).exists()
            records.append(
                {
                    "name": name,
                    "artifact": name,
                    "artifact_label": f"{str(name).replace('_', ' ')} table",
                    "artifact_role": "output_table",
                    "status": "ready" if exists else "missing",
                    "status_reason": "ready" if exists else "missing",
                    "exists": exists,
                    "rows": self.rows.get(name),
                    "resolved_path": str(path),
                    "path": str(path),
                    "elapsed_s": self.elapsed_s,
                }
            )
        return pd.DataFrame(
            records,
            columns=[
                "name",
                "artifact",
                "artifact_label",
                "artifact_role",
                "status",
                "status_reason",
                "exists",
                "rows",
                "resolved_path",
                "path",
                "elapsed_s",
            ],
        )


@dataclass(frozen=True)
class StandardQCInputResult:
    """Configured Step 1 inputs and Step 2 outputs for the standard QC notebook."""

    stations: pd.DataFrame
    events: pd.DataFrame
    event_stations: pd.DataFrame
    outputs: object
    cfg: SpatialVTKConfig | None = None

    def status_frame(self) -> pd.DataFrame:
        """Return loaded input row counts and configured QC output status."""

        rows = [
            {
                "name": "stations",
                "artifact": "stations",
                "artifact_label": "prepared stations input table",
                "artifact_role": "input_table",
                "status": "loaded",
                "status_reason": "loaded",
                "exists": True,
                "table": "stations",
                "rows": len(self.stations),
                "resolved_path": "",
                "path": "",
            },
            {
                "name": "events",
                "artifact": "events",
                "artifact_label": "prepared events input table",
                "artifact_role": "input_table",
                "status": "loaded",
                "status_reason": "loaded",
                "exists": True,
                "table": "events",
                "rows": len(self.events),
                "resolved_path": "",
                "path": "",
            },
            {
                "name": "event_stations",
                "artifact": "event_stations",
                "artifact_label": "event-station records input table",
                "artifact_role": "input_table",
                "status": "loaded",
                "status_reason": "loaded",
                "exists": True,
                "table": "event_stations",
                "rows": len(self.event_stations),
                "resolved_path": "",
                "path": "",
            },
        ]
        input_status = pd.DataFrame(
            rows,
            columns=[
                "name",
                "artifact",
                "artifact_label",
                "artifact_role",
                "status",
                "status_reason",
                "exists",
                "table",
                "rows",
                "resolved_path",
                "path",
            ],
        )
        if not hasattr(self.outputs, "status_frame"):
            return input_status
        output_status = self.outputs.status_frame()
        if output_status.empty:
            return input_status
        if "status_reason" not in output_status.columns:
            output_status = output_status.assign(status_reason=output_status.get("status", ""))
        if "table" not in output_status.columns:
            output_status = output_status.assign(table="")
        if "rows" not in output_status.columns:
            output_status = output_status.assign(rows=pd.NA)
        return pd.concat([input_status, output_status], ignore_index=True, sort=False)

    def step_result(self, readiness: OutputReadiness, **values: Any) -> dict[str, Any]:
        """Return a JSON-friendly skipped-step result with path values encoded.

        Standard Step 2 notebooks use this as the fallback when
        ``run_notebook_step_if_needed(...)`` determines that a QC workflow is
        current. Keeping the fallback here avoids notebook-local result
        dictionaries and preserves the same payload shape as
        :func:`spatial_vtk.config.notebook_step_result`.
        """

        from spatial_vtk.config import notebook_step_result

        return notebook_step_result(readiness, **values)

    def qc_inventory_step_result(self, readiness: OutputReadiness) -> dict[str, Any]:
        """Return the standard fallback payload for the full QC inventory gate."""

        return self.step_result(
            readiness,
            qc_trace_summary_path=self.outputs.trace_qc_path,
            qc_inventory_path=self.outputs.qc_inventory_path,
            qc_inventory_overlap_path=self.outputs.qc_inventory_overlap_path,
        )

    def qc_overlap_step_result(self, readiness: OutputReadiness, *, scope: str | None = None) -> dict[str, Any]:
        """Return the standard fallback payload for the overlap QC sidecar gate."""

        values: dict[str, Any] = {"qc_inventory_overlap_path": self.outputs.qc_inventory_overlap_path}
        if scope is not None:
            values["scope"] = scope
        return self.step_result(readiness, **values)

    def qc_summary_step_result(self, readiness: OutputReadiness) -> dict[str, Any]:
        """Return the standard fallback payload for compact QC summary outputs."""

        return self.step_result(
            readiness,
            comparison_eligible_path=self.outputs.comparison_eligible_path,
        )

    def display_inventory_preview(
        self,
        *,
        nrows: int = 5,
        display_fn: Any | None = None,
    ) -> dict[str, object]:
        """Display a bounded preview of the configured metric QC inventory."""

        return self.outputs.display_table_previews(
            "qc_inventory",
            cfg=self.cfg,
            nrows=nrows,
            missing="skip",
            display_fn=display_fn,
        )

    def display_summary_previews(
        self,
        *,
        nrows: int = 5,
        display_fn: Any | None = None,
    ) -> dict[str, object]:
        """Display bounded previews of compact QC summary handoff tables."""

        return self.outputs.display_table_previews(
            {
                "comparison_eligible": "comparison_eligible_path",
                "manual_review_queue": "manual_queue_path",
            },
            cfg=self.cfg,
            nrows=nrows,
            missing="skip",
            display_fn=display_fn,
        )

    def compact_output_summary_frame(self) -> pd.DataFrame:
        """Return configured compact QC output paths for notebook display."""

        rows = [
            ("qc_inventory_overlap", "qc_inventory_overlap_path"),
            ("comparison_eligible", "comparison_eligible_path"),
            ("manual_review_queue", "manual_queue_path"),
        ]
        records = []
        for artifact, path_name in rows:
            path = getattr(self.outputs, path_name, None)
            path_text = None if path is None else str(path)
            records.append(
                {
                    "artifact": artifact,
                    "resolved_path": path_text,
                    "path": path_text,
                    "exists": bool(path is not None and Path(path).exists()),
                }
            )
        return pd.DataFrame(records, columns=["artifact", "resolved_path", "path", "exists"])

    def write_figures(
        self,
        settings: Any,
        *,
        cfg: SpatialVTKConfig | None = None,
        overwrite: bool = False,
    ) -> object:
        """Write compact QC figures from this configured Step 2 output bundle."""

        from spatial_vtk.visualize.qc import write_qc_figures_from_outputs

        return write_qc_figures_from_outputs(
            self.outputs,
            settings,
            cfg=cfg or self.cfg,
            overwrite=overwrite,
        )

    def write_waveform_comparison(
        self,
        *,
        component: str | None = "R",
        max_records: int | None = 12,
        max_distance_km: float | None = 50.0,
        chunksize: int = 1_000_000,
        overwrite: bool = False,
        event_id: str | Sequence[str] | None = None,
        passband: str | None = None,
        plot_options: dict[str, Any] | None = None,
        settings: Any | None = None,
    ) -> object:
        """Write a bounded post-QC waveform comparison from this output bundle."""

        from spatial_vtk.visualize.waveforms import write_waveform_comparison_from_notebook_settings

        if settings is None:
            # Default to the environment-backed waveform figure settings the
            # tutorial notebooks use.
            from spatial_vtk.config.notebook import notebook_figure_settings

            settings = notebook_figure_settings("waveform")
        return write_waveform_comparison_from_notebook_settings(
            self.outputs,
            settings,
            component=component,
            max_records=max_records,
            max_distance_km=max_distance_km,
            chunksize=chunksize,
            overwrite=overwrite,
            event_id=event_id,
            passband=passband,
            plot_options=plot_options,
        )


@dataclass(frozen=True)
class StandardQCWorkflowOutputResult:
    """Configured Step 2 QC output handles without loading large input tables."""

    outputs: object
    cfg: SpatialVTKConfig | None = None

    def status_frame(self) -> pd.DataFrame:
        """Return configured Step 2 QC output status."""

        return self.outputs.status_frame()

    def checkpoint_status_frame(self, *, sources: Sequence[str] = ("observed", "synthetic")) -> pd.DataFrame:
        """Return lightweight progress status for Step 2 QC checkpoint files.

        The frame reports the combined trace QC table, source-specific trace QC
        checkpoints, and the metric QC inventory checkpoint without loading
        full QC inventories into memory. CSV checkpoints are scanned in chunks
        using only identifier columns.
        """

        return qc_checkpoint_status_frame(
            trace_qc_path=self.outputs.trace_qc_path,
            qc_inventory_path=self.outputs.qc_inventory_path,
            sources=sources,
        )

    def step_result(self, readiness: OutputReadiness, **values: Any) -> dict[str, Any]:
        """Return a standard fallback payload for a skipped Step 2 QC gate."""

        from spatial_vtk.config import notebook_step_result

        return notebook_step_result(readiness, **values)

    def qc_inventory_step_result(self, readiness: OutputReadiness) -> dict[str, Any]:
        """Return the standard fallback payload for the full QC inventory gate."""

        return self.step_result(
            readiness,
            qc_trace_summary_path=self.outputs.trace_qc_path,
            qc_inventory_path=self.outputs.qc_inventory_path,
            qc_inventory_overlap_path=self.outputs.qc_inventory_overlap_path,
        )

    def qc_overlap_step_result(self, readiness: OutputReadiness, *, scope: str | None = None) -> dict[str, Any]:
        """Return the standard fallback payload for the overlap QC sidecar gate."""

        values: dict[str, Any] = {"qc_inventory_overlap_path": self.outputs.qc_inventory_overlap_path}
        if scope is not None:
            values["scope"] = scope
        return self.step_result(readiness, **values)

    def qc_summary_step_result(self, readiness: OutputReadiness) -> dict[str, Any]:
        """Return the standard fallback payload for compact QC summary outputs."""

        return self.step_result(
            readiness,
            comparison_eligible_path=self.outputs.comparison_eligible_path,
        )

    def display_summary_previews(
        self,
        *,
        nrows: int = 5,
        display_fn: Any | None = None,
    ) -> dict[str, object]:
        """Display bounded previews of compact Step 2 QC summary tables.

        This intentionally excludes the full trace QC and metric QC inventory
        tables, which can be large enough that notebooks should inspect them
        through summary products or explicit streaming tools instead.
        """

        return self.outputs.display_table_previews(
            {
                "retention": "retention_path",
                "event_station_retention": "event_station_retention_path",
                "availability": "availability_path",
                "post_qc_records": "post_qc_records_path",
                "drop_causes": "drop_causes_path",
                "drop_causes_overlap": "drop_causes_overlap_path",
            },
            cfg=self.cfg,
            nrows=nrows,
            missing="skip",
            display_fn=display_fn,
        )

    def write_figures(
        self,
        settings: Any,
        *,
        cfg: SpatialVTKConfig | None = None,
        overwrite: bool = False,
    ) -> object:
        """Write compact QC figures from this configured Step 2 output bundle."""

        from spatial_vtk.visualize.qc import write_qc_figures_from_outputs

        return write_qc_figures_from_outputs(
            self.outputs,
            settings,
            cfg=cfg or self.cfg,
            overwrite=overwrite,
        )

    def run_inventory_step_if_needed(
        self,
        context: Any,
        *,
        overwrite: bool = False,
        verbose: bool = True,
        current_message: str | None = "Full QC outputs are current; skipping QC Slurm submission.",
        script_name: str = "step02_build_qc_inventory.slurm",
        job_name: str = "svtk-step02-qc",
        walltime: str = "24:00:00",
        memory: str = "64G",
        cpus: int = 1,
        run_local: bool | None = None,
        section: str | None = "compute.slurm",
        display_fn: Any | None = None,
    ) -> object:
        """Run or submit full Step 2 QC inventory building when outputs are stale."""

        from spatial_vtk.config import run_notebook_step_if_needed
        from spatial_vtk.qc import run_qc_inventory_from_config

        config_path = _qc_result_config_path(self.cfg, context)
        run_scenario = _qc_result_run_scenario(self.cfg, context)
        readiness = qc_inventory_readiness_from_config(
            config_path=config_path,
            run_scenario=run_scenario,
            overwrite=overwrite,
            current_message=current_message,
        )
        result = run_notebook_step_if_needed(
            context,
            readiness,
            run_qc_inventory_from_config,
            kwargs={
                "config_path": str(config_path) if config_path is not None else None,
                "run_scenario": run_scenario,
                "verbose": verbose,
            },
            script_name=script_name,
            job_name=job_name,
            walltime=walltime,
            memory=memory,
            cpus=cpus,
            run_local=run_local,
            section=section,
            display_fn=display_fn,
        )
        return result or self.qc_inventory_step_result(readiness)

    def run_overlap_step_if_needed(
        self,
        context: Any,
        *,
        overwrite: bool = False,
        write_overwrite: bool = True,
        chunksize: int = 1_000_000,
        scope: str | None = None,
        verbose: bool = True,
        current_message: str | None = "Overlap QC sidecar is current; skipping.",
        script_name: str = "step02_qc_overlap_sidecar.slurm",
        job_name: str = "svtk-step02-overlap",
        walltime: str = "12:00:00",
        memory: str = "32G",
        cpus: int = 1,
        run_local: bool | None = None,
        section: str | None = "compute.slurm",
        display_fn: Any | None = None,
    ) -> object:
        """Run or submit observed/synthetic overlap QC sidecar writing when stale."""

        from spatial_vtk.config import run_notebook_step_if_needed

        config_path = _qc_result_config_path(self.cfg, context)
        run_scenario = _qc_result_run_scenario(self.cfg, context)
        readiness = qc_overlap_readiness_from_config(
            config_path=config_path,
            run_scenario=run_scenario,
            overwrite=overwrite,
            current_message=current_message,
        )
        result = run_notebook_step_if_needed(
            context,
            readiness,
            write_qc_inventory_overlap_from_config,
            kwargs={
                "config_path": str(config_path) if config_path is not None else None,
                "run_scenario": run_scenario,
                "chunksize": chunksize,
                "overwrite": write_overwrite,
                "verbose": verbose,
                "scope": scope,
            },
            script_name=script_name,
            job_name=job_name,
            walltime=walltime,
            memory=memory,
            cpus=cpus,
            run_local=run_local,
            section=section,
            display_fn=display_fn,
        )
        return result or self.qc_overlap_step_result(readiness, scope=scope)

    def run_summary_step_if_needed(
        self,
        context: Any,
        *,
        overwrite: bool = False,
        write_overwrite: bool = True,
        chunksize: int = 1_000_000,
        verbose: bool = True,
        current_message: str | None = "Compact QC summary tables are current; skipping.",
        script_name: str = "step02_qc_summary_tables.slurm",
        job_name: str = "svtk-step02-summaries",
        walltime: str = "12:00:00",
        memory: str = "32G",
        cpus: int = 1,
        run_local: bool | None = None,
        section: str | None = "compute.slurm",
        display_fn: Any | None = None,
    ) -> object:
        """Run or submit compact Step 2 QC summary table writing when stale."""

        from spatial_vtk.config import run_notebook_step_if_needed

        config_path = _qc_result_config_path(self.cfg, context)
        run_scenario = _qc_result_run_scenario(self.cfg, context)
        readiness = qc_summary_readiness_from_config(
            config_path=config_path,
            run_scenario=run_scenario,
            overwrite=overwrite,
            current_message=current_message,
        )
        result = run_notebook_step_if_needed(
            context,
            readiness,
            run_qc_summary_workflow_from_config,
            kwargs={
                "config_path": str(config_path) if config_path is not None else None,
                "run_scenario": run_scenario,
                "chunksize": chunksize,
                "overwrite": write_overwrite,
                "verbose": verbose,
            },
            script_name=script_name,
            job_name=job_name,
            walltime=walltime,
            memory=memory,
            cpus=cpus,
            run_local=run_local,
            section=section,
            display_fn=display_fn,
        )
        return result or self.qc_summary_step_result(readiness)


def load_standard_qc_workflow_outputs(
    *,
    cfg: SpatialVTKConfig | None = None,
    qc_group_name: str = "step_02_qc",
) -> StandardQCWorkflowOutputResult:
    """Load standard Step 2 QC output handles without table reads.

    Parameters
    ----------
    cfg
        Active Spatial-VTK config. When omitted, the active config is used by
        the underlying output-group helper.
    qc_group_name
        Output-group name for Step 2 QC outputs.

    Returns
    -------
    StandardQCWorkflowOutputResult
        Configured Step 2 output group and status-frame helper for large-run
        notebooks that should not load Step 1 tables in setup cells.
    """

    return StandardQCWorkflowOutputResult(outputs=output_group(qc_group_name, cfg=cfg), cfg=cfg)


def qc_checkpoint_status_frame(
    *,
    trace_qc_path: str | Path | None = None,
    qc_inventory_path: str | Path | None = None,
    sources: Sequence[str] = ("observed", "synthetic"),
) -> pd.DataFrame:
    """Return lightweight row/key counts for QC checkpoint outputs.

    Parameters
    ----------
    trace_qc_path
        Combined waveform QC table path. Source-specific checkpoint paths are
        inferred next to this table using the same names as
        ``build_waveform_qc_summary``.
    qc_inventory_path
        Metric QC inventory checkpoint/table path.
    sources
        Source labels used to infer per-source waveform QC checkpoint paths.

    Returns
    -------
    pandas.DataFrame
        One row per configured checkpoint with path existence, row counts, and
        completed key counts. This is safe for notebooks because CSV scans use
        bounded chunks and only identifier columns.
    """

    records: list[dict[str, object]] = []
    if trace_qc_path is not None:
        trace_path = Path(trace_qc_path).expanduser()
        records.append(
            _qc_checkpoint_status_record(
                name="qc_trace_summary_path",
                artifact="qc_trace_summary",
                artifact_label="combined waveform QC table",
                checkpoint_role="combined_trace_qc",
                path=trace_path,
                source="",
            )
        )
        for source in sources:
            source_key = str(source).strip().lower()
            if not source_key:
                continue
            source_path = _source_checkpoint_path(trace_path, source_key)
            records.append(
                _qc_checkpoint_status_record(
                    name=f"qc_trace_summary_{source_key}_checkpoint_path",
                    artifact=f"qc_trace_summary_{source_key}_checkpoint",
                    artifact_label=f"{source_key} waveform QC checkpoint",
                    checkpoint_role="source_trace_qc",
                    path=source_path,
                    source=source_key,
                )
            )
    if qc_inventory_path is not None:
        inventory_path = Path(qc_inventory_path).expanduser()
        records.append(
            _qc_checkpoint_status_record(
                name="qc_inventory_path",
                artifact="qc_inventory",
                artifact_label="metric QC inventory checkpoint",
                checkpoint_role="metric_qc",
                path=inventory_path,
                source="",
            )
        )
    return pd.DataFrame(
        records,
        columns=[
            "name",
            "artifact",
            "artifact_label",
            "artifact_role",
            "checkpoint_role",
            "source",
            "status",
            "status_reason",
            "exists",
            "row_count",
            "completed_event_station_records",
            "completed_component_groups",
            "resolved_path",
            "path",
        ],
    )


def load_standard_qc_inputs(
    *,
    cfg: SpatialVTKConfig | None = None,
    ingest_group_name: str = "step_01_ingest",
    qc_group_name: str = "step_02_qc",
) -> StandardQCInputResult:
    """Load standard Step 2 QC notebook inputs through configured output groups.

    Parameters
    ----------
    cfg
        Active Spatial-VTK config. When omitted, the active config is used by
        the underlying output-group helpers.
    ingest_group_name, qc_group_name
        Output-group names for Step 1 prepared metadata and Step 2 QC outputs.

    Returns
    -------
    StandardQCInputResult
        Loaded prepared station/event/event-station tables and the configured
        Step 2 output group.
    """

    ingest_outputs = output_group(ingest_group_name, cfg=cfg)
    qc_outputs = output_group(qc_group_name, cfg=cfg)
    ingest_tables = ingest_outputs.load_tables(
        {
            "stations": "prepared_stations_path",
            "events": "prepared_events_path",
            "event_stations": "event_station_path",
        },
        cfg=cfg,
    )
    return StandardQCInputResult(
        stations=ingest_tables["stations"],
        events=ingest_tables["events"],
        event_stations=ingest_tables["event_stations"],
        outputs=qc_outputs,
        cfg=cfg,
    )


def _qc_result_config_path(cfg: SpatialVTKConfig | None, context: Any | None) -> object | None:
    """Return the config path carried by a QC result or notebook context."""

    value = getattr(cfg, "config_path", None)
    return value if value is not None else getattr(context, "config_path", None)


def _qc_result_run_scenario(cfg: SpatialVTKConfig | None, context: Any | None) -> str | None:
    """Return the active run scenario carried by a QC result or context."""

    value = getattr(cfg, "run_scenario", None)
    return value if value is not None else getattr(context, "run_scenario", None)


def _workflow_config(*, config_path: str | Path | None, run_scenario: str | None) -> SpatialVTKConfig:
    """Return an activated config for a config-backed QC workflow."""

    SpatialVTKConfig = _spatial_vtk_config_type()
    if config_path is not None:
        return SpatialVTKConfig.from_file(config_path, run_scenario=run_scenario).activate()
    cfg = _active_config()
    if run_scenario:
        return SpatialVTKConfig.from_file(cfg.config_path, run_scenario=run_scenario).activate()
    return cfg


def qc_inventory_readiness_from_config(
    *,
    config_path: str | Path | None = None,
    run_scenario: str | None = None,
    qc_group_name: str = "step_02_qc",
    overwrite: bool = False,
    current_message: str | None = "Full QC outputs are current; skipping rebuild.",
    rebuild_message: str | None = None,
) -> OutputReadiness:
    """Return readiness for configured full QC trace and inventory tables.

    Standard notebooks should normally call
    ``load_standard_qc_workflow_outputs(...).run_inventory_step_if_needed(...)``
    so stale-output checks, Slurm/local execution, and skipped-step payloads
    stay on the configured Step 2 result object. Use this direct readiness
    helper from scripts or custom orchestration that already owns execution
    control.

    The readiness check only inspects configured paths and file freshness; it
    does not load waveform or QC tables. ``overwrite`` and message parameters
    are passed through to the output readiness decision so callers can keep a
    single visible rerun control without rebuilding the input/output contract.
    """

    config = _workflow_config(config_path=config_path, run_scenario=run_scenario)
    outputs = output_group(qc_group_name, cfg=config)
    return outputs.readiness(
        ("trace_qc_path", "qc_inventory_path"),
        inputs=("event_station_path",),
        sources=("event_station_path",),
        overwrite=overwrite,
        missing_input_message="Event-station records are not ready yet.",
        current_message=current_message,
        rebuild_message=rebuild_message,
    )


def qc_overlap_readiness_from_config(
    *,
    config_path: str | Path | None = None,
    run_scenario: str | None = None,
    qc_group_name: str = "step_02_qc",
    overwrite: bool = False,
    current_message: str | None = "Overlap QC sidecar is current; skipping rebuild.",
    rebuild_message: str | None = None,
) -> OutputReadiness:
    """Return readiness for the configured observed/synthetic overlap QC sidecar.

    Standard notebooks should normally call
    ``load_standard_qc_workflow_outputs(...).run_overlap_step_if_needed(...)``
    so the Step 2 result object owns the readiness check and skipped-step
    payload. Use this direct readiness helper from scripts or custom
    orchestration that already owns execution control.
    """

    config = _workflow_config(config_path=config_path, run_scenario=run_scenario)
    outputs = output_group(qc_group_name, cfg=config)
    return outputs.readiness(
        "qc_inventory_overlap_path",
        inputs=("qc_inventory_path", "event_station_path"),
        sources=("qc_inventory_path", "event_station_path"),
        overwrite=overwrite,
        missing_input_message="Full QC inventory or event-station records are not ready yet.",
        current_message=current_message,
        rebuild_message=rebuild_message,
    )


def qc_summary_readiness_from_config(
    *,
    config_path: str | Path | None = None,
    run_scenario: str | None = None,
    qc_group_name: str = "step_02_qc",
    overwrite: bool = False,
    current_message: str | None = "Compact QC summary tables are current; skipping rebuild.",
    rebuild_message: str | None = None,
) -> OutputReadiness:
    """Return readiness for configured compact QC summary and review tables.

    Standard notebooks should normally call
    ``load_standard_qc_workflow_outputs(...).run_summary_step_if_needed(...)``
    so compact table freshness, local/Slurm execution, and skipped-step payloads
    stay on the configured Step 2 result object. Use this direct readiness
    helper from scripts or custom orchestration that already owns execution
    control.
    """

    config = _workflow_config(config_path=config_path, run_scenario=run_scenario)
    outputs = output_group(qc_group_name, cfg=config)
    return outputs.readiness(
        (
            "comparison_eligible_path",
            "retention_path",
            "event_station_retention_path",
            "availability_path",
            "post_qc_records_path",
            "drop_causes_overlap_path",
            "drop_causes_path",
            "manual_queue_path",
        ),
        inputs=("qc_inventory_overlap_path",),
        sources=("qc_inventory_overlap_path", "qc_inventory_path"),
        overwrite=overwrite,
        missing_input_message="Overlap QC sidecar is not ready yet.",
        current_message=current_message,
        rebuild_message=rebuild_message,
    )


def _progress(verbose: bool, message: str) -> None:
    """Print one flushed progress message when verbose mode is enabled."""

    if verbose:
        print(message, flush=True)


def _format_duration(seconds: float) -> str:
    """Format elapsed seconds for progress messages."""

    seconds = max(float(seconds), 0.0)
    if seconds < 60.0:
        return f"{seconds:.1f}s"
    minutes, remaining = divmod(int(seconds), 60)
    if minutes < 60:
        return f"{minutes}m{remaining:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m{remaining:02d}s"


def _progress_status(prefix: str, current: int, total: int, start_time: float) -> str:
    """Return a progress message with elapsed time, rate, and ETA."""

    elapsed = max(time.monotonic() - float(start_time), 0.0)
    rate = float(current) / elapsed if elapsed > 0 else 0.0
    remaining = max(int(total) - int(current), 0)
    eta = remaining / rate if rate > 0 else 0.0
    return (
        f"{prefix}: record {current}/{total} "
        f"(elapsed {_format_duration(elapsed)}, {rate:.2f} records/s, ETA {_format_duration(eta)})"
    )


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    """Return the singular or plural form for a count."""

    return singular if int(count) == 1 else (plural or f"{singular}s")


def _load_qc_checkpoint(path: str | Path | None) -> pd.DataFrame:
    """Load an existing QC checkpoint table if present."""

    if path is None:
        return pd.DataFrame()
    checkpoint = Path(path).expanduser()
    if not checkpoint.exists():
        return pd.DataFrame()
    try:
        return _read_table(checkpoint)
    except Exception as exc:
        warnings.warn(
            f"Could not read QC checkpoint {checkpoint}; starting from an empty checkpoint. "
            f"Original error: {exc}",
            RuntimeWarning,
            stacklevel=2,
        )
        return pd.DataFrame()


def _write_qc_checkpoint(df: pd.DataFrame, path: str | Path | None) -> None:
    """Write one QC checkpoint table when a path is configured."""

    if path is None:
        return
    checkpoint = Path(path).expanduser()
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    _write_table(df, checkpoint)


def _reset_qc_checkpoint(path: str | Path | None) -> None:
    """Remove one checkpoint table when a non-resume run should start fresh."""

    if path is None:
        return
    checkpoint = Path(path).expanduser()
    checkpoint.unlink(missing_ok=True)


def _append_qc_checkpoint_rows(rows: list[dict[str, object]], path: str | Path | None) -> None:
    """Append newly generated rows to one CSV checkpoint table."""

    if path is None or not rows:
        return
    checkpoint = Path(path).expanduser()
    suffix = checkpoint.suffix.lower()
    if suffix not in {"", ".csv"}:
        existing = _load_qc_checkpoint(checkpoint)
        combined = pd.concat([existing, pd.DataFrame(rows)], ignore_index=True) if not existing.empty else pd.DataFrame(rows)
        _write_qc_checkpoint(combined, checkpoint)
        return
    if not suffix:
        checkpoint = checkpoint.with_suffix(".csv")
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    write_header = not checkpoint.exists() or checkpoint.stat().st_size == 0
    frame = pd.DataFrame(rows)
    if not write_header:
        frame = frame.reindex(columns=_table_columns(checkpoint))
    frame.to_csv(checkpoint, mode="a", header=write_header, index=False)


def _source_checkpoint_path(path: str | Path | None, source: str) -> Path | None:
    """Return a source-specific checkpoint path next to the combined table."""

    if path is None:
        return None
    checkpoint = Path(path).expanduser()
    suffix = checkpoint.suffix or ".csv"
    stem = checkpoint.name[: -len(checkpoint.suffix)] if checkpoint.suffix else checkpoint.name
    return checkpoint.with_name(f"{stem}.{str(source).strip().lower()}.checkpoint{suffix}")


def _combine_csv_checkpoints(paths: Sequence[Path], output_path: str | Path) -> Path:
    """Combine source CSV checkpoints without loading them all into memory."""

    target = Path(output_path).expanduser()
    suffix = target.suffix.lower()
    if suffix not in {"", ".csv"}:
        raise ValueError("Disk-backed QC checkpoint combining currently requires a CSV output path.")
    if not suffix:
        target = target.with_suffix(".csv")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f".{target.name}.tmp")
    wrote_header = False
    with tmp_path.open("w", encoding="utf-8") as output:
        for path in paths:
            checkpoint = Path(path).expanduser()
            if not checkpoint.exists() or checkpoint.stat().st_size == 0:
                continue
            with checkpoint.open("r", encoding="utf-8") as handle:
                header = handle.readline()
                if not header:
                    continue
                if not wrote_header:
                    output.write(header)
                    wrote_header = True
                for line in handle:
                    output.write(line)
    if not wrote_header:
        pd.DataFrame().to_csv(tmp_path, index=False)
    tmp_path.replace(target)
    return target


def _metric_qc_completed_records(df: pd.DataFrame) -> set[tuple[str, str]]:
    """Return completed event/station records from a metric-QC checkpoint."""

    required = {"event_id", "station"}
    if df.empty or not required <= set(df.columns):
        return set()
    return {
        (str(row["event_id"]).strip(), str(row["station"]).strip().upper())
        for _, row in df.loc[:, ["event_id", "station"]].drop_duplicates().iterrows()
    }


def _metric_qc_completed_records_from_path(path: str | Path | None) -> tuple[set[tuple[str, str]], int]:
    """Return completed event/station keys and row count without loading full rows."""

    if path is None:
        return set(), 0
    checkpoint = Path(path).expanduser()
    if not checkpoint.exists() or checkpoint.stat().st_size == 0:
        return set(), 0
    suffix = checkpoint.suffix.lower()
    if suffix in {"", ".csv"}:
        try:
            if not {"event_id", "station"} <= set(_table_columns(checkpoint)):
                return set(), 0
            completed: set[tuple[str, str]] = set()
            row_count = 0
            for chunk in pd.read_csv(
                checkpoint,
                usecols=["event_id", "station"],
                chunksize=1_000_000,
                low_memory=False,
            ):
                row_count += len(chunk)
                completed.update(_metric_qc_completed_records(chunk))
            return completed, row_count
        except Exception as exc:
            warnings.warn(
                f"Could not scan metric QC checkpoint completion keys from {checkpoint}; "
                "resume will treat the checkpoint as empty. "
                f"Original error: {exc}",
                RuntimeWarning,
                stacklevel=2,
            )
            return set(), 0
    if suffix in {".parquet", ".pq"}:
        try:
            checkpoint_rows = pd.read_parquet(checkpoint, columns=["event_id", "station"])
        except Exception as exc:
            warnings.warn(
                f"Could not scan metric QC checkpoint completion keys from {checkpoint}; "
                "resume will treat the checkpoint as empty. "
                f"Original error: {exc}",
                RuntimeWarning,
                stacklevel=2,
            )
            return set(), 0
        return _metric_qc_completed_records(checkpoint_rows), len(checkpoint_rows)
    checkpoint_rows = _load_qc_checkpoint(checkpoint)
    return _metric_qc_completed_records(checkpoint_rows), len(checkpoint_rows)


def _qc_checkpoint_status_record(
    *,
    name: str,
    artifact: str,
    artifact_label: str,
    checkpoint_role: str,
    path: Path | None,
    source: str,
) -> dict[str, object]:
    """Return one lightweight QC checkpoint status row."""

    if path is None:
        return {
            "name": name,
            "artifact": artifact,
            "artifact_label": artifact_label,
            "artifact_role": "qc_checkpoint",
            "checkpoint_role": checkpoint_role,
            "source": source,
            "status": "unconfigured",
            "status_reason": "unconfigured",
            "exists": False,
            "row_count": 0,
            "completed_event_station_records": 0,
            "completed_component_groups": 0,
            "resolved_path": "",
            "path": "",
        }
    checkpoint = Path(path).expanduser()
    exists = checkpoint.exists()
    if checkpoint_role == "metric_qc":
        completed_record_keys, row_count = _metric_qc_completed_records_from_path(checkpoint)
        completed_records = len(completed_record_keys)
        component_groups = 0
    else:
        completed_records, component_groups, row_count = _waveform_qc_completed_counts_from_path(checkpoint)
    return {
        "name": name,
        "artifact": artifact,
        "artifact_label": artifact_label,
        "artifact_role": "qc_checkpoint",
        "checkpoint_role": checkpoint_role,
        "source": source,
        "status": "ready" if exists else "missing",
        "status_reason": "ready" if exists else "missing",
        "exists": bool(exists),
        "row_count": int(row_count),
        "completed_event_station_records": int(completed_records),
        "completed_component_groups": int(component_groups),
        "resolved_path": str(checkpoint),
        "path": str(checkpoint),
    }


def _waveform_qc_completed_counts_from_path(path: str | Path | None) -> tuple[int, int, int]:
    """Return event/station, component-group, and row counts for a trace QC table."""

    if path is None:
        return 0, 0, 0
    checkpoint = Path(path).expanduser()
    if not checkpoint.exists() or checkpoint.stat().st_size == 0:
        return 0, 0, 0
    required = ["source", "event_id", "station", "component"]
    suffix = checkpoint.suffix.lower()
    try:
        if suffix in {"", ".csv"}:
            columns = set(_table_columns(checkpoint))
            if not set(required) <= columns:
                return 0, 0, _csv_row_count(checkpoint)
            event_station_keys: set[tuple[str, str, str]] = set()
            component_keys: set[tuple[str, str, str, str]] = set()
            row_count = 0
            for chunk in pd.read_csv(
                checkpoint,
                usecols=required,
                chunksize=1_000_000,
                low_memory=False,
            ):
                row_count += len(chunk)
                _update_waveform_qc_key_counts(chunk, event_station_keys, component_keys)
            return len(event_station_keys), len(component_keys), row_count
        if suffix in {".parquet", ".pq"}:
            frame = pd.read_parquet(checkpoint, columns=required)
            event_station_keys: set[tuple[str, str, str]] = set()
            component_keys: set[tuple[str, str, str, str]] = set()
            _update_waveform_qc_key_counts(frame, event_station_keys, component_keys)
            return len(event_station_keys), len(component_keys), len(frame)
        frame = _load_qc_checkpoint(checkpoint)
        if frame.empty or not set(required) <= set(frame.columns):
            return 0, 0, len(frame)
        event_station_keys: set[tuple[str, str, str]] = set()
        component_keys: set[tuple[str, str, str, str]] = set()
        _update_waveform_qc_key_counts(frame, event_station_keys, component_keys)
        return len(event_station_keys), len(component_keys), len(frame)
    except Exception as exc:
        warnings.warn(
            f"Could not scan waveform QC checkpoint completion keys from {checkpoint}; "
            "checkpoint status will report zero completed keys. "
            f"Original error: {exc}",
            RuntimeWarning,
            stacklevel=2,
        )
        return 0, 0, 0


def _update_waveform_qc_key_counts(
    df: pd.DataFrame,
    event_station_keys: set[tuple[str, str, str]],
    component_keys: set[tuple[str, str, str, str]],
) -> None:
    """Update waveform QC event-station and component key sets from one frame."""

    if df.empty:
        return
    work = df.loc[:, ["source", "event_id", "station", "component"]].drop_duplicates()
    for row in work.itertuples(index=False):
        source = str(row.source).strip().lower()
        event_id = str(row.event_id).strip()
        station = str(row.station).strip().upper()
        component = str(row.component).strip().upper()
        event_station_keys.add((source, event_id, station))
        component_keys.add((source, event_id, station, component))


def _csv_row_count(path: Path) -> int:
    """Return data-row count for a CSV without loading it."""

    try:
        with path.open("r", encoding="utf-8") as handle:
            line_count = sum(1 for _line in handle)
    except OSError:
        return 0
    return max(line_count - 1, 0)


def filter_event_station_records_for_source_overlap(
    event_station_records: pd.DataFrame | str | Path,
    *,
    sources: Sequence[str] = ("observed", "synthetic"),
    scope: str = "event_station",
) -> pd.DataFrame:
    """Keep event-station rows that have overlapping observed/synthetic data.

    ``scope="event"`` keeps all station rows for events that have at least one
    row with each requested source. ``scope="event_station"`` keeps only rows
    where that specific event/station has every requested source.
    """

    records = _read_table(event_station_records).copy()
    missing = [column for column in ("event_id", "station") if column not in records.columns]
    if missing:
        raise KeyError(f"event_station_records is missing required columns: {missing}")
    records = records.drop_duplicates(["event_id", "station"]).copy()
    if records.empty:
        return records
    scope_key = _normalize_source_overlap_scope(scope)
    source_keys = tuple(str(source).strip().lower() for source in sources if str(source).strip())
    availability = records.loc[:, ["event_id", "station"]].copy()
    availability["event_id"] = availability["event_id"].astype(str)
    availability["station"] = availability["station"].astype(str).str.strip().str.upper()
    for source in source_keys:
        availability[f"__has_{source}"] = records.apply(lambda row: _record_has_source_data(row, source), axis=1).astype(bool)
    source_columns = [f"__has_{source}" for source in source_keys]
    if not source_columns:
        return records.reset_index(drop=True)
    if scope_key == "event":
        event_status = availability.groupby("event_id", dropna=False)[source_columns].any()
        keep_events = event_status.loc[event_status.all(axis=1)].index.astype(str)
        out = records.loc[records["event_id"].astype(str).isin(keep_events)].copy()
    else:
        keep_mask = availability[source_columns].all(axis=1)
        out = records.loc[keep_mask.to_numpy()].copy()
    return out.reset_index(drop=True)


def write_qc_inventory_overlap_from_full(
    qc_inventory: pd.DataFrame | str | Path,
    event_station_records: pd.DataFrame | str | Path,
    output_path: str | Path | None = None,
    *,
    scope: str = "event_station",
    require_trace_overlap: bool = True,
    chunksize: int = 1_000_000,
    overwrite: bool = True,
    verbose: bool = False,
    cfg: SpatialVTKConfig | None = None,
) -> Path:
    """Write a QC inventory sidecar restricted to observed/synthetic overlap.

    The canonical ``qc_inventory`` can contain observed-only or synthetic-only
    rows that are useful for source-specific diagnostics. Comparison metrics
    only make sense where both sources are present for the same event-station
    record and trace component, so this helper streams the full inventory and
    writes a smaller sidecar for downstream metric and plotting steps without
    recomputing QC.
    """

    output = Path(
        output_path
        if output_path is not None
        else _resolve_output_path("qc_inventory_overlap", kind="table", cfg=cfg, create_parent=True)
    ).expanduser()
    suffix = output.suffix.lower()
    if suffix not in {"", ".csv", ".parquet", ".pq"}:
        raise ValueError("Overlap QC inventory sidecars must be CSV or Parquet files.")
    if not suffix:
        output = output.with_suffix(".parquet")
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() and not overwrite:
        _progress(verbose, f"QC overlap inventory: reusing existing {output}")
        return output

    overlap_records = filter_event_station_records_for_source_overlap(event_station_records, scope=scope)
    scope_key = _normalize_source_overlap_scope(scope)
    if overlap_records.empty:
        event_ids: set[str] = set()
        event_station_keys: set[tuple[str, str]] = set()
    elif scope_key == "event":
        event_ids = {str(value).strip() for value in overlap_records["event_id"] if str(value).strip()}
        event_station_keys = set()
    else:
        event_ids = set()
        event_station_keys = {
            (str(row["event_id"]).strip(), str(row["station"]).strip().upper())
            for _, row in overlap_records.loc[:, ["event_id", "station"]].iterrows()
            if str(row["event_id"]).strip() and str(row["station"]).strip()
        }
    _progress(
        verbose,
        "QC overlap inventory: "
        f"{len(overlap_records)} overlapping event-station {_plural(len(overlap_records), 'record')} "
        f"(scope={scope_key}, trace_overlap={'yes' if require_trace_overlap else 'no'})",
    )

    is_parquet_output = output.suffix.lower() in {".parquet", ".pq"}
    tmp_output = output.with_name(f".{output.name}.tmp") if is_parquet_output else output
    tmp_output.unlink(missing_ok=True)
    wrote_header = False
    parquet_writer = None
    parquet_schema = None
    template_columns: list[str] | None = None
    input_rows = 0
    output_rows = 0
    start_time = time.monotonic()
    if is_parquet_output:
        import pyarrow as pa
        import pyarrow.parquet as pq
    try:
        for index, chunk in enumerate(
            _iter_qc_complete_chunks(
                qc_inventory,
                chunksize=chunksize,
                usecols=None,
                csv_dtype=str if is_parquet_output else None,
            ),
            start=1,
        ):
            if template_columns is None:
                template_columns = list(chunk.columns)
            missing = [column for column in ("event_id", "station") if column not in chunk.columns]
            if missing:
                raise KeyError(f"QC inventory is missing required columns: {missing}")
            input_rows += len(chunk)
            if scope_key == "event":
                mask = chunk["event_id"].astype(str).str.strip().isin(event_ids)
            else:
                event_values = chunk["event_id"].astype(str).str.strip()
                station_values = chunk["station"].astype(str).str.strip().str.upper()
                mask = pd.Series(
                    [(event_id, station) in event_station_keys for event_id, station in zip(event_values, station_values)],
                    index=chunk.index,
                )
            selected = chunk.loc[mask].copy()
            if require_trace_overlap and not selected.empty:
                selected = _filter_qc_trace_overlap_chunk(selected)
            if selected.empty:
                _progress(verbose, f"QC overlap inventory: chunk {index} scanned {len(chunk)} row(s), wrote 0")
                continue
            if is_parquet_output:
                selected = selected.fillna("").astype(str)
                table = pa.Table.from_pandas(selected, preserve_index=False)
                if parquet_writer is None:
                    parquet_schema = table.schema
                    parquet_writer = pq.ParquetWriter(tmp_output, parquet_schema, compression="snappy")
                else:
                    table = pa.Table.from_pandas(
                        selected.reindex(columns=parquet_schema.names),
                        schema=parquet_schema,
                        preserve_index=False,
                    )
                parquet_writer.write_table(table)
            else:
                selected.to_csv(output, mode="a", header=not wrote_header, index=False)
            wrote_header = True
            output_rows += len(selected)
            _progress(
                verbose,
                f"QC overlap inventory: chunk {index} scanned {len(chunk)} row(s), "
                f"wrote {len(selected)} ({output_rows} total)",
            )
    finally:
        if parquet_writer is not None:
            parquet_writer.close()
    if not wrote_header:
        if template_columns is None:
            template_columns = _table_columns(qc_inventory)
        empty = pd.DataFrame(columns=template_columns)
        if is_parquet_output:
            empty.to_parquet(tmp_output, index=False)
        else:
            empty.to_csv(output, index=False)
    if is_parquet_output:
        tmp_output.replace(output)
    _progress(
        verbose,
        f"QC overlap inventory: wrote {output_rows}/{input_rows} row(s) to {output} "
        f"in {_format_duration(time.monotonic() - start_time)}",
    )
    return output


def build_metric_qc_summary(
    event_station_records: pd.DataFrame | str | Path,
    *,
    metrics: Sequence[str],
    components: Sequence[str],
    passbands: Sequence[str | Sequence[float]],
    spectral_periods_s: Sequence[float] = (),
    sources: Sequence[str] = ("observed", "synthetic"),
    synthetic_max_frequency_hz: float | None = None,
    observed_available: bool = True,
    synthetic_available: bool = True,
    require_source_overlap: bool = False,
    source_overlap_scope: str = "event_station",
    trace_qc_summary: pd.DataFrame | str | Path | None = None,
    verbose: bool = False,
    progress_interval: int = 25,
    checkpoint_path: str | Path | None = None,
    resume: bool = True,
    checkpoint_interval: int = 25,
    return_result: bool = True,
) -> pd.DataFrame:
    """Build a side-specific metric QC summary from event-station records.

    Parameters
    ----------
    event_station_records
        Event-station table with at least ``event_id`` and ``station`` columns.
    metrics, components, passbands
        Requested metrics, components, and period bands.
    spectral_periods_s
        Periods to check for spectral metrics.
    sources
        Sources to include, usually ``observed`` and ``synthetic``.
    synthetic_max_frequency_hz
        Maximum valid synthetic frequency. Synthetic spectral periods shorter
        than ``1 / synthetic_max_frequency_hz`` fail QC.
    observed_available, synthetic_available
        Default availability values when the input table does not include
        source-specific availability columns.
    require_source_overlap
        When true, metric QC is generated only for event-station records whose
        event or event-station has both observed and synthetic data.
    source_overlap_scope
        ``"event"`` keeps all records for events that have both sources
        somewhere. ``"event_station"`` keeps only rows where that specific
        event/station has both sources; this is the default for comparison
        metric workflows.
    trace_qc_summary
        Optional side-specific waveform QC table. When provided, failed
        source/event/station/component/passband rows fail matching metric rows.
    verbose
        Print progress messages while building QC rows.
    progress_interval
        Number of event-station records between progress messages.
    checkpoint_path
        Optional table path where intermediate QC rows are written.
    resume
        When true and ``checkpoint_path`` exists, skip event/station records
        already present in that checkpoint.
    checkpoint_interval
        Number of event-station records between checkpoint writes.
    return_result
        When false, append checkpoint rows on disk and return an empty
        dataframe instead of loading/returning the full QC inventory. This is
        intended for large Slurm jobs.

    Returns
    -------
    pandas.DataFrame
        Standard metric QC rows.
    """

    progress_start = time.monotonic()
    _progress(verbose, "Metric QC: loading event-station records")
    records = _read_table(event_station_records).drop_duplicates(["event_id", "station"])
    if require_source_overlap:
        before_count = len(records)
        records = filter_event_station_records_for_source_overlap(records, scope=source_overlap_scope)
        _progress(
            verbose,
            f"Metric QC: source-overlap filter kept {len(records)}/{before_count} "
            f"event-station {_plural(before_count, 'record')} (scope={source_overlap_scope})",
        )
    _progress(verbose, f"Metric QC: loaded {len(records)} event-station record(s)")
    trace_qc = _trace_qc_lookup(trace_qc_summary, verbose=verbose)
    source_defaults = {
        "observed": bool(observed_available),
        "synthetic": bool(synthetic_available),
    }
    checkpoint = pd.DataFrame()
    checkpoint_row_count = 0
    completed_records: set[tuple[str, str]] = set()
    if resume and checkpoint_path is not None and return_result:
        _progress(verbose, f"Metric QC: loading checkpoint {Path(checkpoint_path).expanduser()}")
        checkpoint = _load_qc_checkpoint(checkpoint_path)
        checkpoint_row_count = len(checkpoint)
        _progress(verbose, f"Metric QC: loaded {len(checkpoint)} checkpoint row(s)")
        completed_records = _metric_qc_completed_records(checkpoint)
    elif resume and checkpoint_path is not None:
        scan_start = time.monotonic()
        _progress(verbose, f"Metric QC: scanning checkpoint completion keys {Path(checkpoint_path).expanduser()}")
        completed_records, checkpoint_row_count = _metric_qc_completed_records_from_path(checkpoint_path)
        _progress(
            verbose,
            f"Metric QC: found {len(completed_records)} completed event-station "
            f"{_plural(len(completed_records), 'record')} from {checkpoint_row_count} checkpoint "
            f"{_plural(checkpoint_row_count, 'row')} in {_format_duration(time.monotonic() - scan_start)}",
        )
    if checkpoint_path is not None and not resume:
        _reset_qc_checkpoint(checkpoint_path)
        _progress(verbose, f"Metric QC: reset checkpoint {Path(checkpoint_path).expanduser()}")
    if not checkpoint.empty:
        _progress(verbose, "Metric QC: converting checkpoint rows for resume output")
    rows: list[dict[str, object]] = checkpoint.to_dict(orient="records") if return_result and not checkpoint.empty else []
    checkpoint_buffer: list[dict[str, object]] = []
    generated_row_count = 0
    total_records = len(records)
    interval = max(int(progress_interval), 1)
    checkpoint_every = max(int(checkpoint_interval), 1)
    _progress(
        verbose,
        "Metric QC: "
        f"{total_records} event-station record(s), {len(tuple(sources))} source(s), "
        f"{len(tuple(components))} component(s), {len(tuple(metrics))} metric(s)",
    )
    if checkpoint_path is None:
        _progress(verbose, "Metric QC: checkpointing disabled; starting from scratch")
    else:
        _progress(verbose, f"Metric QC: checkpoint path {Path(checkpoint_path).expanduser()}")
    if completed_records:
        target_keys = {
            (str(row["event_id"]).strip(), str(row["station"]).strip().upper())
            for _, row in records.loc[:, ["event_id", "station"]].iterrows()
        }
        extra_completed = completed_records - target_keys
        if require_source_overlap and extra_completed and checkpoint_path is not None:
            _progress(
                verbose,
                f"Metric QC: checkpoint contains {len(extra_completed)} non-overlap completed "
                f"{_plural(len(extra_completed), 'record')}; resetting {Path(checkpoint_path).expanduser()}",
            )
            _reset_qc_checkpoint(checkpoint_path)
            checkpoint = pd.DataFrame()
            rows = []
            completed_records = set()
            checkpoint_row_count = 0
        else:
            completed_count = min(len(completed_records), total_records)
            remaining_count = max(total_records - completed_count, 0)
            _progress(
                verbose,
                f"Metric QC: resuming with {completed_count} completed "
                f"{_plural(completed_count, 'event-station record')} "
                f"({completed_count}/{total_records} complete; {remaining_count} "
                f"new {_plural(remaining_count, 'record')} remaining)",
            )
            if remaining_count == 0:
                _progress(verbose, "Metric QC: checkpoint already complete; returning cached rows")
                return pd.DataFrame(rows)
    if not completed_records and checkpoint_path is not None:
        _progress(verbose, "Metric QC: no completed event-station records found; all work is new")
    for record_index, (_, record) in enumerate(records.iterrows(), start=1):
        if record_index == 1 or record_index % interval == 0 or record_index == total_records:
            _progress(verbose, _progress_status("Metric QC", record_index, total_records, progress_start))
        record_key = (str(record.get("event_id", "")).strip(), str(record.get("station", "")).strip().upper())
        if record_key in completed_records:
            continue
        for source in sources:
            source_key = str(source).strip().lower()
            is_available = _source_available(record, source_key, default=source_defaults.get(source_key, True))
            for component in components:
                for metric in metrics:
                    group = metric_group_for(metric) or ""
                    periods = tuple(float(period) for period in spectral_periods_s) if group == "spectral" else (np.nan,)
                    for passband in passbands:
                        band_label = _period_band_label(passband)
                        for period_s in periods:
                            status, reason = _qc_status(
                                source=source_key,
                                available=is_available,
                                metric_group=group,
                                period_s=period_s,
                                synthetic_max_frequency_hz=synthetic_max_frequency_hz,
                            )
                            trace_payload = _trace_qc_payload(
                                trace_qc,
                                source=source_key,
                                event_id=record.get("event_id", ""),
                                station=record.get("station", ""),
                                component=component,
                                passband=band_label,
                            )
                            if status == "pass":
                                status, reason = _apply_trace_qc(
                                    trace_payload,
                                    current_status=status,
                                    current_reason=reason,
                                )
                            row = {
                                "source": source_key,
                                "event_id": record.get("event_id", ""),
                                "station": str(record.get("station", "")).strip().upper(),
                                "event_title": record.get("event_title", ""),
                                "event_lat": _first_present(record, "event_lat", "source_lat"),
                                "event_lon": _first_present(record, "event_lon", "source_lon"),
                                "station_lat": _first_present(record, "station_lat", "lat", "sta_lat"),
                                "station_lon": _first_present(record, "station_lon", "lon", "sta_lon"),
                                "network": _first_present(record, "network", "network_x", "network_y"),
                                "magnitude": _first_present(record, "magnitude", "event_magnitude", "Mw"),
                                "distance_km": _first_present(record, "distance_km", "hypocentral_distance_km"),
                                "component": str(component).strip().upper(),
                                "passband": band_label,
                                "metric_group": group,
                                "metric": str(metric),
                                "period_s": period_s,
                                "qc_status": status,
                                "qc_reason": reason,
                                "trace_start_s": trace_payload.get("trace_start_s", np.nan),
                                "sample_interval_s": trace_payload.get("sample_interval_s", np.nan),
                                "valid_start_rel_s": trace_payload.get("valid_start_rel_s", np.nan),
                                "valid_end_rel_s": trace_payload.get("valid_end_rel_s", np.nan),
                                "valid_start_sample": trace_payload.get("valid_start_sample", np.nan),
                                "valid_end_sample": trace_payload.get("valid_end_sample", np.nan),
                            }
                            if return_result:
                                rows.append(row)
                            checkpoint_buffer.append(row)
                            generated_row_count += 1
        completed_records.add(record_key)
        if checkpoint_path is not None and (record_index % checkpoint_every == 0 or record_index == total_records):
            _append_qc_checkpoint_rows(checkpoint_buffer, checkpoint_path)
            checkpoint_buffer.clear()
    result_count = checkpoint_row_count + generated_row_count if not return_result else len(rows)
    _progress(verbose, f"Metric QC: built {result_count} row(s) in {_format_duration(time.monotonic() - progress_start)}")
    result = pd.DataFrame(rows) if return_result else pd.DataFrame()
    if checkpoint_buffer:
        _append_qc_checkpoint_rows(checkpoint_buffer, checkpoint_path)
    return result


def build_waveform_qc_summary(
    event_station_records: pd.DataFrame | str | Path,
    *,
    sources: Sequence[str] = ("observed", "synthetic"),
    waveform_path_columns: dict[str, str] | None = None,
    components: Sequence[str] | None = None,
    passbands: Sequence[str | Sequence[float]] | None = None,
    preprocessing: WaveformPreprocessing | None = None,
    apply_config_preprocessing_to_processed_files: bool = False,
    cfg: SpatialVTKConfig | None = None,
    min_record_length_s: float | None = None,
    min_end_after_origin_s: float | None = None,
    snr_threshold: float | None = None,
    arrival_pick_catalog: pd.DataFrame | str | Path | None = None,
    onset_phase: str = "P",
    min_onset_pick_probability: float = 0.0,
    verbose: bool = False,
    progress_interval: int = 25,
    checkpoint_path: str | Path | None = None,
    resume: bool = True,
    checkpoint_interval: int = 25,
    return_result: bool = True,
) -> pd.DataFrame:
    """Build observed/synthetic waveform QC rows from event-station records.

    Parameters
    ----------
    event_station_records
        Event-station table with waveform path columns.
    sources
        Source labels to inspect.
    waveform_path_columns
        Optional mapping from source label to waveform path column.
    components, passbands
        Optional component and period-band selections. When omitted, the active
        metric settings are used.
    preprocessing
        Optional preprocessing applied before QC. When omitted and a processed
        waveform column is used, no extra filtering is applied.
    apply_config_preprocessing_to_processed_files
        Whether processed waveform columns should still use config
        preprocessing during QC.
    cfg
        Optional config object. When omitted, the active config is used.
    min_record_length_s, min_end_after_origin_s, snr_threshold
        Optional QC threshold overrides. Missing values are read from
        ``qc.automatic`` in the config.
    arrival_pick_catalog
        Optional PhaseNet-style pick catalog used to anchor QC windows.
    onset_phase
        Pick phase used as the QC onset when available.
    min_onset_pick_probability
        Minimum picker probability accepted for the QC onset pick.
    verbose
        Print progress messages while loading waveforms and building QC rows.
    progress_interval
        Number of event-station records between progress messages.
    checkpoint_path
        Optional table path where the combined waveform QC summary is written.
        Per-source intermediate checkpoints are written next to this path.
    resume
        When true, existing per-source checkpoints are used to skip completed
        event/station/component groups.
    checkpoint_interval
        Number of event-station records between checkpoint writes.
    return_result
        When false, write per-source checkpoints and combine them on disk into
        ``checkpoint_path`` instead of keeping all source QC rows in memory.
        This is intended for Slurm workers on large inventories.

    Returns
    -------
    pandas.DataFrame
        Side-specific waveform QC rows that can be passed to
        ``build_metric_qc_summary(trace_qc_summary=...)``.
    """

    from spatial_vtk.qc.build.inventory import build_waveform_trace_qc_summary

    records = _read_table(event_station_records)
    try:
        config = cfg or _active_config()
    except Exception:
        config = None
    metric_settings = (
        _metrics_settings_from_config(config)
        if config is not None and (components is None or passbands is None)
        else None
    )
    if components is not None:
        resolved_components = tuple(components)
    elif metric_settings is not None:
        resolved_components = tuple(metric_settings.components)
    else:
        resolved_components = ("Z",)
    if passbands is not None:
        resolved_passbands = tuple(passbands)
    elif metric_settings is not None:
        resolved_passbands = tuple(metric_settings.passbands)
    else:
        resolved_passbands = ()
    qc_settings = dict(config.section("qc.automatic", {}) or {}) if config is not None else {}
    resolved_min_record_length_s = float(min_record_length_s if min_record_length_s is not None else qc_settings.get("min_record_length_s", 60.0))
    resolved_min_end_after_origin_s = float(
        min_end_after_origin_s if min_end_after_origin_s is not None else qc_settings.get("min_end_after_origin_s", 60.0)
    )
    resolved_snr_threshold = float(snr_threshold if snr_threshold is not None else qc_settings.get("snr_threshold", 3.0))

    rows: list[pd.DataFrame] = []
    source_checkpoint_paths: list[Path] = []
    source_columns = waveform_path_columns or {}
    _progress(
        verbose,
        "Waveform QC: "
        f"{len(records)} event-station row(s), {len(tuple(sources))} source(s), "
        f"{len(tuple(resolved_components))} component(s), {len(tuple(resolved_passbands))} passband(s)",
    )
    for source in sources:
        source_start = time.monotonic()
        source_key = str(source).strip().lower()
        explicit_column = source_columns.get(source_key)
        source_records, path_column = _waveform_path_records_and_column(
            records,
            source_key,
            explicit_column=explicit_column,
        )
        source_preprocessing = preprocessing
        if source_preprocessing is None and path_column.endswith("_processed_waveform") and not apply_config_preprocessing_to_processed_files:
            source_preprocessing = WaveformPreprocessing()
        _progress(verbose, f"Waveform QC: source {source_key!r} using column {path_column!r}")
        source_checkpoint = _source_checkpoint_path(checkpoint_path, source_key)
        if source_checkpoint is not None:
            source_checkpoint_paths.append(source_checkpoint)
            _progress(verbose, f"Waveform QC: source {source_key!r} checkpoint path {source_checkpoint}")
        else:
            _progress(verbose, f"Waveform QC: source {source_key!r} checkpointing disabled")
        source_result = build_waveform_trace_qc_summary(
            source_records,
            source=source_key,
            waveform_path_col=path_column,
            components=resolved_components,
            passbands=resolved_passbands,
            preprocessing=source_preprocessing,
            min_record_length_s=resolved_min_record_length_s,
            min_end_after_origin_s=resolved_min_end_after_origin_s,
            snr_threshold=resolved_snr_threshold,
            arrival_pick_catalog=arrival_pick_catalog,
            onset_phase=onset_phase,
            min_onset_pick_probability=min_onset_pick_probability,
            verbose=verbose,
            progress_interval=progress_interval,
            checkpoint_path=source_checkpoint,
            resume=resume,
            checkpoint_interval=checkpoint_interval,
        )
        _progress(
            verbose,
            f"Waveform QC: source {source_key!r} complete "
            f"({len(source_result)} row(s), elapsed {_format_duration(time.monotonic() - source_start)})",
        )
        if return_result:
            rows.append(source_result)
        del source_result
    if return_result:
        result = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()
        _write_qc_checkpoint(result, checkpoint_path)
        _progress(verbose, f"Waveform QC: built {len(result)} row(s)")
        return result
    if checkpoint_path is not None:
        _combine_csv_checkpoints(source_checkpoint_paths, checkpoint_path)
        _progress(verbose, f"Waveform QC: wrote combined checkpoint {checkpoint_path}")
    return pd.DataFrame()


def build_comparison_eligibility(qc_summary: pd.DataFrame | str | Path) -> pd.DataFrame:
    """Return rows where observed and synthetic QC both pass.

    Parameters
    ----------
    qc_summary
        Side-specific QC summary table.

    Returns
    -------
    pandas.DataFrame
        Comparison-eligible event/station/component/passband/metric rows.
    """

    qc = _read_table(qc_summary).copy()
    key_columns = ["event_id", "station", "component", "passband", "metric_group", "metric", "period_s"]
    for column in key_columns + ["source", "qc_status"]:
        if column not in qc.columns:
            raise KeyError(f"QC summary is missing required column: {column}")
    observed = qc.loc[qc["source"].astype(str).str.lower().eq("observed")].copy()
    synthetic = qc.loc[qc["source"].astype(str).str.lower().eq("synthetic")].copy()
    eligible = observed.merge(synthetic, on=key_columns, suffixes=("_observed", "_synthetic"))
    eligible = eligible.loc[
        eligible["qc_status_observed"].astype(str).str.lower().eq("pass")
        & eligible["qc_status_synthetic"].astype(str).str.lower().eq("pass")
    ].copy()
    eligible = _coalesce_common_columns(eligible, _COMPARISON_METADATA_COLUMNS)
    return eligible.reset_index(drop=True)


def write_comparison_eligibility_from_qc_inventory(
    qc_summary: pd.DataFrame | str | Path,
    output_path: str | Path,
    *,
    chunksize: int = 1_000_000,
    overwrite: bool = True,
    verbose: bool = False,
) -> Path:
    """Write comparison-eligible rows from a large side-specific QC inventory.

    The input is streamed by contiguous event/station groups, so this function
    avoids loading a full QC inventory into memory.
    """

    output = Path(output_path).expanduser()
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() and not overwrite:
        _progress(verbose, f"Comparison eligibility: reusing existing {output}")
        return output
    output.unlink(missing_ok=True)
    wrote_header = False
    usecols = sorted(
        {
            "source",
            "event_id",
            "station",
            "component",
            "passband",
            "metric_group",
            "metric",
            "period_s",
            "qc_status",
            *_COMPARISON_METADATA_COLUMNS,
        }
    )
    for index, chunk in enumerate(_iter_qc_complete_chunks(qc_summary, chunksize=chunksize, usecols=usecols), start=1):
        eligible = build_comparison_eligibility(chunk)
        if eligible.empty:
            _progress(verbose, f"Comparison eligibility: chunk {index} had no retained rows")
            continue
        eligible.to_csv(output, mode="a", header=not wrote_header, index=False)
        wrote_header = True
        _progress(verbose, f"Comparison eligibility: chunk {index} wrote {len(eligible)} row(s)")
    if not wrote_header:
        columns = ["event_id", "station", "component", "passband", "metric_group", "metric", "period_s"]
        pd.DataFrame(columns=columns).to_csv(output, index=False)
    return output


def load_comparison_eligible_records(
    comparison_eligible: pd.DataFrame | str | Path,
    *,
    component: str | None = None,
    passband: str | None = None,
    event_id: str | Sequence[str] | None = None,
    station: str | Sequence[str] | None = None,
    max_records: int | None = None,
    chunksize: int = 1_000_000,
) -> pd.DataFrame:
    """Load a bounded, filtered subset of comparison-eligible rows.

    This is intended for notebook previews and waveform-inspection figures
    where the full comparison-eligible table can be too large to load.
    """

    frames: list[pd.DataFrame] = []
    remaining = None if max_records is None else max(int(max_records), 0)
    for chunk in _iter_qc_chunks(comparison_eligible, chunksize=chunksize):
        filtered = _filter_comparison_eligible_chunk(
            chunk,
            component=component,
            passband=passband,
            event_id=event_id,
            station=station,
        )
        if filtered.empty:
            continue
        if remaining is not None:
            if remaining <= 0:
                break
            filtered = filtered.head(remaining)
            remaining -= len(filtered)
        frames.append(filtered)
        if remaining is not None and remaining <= 0:
            break
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def run_qc_summary_workflow(
    *,
    cfg: SpatialVTKConfig | None = None,
    chunksize: int = 1_000_000,
    overwrite: bool = True,
    verbose: bool = False,
) -> QCSummaryWorkflowResult:
    """Build and write compact QC summary tables from configured QC outputs.

    The workflow reads ``qc_inventory_overlap`` for comparison-only summaries
    and reads the full ``qc_inventory`` only for full drop-cause and manual
    review outputs. All paths are resolved from the active Spatial-VTK output
    registry, so notebooks and Slurm scripts do not need to duplicate path
    plumbing.

    Parameters
    ----------
    cfg
        Optional config. When provided, it is activated for the workflow.
    chunksize
        Row chunks used when streaming large QC inventories.
    overwrite
        Whether to overwrite disk-backed outputs that already exist.
    verbose
        Print chunked progress messages.

    Returns
    -------
    QCSummaryWorkflowResult
        Standard output paths, row counts, and elapsed time.
    """

    start = time.monotonic()
    config = cfg or _active_config()
    config.activate()

    qc_inventory = _resolve_output_path("qc_inventory", kind="table", cfg=config, create_parent=True)
    qc_overlap = _resolve_output_path("qc_inventory_overlap", kind="table", cfg=config, create_parent=True)
    event_station_path = _resolve_output_path("event_station_records", kind="table", cfg=config, create_parent=True)
    comparison_path = _resolve_output_path("comparison_eligible_records", kind="table", cfg=config, create_parent=True)
    if not Path(qc_overlap).exists():
        raise FileNotFoundError(f"Overlap QC inventory is not ready: {qc_overlap}")
    if not Path(event_station_path).exists():
        raise FileNotFoundError(f"Event-station table is not ready: {event_station_path}")

    _progress(verbose, f"QC summaries: using overlap inventory {qc_overlap}")
    paths: dict[str, Path] = {}
    rows: dict[str, int] = {}

    paths["comparison_eligible_records"] = write_comparison_eligibility_from_qc_inventory(
        qc_overlap,
        comparison_path,
        chunksize=chunksize,
        overwrite=overwrite,
        verbose=verbose,
    )

    retention = build_metric_pair_retention_table_from_qc_inventory(qc_overlap, chunksize=chunksize, verbose=verbose)
    paths["qc_metric_pair_retention"] = _write_output_table("qc_metric_pair_retention", retention, cfg=config)
    rows["qc_metric_pair_retention"] = len(retention)

    event_station_retention = build_event_station_pair_retention_table_from_qc_inventory(
        qc_overlap,
        chunksize=chunksize,
        verbose=verbose,
    )
    paths["qc_event_station_pair_retention"] = _write_output_table(
        "qc_event_station_pair_retention",
        event_station_retention,
        cfg=config,
    )
    rows["qc_event_station_pair_retention"] = len(event_station_retention)

    event_stations = _load_output_table("event_station_records", cfg=config)
    overlap_records = filter_event_station_records_for_source_overlap(event_stations, scope="event_station")
    availability = build_qc_availability_table(overlap_records, qc_summary=qc_overlap, qc_aggregate="any_pass")
    paths["qc_availability"] = _write_output_table("qc_availability", availability, cfg=config)
    rows["qc_availability"] = len(availability)
    try:
        events = _load_output_table("prepared_events", cfg=config)
    except Exception:
        events = None
    post_qc = build_post_qc_record_table_from_qc_inventory(
        overlap_records,
        events=events,
        qc_summary=qc_overlap,
        chunksize=chunksize,
        pair_retention=event_station_retention,
        verbose=verbose,
    )
    paths["post_qc_records"] = _write_output_table("post_qc_records", post_qc, cfg=config)
    rows["post_qc_records"] = len(post_qc)

    if Path(qc_inventory).exists():
        drop_causes = build_qc_drop_cause_table_from_qc_inventory(qc_inventory, chunksize=chunksize, verbose=verbose)
        paths["qc_drop_causes"] = _write_output_table("qc_drop_causes", drop_causes, cfg=config)
        rows["qc_drop_causes"] = len(drop_causes)
        paths["manual_review_queue"] = export_manual_review_queue_from_qc_inventory(
            qc_inventory,
            chunksize=chunksize,
            overwrite=overwrite,
            verbose=verbose,
            cfg=config,
        )
    else:
        _progress(verbose, f"QC summaries: full QC inventory is not ready, skipping full drop causes and manual queue: {qc_inventory}")

    drop_causes_overlap = build_qc_drop_cause_table_from_qc_inventory(qc_overlap, chunksize=chunksize, verbose=verbose)
    paths["qc_drop_causes_overlap"] = _write_output_table("qc_drop_causes_overlap", drop_causes_overlap, cfg=config)
    rows["qc_drop_causes_overlap"] = len(drop_causes_overlap)

    elapsed = time.monotonic() - start
    _progress(verbose, f"QC summaries: complete in {_format_duration(elapsed)}")
    return QCSummaryWorkflowResult(paths=paths, rows=rows, elapsed_s=float(elapsed))


def write_qc_inventory_overlap_from_config(
    *,
    config_path: str | Path | None = None,
    run_scenario: str | None = None,
    chunksize: int = 1_000_000,
    overwrite: bool = True,
    verbose: bool = True,
    scope: str | None = None,
    require_trace_overlap: bool = True,
) -> dict[str, object]:
    """Write the configured observed/synthetic-overlap QC inventory sidecar.

    This helper is intended for notebooks and batch scripts. It resolves the
    full QC inventory, event-station records, and overlap sidecar from the
    active config/output registry, then delegates the chunked filtering to
    :func:`write_qc_inventory_overlap_from_full`.
    """

    config = _workflow_config(config_path=config_path, run_scenario=run_scenario)
    metric_settings = _metrics_settings_from_config(config)
    qc_inventory = _resolve_output_path("qc_inventory", kind="table", cfg=config, create_parent=True)
    event_stations = _resolve_output_path("event_station_records", kind="table", cfg=config, create_parent=True)
    output = _resolve_output_path("qc_inventory_overlap", kind="table", cfg=config, create_parent=True)
    selected_scope = scope or metric_settings.source_overlap_scope
    path = write_qc_inventory_overlap_from_full(
        qc_inventory,
        event_stations,
        output,
        scope=selected_scope,
        chunksize=chunksize,
        overwrite=overwrite,
        verbose=verbose,
        require_trace_overlap=require_trace_overlap,
    )
    return {
        "qc_inventory_overlap": str(path),
        "qc_inventory": str(qc_inventory),
        "event_station_records": str(event_stations),
        "scope": selected_scope,
    }


def run_qc_summary_workflow_from_config(
    *,
    config_path: str | Path | None = None,
    run_scenario: str | None = None,
    chunksize: int = 1_000_000,
    overwrite: bool = True,
    verbose: bool = False,
) -> dict[str, object]:
    """Build compact QC summary tables from config-resolved inventories."""

    config = _workflow_config(config_path=config_path, run_scenario=run_scenario)
    result = run_qc_summary_workflow(cfg=config, chunksize=chunksize, overwrite=overwrite, verbose=verbose)
    return {
        "output_paths": {key: str(path) for key, path in result.paths.items()},
        "paths": {key: str(path) for key, path in result.paths.items()},
        "rows": {key: int(value) for key, value in result.rows.items()},
        "elapsed_s": float(result.elapsed_s),
    }


def build_qc_availability_table(
    event_station_records: pd.DataFrame | str | Path,
    *,
    qc_summary: pd.DataFrame | str | Path | None = None,
    qc_aggregate: str = "all_pass",
    observed_root: str | Path | None = None,
    synthetic_root: str | Path | None = None,
    observed_inventory: pd.DataFrame | str | Path | None = None,
    synthetic_inventory: pd.DataFrame | str | Path | None = None,
    cfg: SpatialVTKConfig | None = None,
) -> pd.DataFrame:
    """Build observed/synthetic availability rows for QC figures.

    Parameters
    ----------
    event_station_records
        Event-station table.
    qc_summary
        Optional side-specific QC summary. When provided, availability is based
        on post-QC retained rows instead of file presence.
    qc_aggregate
        ``"all_pass"`` marks a side available only if all matching QC rows pass.
        ``"any_pass"`` marks a side available when at least one matching row
        passes.
    observed_root, synthetic_root
        Optional roots used to inventory files when inventory tables are not
        already available. When omitted, the active config's
        ``paths.observed_root`` and ``paths.synthetic_root`` are used when
        present.
    observed_inventory, synthetic_inventory
        Optional file inventory tables.
    cfg
        Optional config object used to resolve default roots.

    Returns
    -------
    pandas.DataFrame
        Availability table with one row per event/station.
    """

    records = _read_table(event_station_records).drop_duplicates(["event_id", "station"]).copy()
    out = records[["event_id", "station"]].copy()
    if qc_summary is not None:
        return _qc_availability_from_summary(out, qc_summary, aggregate=qc_aggregate)

    config = cfg or _active_config()
    resolved_observed_root = observed_root or config.path("paths.observed_root")
    resolved_synthetic_root = synthetic_root or config.path("paths.synthetic_root")
    observed_events = _event_ids_from_inventory(observed_inventory, resolved_observed_root, dataset="observed")
    synthetic_events = _event_ids_from_inventory(synthetic_inventory, resolved_synthetic_root, dataset="synthetic")
    out["observed_available"] = out["event_id"].astype(str).isin(observed_events) if observed_events else True
    out["synthetic_available"] = out["event_id"].astype(str).isin(synthetic_events) if synthetic_events else True
    return out


def build_post_qc_record_table(
    event_station_records: pd.DataFrame | str | Path,
    *,
    events: pd.DataFrame | str | Path | None = None,
    qc_summary: pd.DataFrame | str | Path | None = None,
) -> pd.DataFrame:
    """Build station-event records for post-QC map figures.

    Parameters
    ----------
    event_station_records
        Event-station table with station coordinates.
    events
        Optional event metadata with event coordinates.
    qc_summary
        Optional QC summary used to assign pass/fail status per event/station.

    Returns
    -------
    pandas.DataFrame
        Records with ``sta_lat``, ``sta_lon``, event coordinates, and
        ``qc_status``.
    """

    records = _read_table(event_station_records).copy()
    out = records.rename(columns={"station_lat": "sta_lat", "station_lon": "sta_lon"})
    if "sta_lat" not in out.columns and "lat" in out.columns:
        out["sta_lat"] = out["lat"]
    if "sta_lon" not in out.columns and "lon" in out.columns:
        out["sta_lon"] = out["lon"]
    if events is not None:
        event_df = _read_table(events)
        keep = [column for column in ("event_id", "event_lat", "event_lon", "magnitude") if column in event_df.columns]
        out = out.merge(event_df[keep].drop_duplicates("event_id"), on="event_id", how="left")
    out = _coalesce_common_columns(out, ["event_lat", "event_lon", "magnitude"])
    out["qc_status"] = "pass"
    if qc_summary is not None:
        qc = _read_table(qc_summary).copy()
        status = (
            qc.assign(is_pass=qc["qc_status"].astype(str).str.lower().eq("pass"))
            .groupby(["event_id", "station"], as_index=False)["is_pass"]
            .any()
        )
        status["qc_status"] = np.where(status["is_pass"], "pass", "fail")
        out = out.merge(status[["event_id", "station", "qc_status"]], on=["event_id", "station"], how="left", suffixes=("", "_from_qc"))
        out["qc_status"] = out["qc_status_from_qc"].fillna(out["qc_status"])
        out.drop(columns=["qc_status_from_qc"], inplace=True)
    return out


def _coalesce_common_columns(df: pd.DataFrame, base_columns: Sequence[str]) -> pd.DataFrame:
    """Coalesce merge-suffixed columns back to public column names."""

    out = df.copy()
    for base in base_columns:
        candidates = [base, f"{base}_observed", f"{base}_synthetic", f"{base}_x", f"{base}_y", f"{base}_event"]
        existing = [column for column in candidates if column in out.columns]
        if not existing:
            continue
        values = out[existing[0]].replace("", pd.NA)
        for column in existing[1:]:
            values = values.combine_first(out[column].replace("", pd.NA))
        out[base] = values
        drop_cols = [column for column in existing if column != base]
        if drop_cols:
            out = out.drop(columns=drop_cols)
    return out


def build_retention_figure_table(qc_summary: pd.DataFrame | str | Path) -> pd.DataFrame:
    """Prepare QC rows for retention summary figures.

    Parameters
    ----------
    qc_summary
        Metric QC summary table.

    Returns
    -------
    pandas.DataFrame
        Copy with ``stage`` set to passband labels.
    """

    qc = _read_table(qc_summary).copy()
    qc["stage"] = qc["passband"] if "passband" in qc.columns else "qc"
    return qc


def build_metric_pair_retention_table(
    qc_summary: pd.DataFrame | str | Path,
    *,
    group_cols: Sequence[str] = ("metric", "passband"),
) -> pd.DataFrame:
    """Summarize post-QC observed/synthetic pair retention.

    Parameters
    ----------
    qc_summary
        Side-specific metric QC table with observed and synthetic rows.
    group_cols
        Columns used to group retention percentages, usually metric and
        passband.

    Returns
    -------
    pandas.DataFrame
        Pair-retention rows with total pairs before QC, retained pairs after
        QC, and retained percentage.
    """

    pairs = _comparison_pair_table(qc_summary)
    if pairs.empty:
        return pd.DataFrame(columns=[*group_cols, "total_pairs", "retained_pairs", "retention_percent"])
    groups = [column for column in group_cols if column in pairs.columns]
    if not groups:
        groups = ["metric"]
    out = (
        pairs.groupby(groups, dropna=False)
        .agg(total_pairs=("is_retained_pair", "size"), retained_pairs=("is_retained_pair", "sum"))
        .reset_index()
    )
    out["retention_percent"] = np.where(out["total_pairs"] > 0, 100.0 * out["retained_pairs"] / out["total_pairs"], np.nan)
    return out.sort_values(groups, kind="stable").reset_index(drop=True)


def build_metric_pair_retention_table_from_qc_inventory(
    qc_summary: pd.DataFrame | str | Path,
    *,
    group_cols: Sequence[str] = ("metric", "passband"),
    chunksize: int = 1_000_000,
    verbose: bool = False,
) -> pd.DataFrame:
    """Summarize pair retention from a large QC inventory in event/station chunks."""

    required_columns = ["source", "event_id", "station", "component", "passband", "metric_group", "metric", "period_s", "qc_status"]
    requested_columns = sorted(set(required_columns).union(group_cols))
    totals: dict[tuple[object, ...], list[int]] = {}
    output_groups: list[str] = [column for column in group_cols if column in requested_columns] or ["metric"]
    for index, chunk in enumerate(_iter_qc_complete_chunks(qc_summary, chunksize=chunksize, usecols=requested_columns), start=1):
        pairs = _comparison_pair_table(chunk)
        if pairs.empty:
            _progress(verbose, f"Metric pair retention: chunk {index} had no comparison pairs")
            continue
        groups = [column for column in group_cols if column in pairs.columns] or ["metric"]
        output_groups = groups
        summary = (
            pairs.groupby(groups, dropna=False)
            .agg(total_pairs=("is_retained_pair", "size"), retained_pairs=("is_retained_pair", "sum"))
            .reset_index()
        )
        for row in summary.to_dict(orient="records"):
            key = tuple(row[column] for column in groups)
            current = totals.setdefault(key, [0, 0])
            current[0] += int(row["total_pairs"])
            current[1] += int(row["retained_pairs"])
        _progress(verbose, f"Metric pair retention: chunk {index} processed {len(pairs)} pair(s)")
    if not totals:
        return pd.DataFrame(columns=[*output_groups, "total_pairs", "retained_pairs", "retention_percent"])
    rows = []
    for key, (total, retained) in totals.items():
        row = {column: value for column, value in zip(output_groups, key)}
        row["total_pairs"] = total
        row["retained_pairs"] = retained
        row["retention_percent"] = 100.0 * retained / total if total else np.nan
        rows.append(row)
    return pd.DataFrame(rows).sort_values(output_groups, kind="stable").reset_index(drop=True)


def build_event_station_pair_retention_table(qc_summary: pd.DataFrame | str | Path) -> pd.DataFrame:
    """Summarize comparison-pair retention for each event-station pair.

    Parameters
    ----------
    qc_summary
        Side-specific metric QC table with observed and synthetic rows.

    Returns
    -------
    pandas.DataFrame
        One row per event/station with total comparison pairs, retained pairs,
        and retained percentage across all components, passbands, and metrics.
    """

    pairs = _comparison_pair_table(qc_summary)
    columns = ["event_id", "station", "total_pairs", "retained_pairs", "retention_percent"]
    if pairs.empty:
        return pd.DataFrame(columns=columns)
    out = (
        pairs.groupby(["event_id", "station"], dropna=False)
        .agg(total_pairs=("is_retained_pair", "size"), retained_pairs=("is_retained_pair", "sum"))
        .reset_index()
    )
    out["retention_percent"] = np.where(out["total_pairs"] > 0, 100.0 * out["retained_pairs"] / out["total_pairs"], np.nan)
    return out.sort_values(["event_id", "station"], kind="stable").reset_index(drop=True)


def build_event_station_pair_retention_table_from_qc_inventory(
    qc_summary: pd.DataFrame | str | Path,
    *,
    chunksize: int = 1_000_000,
    verbose: bool = False,
) -> pd.DataFrame:
    """Summarize event/station pair retention from a large QC inventory."""

    required_columns = ["source", "event_id", "station", "component", "passband", "metric_group", "metric", "period_s", "qc_status"]
    totals: dict[tuple[str, str], list[int]] = {}
    for index, chunk in enumerate(_iter_qc_complete_chunks(qc_summary, chunksize=chunksize, usecols=required_columns), start=1):
        pairs = _comparison_pair_table(chunk)
        if pairs.empty:
            _progress(verbose, f"Event-station pair retention: chunk {index} had no comparison pairs")
            continue
        summary = (
            pairs.assign(station=pairs["station"].astype(str).str.strip().str.upper())
            .groupby(["event_id", "station"], dropna=False)
            .agg(total_pairs=("is_retained_pair", "size"), retained_pairs=("is_retained_pair", "sum"))
            .reset_index()
        )
        for row in summary.to_dict(orient="records"):
            key = (str(row["event_id"]), str(row["station"]).strip().upper())
            current = totals.setdefault(key, [0, 0])
            current[0] += int(row["total_pairs"])
            current[1] += int(row["retained_pairs"])
        _progress(verbose, f"Event-station pair retention: chunk {index} processed {len(pairs)} pair(s)")
    rows: list[dict[str, object]] = []
    for (event_id, station), (total, retained) in totals.items():
        rows.append(
            {
                "event_id": event_id,
                "station": station,
                "total_pairs": total,
                "retained_pairs": retained,
                "retention_percent": 100.0 * retained / total if total else np.nan,
            }
        )
    columns = ["event_id", "station", "total_pairs", "retained_pairs", "retention_percent"]
    return pd.DataFrame(rows, columns=columns).sort_values(["event_id", "station"], kind="stable").reset_index(drop=True)


def build_post_qc_record_table_from_qc_inventory(
    event_station_records: pd.DataFrame | str | Path,
    *,
    events: pd.DataFrame | str | Path | None = None,
    qc_summary: pd.DataFrame | str | Path,
    chunksize: int = 1_000_000,
    pair_retention: pd.DataFrame | str | Path | None = None,
    verbose: bool = False,
) -> pd.DataFrame:
    """Build post-QC record rows without loading a large QC inventory."""

    retention = (
        _read_table(pair_retention)
        if pair_retention is not None
        else build_event_station_pair_retention_table_from_qc_inventory(
            qc_summary,
            chunksize=chunksize,
            verbose=verbose,
        )
    )
    records = build_post_qc_record_table(event_station_records, events=events)
    if retention.empty:
        records["qc_status"] = "fail"
        return records
    status = retention[["event_id", "station", "retained_pairs"]].copy()
    status["qc_status_from_qc"] = np.where(status["retained_pairs"].astype(int) > 0, "pass", "fail")
    out = records.merge(status[["event_id", "station", "qc_status_from_qc"]], on=["event_id", "station"], how="left")
    out["qc_status"] = out["qc_status_from_qc"].fillna("fail")
    return out.drop(columns=["qc_status_from_qc"])


def build_qc_drop_cause_table_from_qc_inventory(
    qc_summary: pd.DataFrame | str | Path,
    *,
    reason_col: str = "qc_reason",
    status_col: str = "qc_status",
    fail_values: Sequence[str] = ("fail", "failed", "reject", "rejected"),
    group_col: str | None = None,
    event_ids: Sequence[str] | pd.Series | None = None,
    max_reasons: int = 12,
    chunksize: int = 1_000_000,
    verbose: bool = False,
) -> pd.DataFrame:
    """Summarize QC rejection reasons from a large inventory in chunks."""

    usecols = [reason_col, status_col]
    if event_ids is None:
        event_filter = None
    else:
        raw_event_ids = [event_ids] if isinstance(event_ids, str) else list(event_ids)
        event_filter = {str(value).strip() for value in raw_event_ids if str(value).strip()}
    if event_filter is not None:
        usecols.append("event_id")
    if group_col:
        usecols.append(group_col)
    fail_set = {str(value).strip().lower() for value in fail_values}
    counts: dict[tuple[object, ...], int] = {}
    for index, chunk in enumerate(_iter_qc_chunks(qc_summary, chunksize=chunksize, usecols=usecols), start=1):
        missing = [column for column in (reason_col, status_col) if column not in chunk.columns]
        if missing:
            raise KeyError(f"QC summary is missing required columns: {missing}")
        if event_filter is not None:
            if "event_id" not in chunk.columns:
                raise KeyError("QC summary is missing required column: 'event_id'")
            chunk = chunk.loc[chunk["event_id"].astype(str).isin(event_filter)]
            if chunk.empty:
                _progress(verbose, f"QC drop causes: chunk {index} had no overlapping-event rows")
                continue
        work = chunk.loc[chunk[status_col].fillna("").astype(str).str.strip().str.lower().isin(fail_set)].copy()
        if work.empty:
            _progress(verbose, f"QC drop causes: chunk {index} had no failed rows")
            continue
        if group_col and group_col not in work.columns:
            work[group_col] = ""
        work["_reason"] = work[reason_col].fillna("").astype(str).str.split(";")
        work = work.explode("_reason")
        work["_reason"] = work["_reason"].fillna("").astype(str).str.strip().replace("", "unspecified").map(_readable_qc_reason_label)
        group_columns = ["_reason", *([group_col] if group_col else [])]
        summary = work.groupby(group_columns, dropna=False).size().reset_index(name="count")
        for row in summary.to_dict(orient="records"):
            key = (row["_reason"], row.get(group_col, None)) if group_col else (row["_reason"],)
            counts[key] = counts.get(key, 0) + int(row["count"])
        _progress(verbose, f"QC drop causes: chunk {index} counted {len(work)} reason row(s)")
    columns = ["_reason", *([group_col] if group_col else []), "count"]
    if not counts:
        return pd.DataFrame(columns=columns)
    rows = []
    for key, count in counts.items():
        row = {"_reason": key[0], "count": count}
        if group_col:
            row[group_col] = key[1]
        rows.append(row)
    out = pd.DataFrame(rows)
    reason_totals = out.groupby("_reason", dropna=False)["count"].sum().sort_values(ascending=False)
    top = set(reason_totals.head(int(max_reasons)).index)
    out["_reason"] = out["_reason"].where(out["_reason"].isin(top), "Other")
    group_columns = ["_reason", *([group_col] if group_col else [])]
    out = out.groupby(group_columns, dropna=False, as_index=False)["count"].sum()
    return out.sort_values("count", ascending=False, kind="stable").reset_index(drop=True)


def _comparison_pair_table(qc_summary: pd.DataFrame | str | Path) -> pd.DataFrame:
    """Return observed/synthetic QC rows merged at comparison-pair grain."""

    qc = _read_table(qc_summary).copy()
    key_columns = ["event_id", "station", "component", "passband", "metric_group", "metric", "period_s"]
    for column in key_columns + ["source", "qc_status"]:
        if column not in qc.columns:
            raise KeyError(f"QC summary is missing required column: {column}")
    observed = qc.loc[qc["source"].astype(str).str.lower().eq("observed"), key_columns + ["qc_status"]].copy()
    synthetic = qc.loc[qc["source"].astype(str).str.lower().eq("synthetic"), key_columns + ["qc_status"]].copy()
    pairs = observed.merge(synthetic, on=key_columns, how="inner", suffixes=("_observed", "_synthetic"))
    pairs["is_retained_pair"] = (
        pairs["qc_status_observed"].astype(str).str.lower().eq("pass")
        & pairs["qc_status_synthetic"].astype(str).str.lower().eq("pass")
    )
    return pairs


def _filter_qc_trace_overlap_chunk(chunk: pd.DataFrame) -> pd.DataFrame:
    """Keep rows whose event/station/component/passband has both real sources."""

    if chunk.empty:
        return chunk.copy()
    required = ["source", "event_id", "station", "component", "passband", "qc_reason"]
    missing = [column for column in required if column not in chunk.columns]
    if missing:
        raise KeyError(f"QC inventory is missing required columns for trace-overlap filtering: {missing}")
    work = chunk.copy()
    work["__source"] = work["source"].astype(str).str.strip().str.lower()
    work["__event_id"] = work["event_id"].astype(str).str.strip()
    work["__station"] = work["station"].astype(str).str.strip().str.upper()
    work["__component"] = work["component"].astype(str).str.strip().str.upper()
    work["__passband"] = work["passband"].astype(str).str.strip()
    work["__structural_missing"] = work["qc_reason"].map(_has_structural_missing_reason)
    work["__trace_present"] = _trace_evidence_mask(work)
    key_columns = ["__event_id", "__station", "__component", "__passband"]
    present = work.loc[
        work["__source"].isin(["observed", "synthetic"]) & ~work["__structural_missing"] & work["__trace_present"],
        [*key_columns, "__source"],
    ].drop_duplicates()
    if present.empty:
        return chunk.iloc[0:0].copy()
    source_counts = present.groupby(key_columns, dropna=False)["__source"].nunique()
    keep_keys = {key if isinstance(key, tuple) else (key,) for key, count in source_counts.items() if int(count) >= 2}
    if not keep_keys:
        return chunk.iloc[0:0].copy()
    row_keys = list(zip(work["__event_id"], work["__station"], work["__component"], work["__passband"]))
    keep_mask = pd.Series([key in keep_keys for key in row_keys], index=work.index)
    keep_mask &= ~work["__structural_missing"]
    keep_mask &= work["__trace_present"]
    return chunk.loc[keep_mask].copy()


def _has_structural_missing_reason(reason: object) -> bool:
    """Return whether a QC reason means the waveform trace is absent."""

    if reason is None:
        return False
    try:
        if pd.isna(reason):
            return False
    except Exception:
        pass
    parts = [part.strip().lower() for part in str(reason).split(";") if part.strip()]
    return any(part in _STRUCTURAL_MISSING_QC_REASONS for part in parts)


def _trace_evidence_mask(df: pd.DataFrame) -> pd.Series:
    """Return rows with evidence that waveform trace QC found a trace."""

    evidence_columns = [
        column
        for column in ("trace_start_s", "sample_interval_s", "valid_start_sample", "valid_end_sample")
        if column in df.columns
    ]
    if not evidence_columns:
        return pd.Series(True, index=df.index)
    mask = pd.Series(False, index=df.index)
    for column in evidence_columns:
        values = df[column]
        nonempty = values.notna() & ~values.astype(str).str.strip().str.lower().isin({"", "nan", "none", "null"})
        mask |= nonempty
    return mask


def _iter_qc_event_station_groups(
    qc_summary: pd.DataFrame | str | Path,
    *,
    chunksize: int = 1_000_000,
    usecols: Sequence[str] | None = None,
):
    """Yield contiguous event/station QC groups from a dataframe or table path."""

    for chunk in _iter_qc_complete_chunks(qc_summary, chunksize=chunksize, usecols=usecols):
        for _, group in chunk.groupby(["event_id", "station"], sort=False, dropna=False):
            yield group.reset_index(drop=True)


def _iter_qc_complete_chunks(
    qc_summary: pd.DataFrame | str | Path,
    *,
    chunksize: int = 1_000_000,
    usecols: Sequence[str] | None = None,
    csv_dtype: object | None = None,
):
    """Yield chunks without splitting the final event/station group."""

    required = ["event_id", "station"]
    pending = pd.DataFrame()
    requested = sorted(set(usecols or []).union(required)) if usecols is not None else None
    for chunk in _iter_qc_chunks(qc_summary, chunksize=chunksize, usecols=requested, csv_dtype=csv_dtype):
        if chunk.empty:
            continue
        missing = [column for column in required if column not in chunk.columns]
        if missing:
            raise KeyError(f"QC summary is missing required columns: {missing}")
        frame = pd.concat([pending, chunk], ignore_index=True) if not pending.empty else chunk
        event_values = frame["event_id"].astype(str)
        station_values = frame["station"].astype(str).str.strip().str.upper()
        tail_key = (event_values.iloc[-1], station_values.iloc[-1])
        tail_mask = event_values.eq(tail_key[0]) & station_values.eq(tail_key[1])
        body = frame.loc[~tail_mask]
        pending = frame.loc[tail_mask].copy()
        if body.empty:
            continue
        yield body.reset_index(drop=True)
    if not pending.empty:
        yield pending.reset_index(drop=True)


def _iter_qc_chunks(
    qc_summary: pd.DataFrame | str | Path,
    *,
    chunksize: int = 1_000_000,
    usecols: Sequence[str] | None = None,
    csv_dtype: object | None = None,
):
    """Yield QC table chunks."""

    if isinstance(qc_summary, pd.DataFrame):
        if usecols is None:
            yield qc_summary.copy()
        else:
            columns = [column for column in usecols if column in qc_summary.columns]
            yield qc_summary.loc[:, columns].copy()
        return
    path = Path(qc_summary).expanduser()
    if path.suffix.lower() in {"", ".csv"}:
        reader_kwargs: dict[str, object] = {"chunksize": max(int(chunksize), 1), "low_memory": False}
        if csv_dtype is not None:
            reader_kwargs["dtype"] = csv_dtype
        if usecols is not None:
            wanted = set(usecols)
            reader_kwargs["usecols"] = lambda column: column in wanted
        yield from pd.read_csv(path, **reader_kwargs)
        return
    if path.suffix.lower() in {".parquet", ".pq"}:
        import pyarrow.parquet as pq

        parquet = pq.ParquetFile(path)
        columns = None
        if usecols is not None:
            wanted = set(usecols)
            columns = [column for column in parquet.schema.names if column in wanted]
        for batch in parquet.iter_batches(batch_size=max(int(chunksize), 1), columns=columns):
            yield batch.to_pandas()
        return
    frame = _read_table(path)
    if usecols is not None:
        columns = [column for column in usecols if column in frame.columns]
        frame = frame.loc[:, columns]
    yield frame


def _filter_comparison_eligible_chunk(
    chunk: pd.DataFrame,
    *,
    component: str | None,
    passband: str | None,
    event_id: str | Sequence[str] | None,
    station: str | Sequence[str] | None,
) -> pd.DataFrame:
    """Filter one comparison-eligible chunk using notebook preview selectors."""

    out = chunk.copy()
    if component is not None and "component" in out.columns:
        out = out.loc[out["component"].astype(str).str.upper().eq(str(component).strip().upper())]
    if passband is not None and "passband" in out.columns:
        out = out.loc[out["passband"].astype(str).eq(str(passband))]
    event_ids = _text_filter_values(event_id)
    if event_ids is not None and "event_id" in out.columns:
        out = out.loc[out["event_id"].astype(str).isin(event_ids)]
    stations = _text_filter_values(station, uppercase=True)
    if stations is not None and "station" in out.columns:
        out = out.loc[out["station"].astype(str).str.strip().str.upper().isin(stations)]
    return out.reset_index(drop=True)


def _text_filter_values(values: str | Sequence[str] | None, *, uppercase: bool = False) -> set[str] | None:
    """Normalize scalar-or-sequence text filters."""

    if values is None:
        return None
    raw_values = [values] if isinstance(values, str) else list(values)
    normalized = {str(value).strip() for value in raw_values if str(value).strip()}
    if uppercase:
        normalized = {value.upper() for value in normalized}
    return normalized


def _readable_qc_reason_label(reason: object) -> str:
    """Return a compact human-readable QC reason label."""

    labels = {
        "flat_trace": "Flat trace",
        "high_origin_energy": "High origin-window energy",
        "high_preorigin_energy": "High pre-origin energy",
        "insufficient_noise_window": "Insufficient noise window",
        "insufficient_preorigin_window": "Insufficient pre-origin window",
        "insufficient_signal_window": "Insufficient signal window",
        "invalid_samples": "Invalid samples",
        "low_snr": "Low SNR",
        "missing_trace": "Missing trace",
        "missing_waveform_path": "Missing waveform path",
        "missing_waveform_file": "Missing waveform file",
        "record_too_short": "Record too short",
        "end_before_origin_plus_60s": "Record ends before origin + 60 s",
        "unspecified": "Unspecified",
    }
    text = str(reason or "").strip()
    return labels.get(text, text.replace("_", " ").capitalize() if text else "Unspecified")


def build_qc_waveform_comparison_records(
    event_station_records: pd.DataFrame | str | Path,
    qc_summary: pd.DataFrame | str | Path | None = None,
    *,
    comparison_eligible: pd.DataFrame | str | Path | None = None,
    component: str = "Z",
    passband: str | None = None,
    event_id: str | list[str] | tuple[str, ...] | None = None,
    max_distance_km: float | None = 50.0,
    max_records: int | None = 12,
    observed_waveform_col: str = "observed_processed_waveform",
    synthetic_waveform_col: str = "synthetic_processed_waveform",
) -> pd.DataFrame:
    """Build post-QC waveform rows for observed/synthetic visual inspection.

    Parameters
    ----------
    event_station_records
        Prepared event-station table with waveform paths.
    qc_summary
        Side-specific QC table. Used to build comparison-eligible rows when
        ``comparison_eligible`` is not supplied.
    comparison_eligible
        Optional precomputed output from :func:`build_comparison_eligibility`.
    component
        Component to load for the visual comparison.
    passband
        Optional retained passband to select.
    event_id
        Optional event ID or IDs to select before loading waveforms.
    max_distance_km
        Optional distance limit in kilometers.
    max_records
        Optional maximum retained event-station rows to load.
    observed_waveform_col, synthetic_waveform_col
        Waveform path columns in ``event_station_records``.

    Returns
    -------
    pandas.DataFrame
        Rows with observed and synthetic trace objects, sample intervals,
        event-origin offsets, and distance metadata.
    """

    if comparison_eligible is None:
        if qc_summary is None:
            raise ValueError("Provide qc_summary or comparison_eligible.")
        eligible = build_comparison_eligibility(qc_summary)
    else:
        eligible = _read_table(comparison_eligible)
    records = _read_table(event_station_records).copy()
    if observed_waveform_col not in records.columns or synthetic_waveform_col not in records.columns:
        raise KeyError(f"event_station_records must include {observed_waveform_col!r} and {synthetic_waveform_col!r}.")
    component_key = str(component).strip().upper()
    if "component" not in eligible.columns:
        raise KeyError("comparison_eligible must include a 'component' column.")
    eligible = eligible.loc[eligible["component"].astype(str).str.upper().eq(component_key)].copy()
    if passband is not None and "passband" in eligible.columns:
        eligible = eligible.loc[eligible["passband"].astype(str).eq(str(passband))].copy()
    if event_id is not None:
        event_ids = {str(value) for value in ([event_id] if isinstance(event_id, str) else event_id)}
        eligible = eligible.loc[eligible["event_id"].astype(str).isin(event_ids)].copy()
    key = ["event_id", "station"]
    for column in key:
        if column not in eligible.columns or column not in records.columns:
            raise KeyError(f"comparison_eligible and event_station_records must include {column!r}.")
    if eligible.empty:
        return pd.DataFrame(
            columns=[
                "event_id",
                "event_name",
                "station",
                "component",
                "passband",
                "distance_km",
                "sta_lat",
                "sta_lon",
                "event_lat",
                "event_lon",
                "observed",
                "synthetic",
                "dt",
                "synthetic_dt",
                "observed_time_offset_s",
                "synthetic_time_offset_s",
            ]
        )
    selected = eligible[key + [column for column in ("component", "passband", "distance_km") if column in eligible.columns]].drop_duplicates(key)
    merged = selected.merge(records, on=key, how="left", suffixes=("", "_record"))
    merged = _coalesce_common_columns(merged, ["distance_km"])
    if max_distance_km is not None and "distance_km" in merged.columns:
        merged["distance_km"] = pd.to_numeric(merged["distance_km"], errors="coerce")
        merged = merged.loc[merged["distance_km"].le(float(max_distance_km))].copy()
    if "distance_km" in merged.columns:
        merged = merged.sort_values(["distance_km", "event_id", "station"], kind="stable")
    if max_records is not None:
        merged = merged.head(int(max_records))
    rows: list[dict[str, object]] = []
    waveform_cache: dict[str, object] = {}
    for _, row in merged.iterrows():
        observed_path = str(row.get(observed_waveform_col, "") or "").strip()
        synthetic_path = str(row.get(synthetic_waveform_col, "") or "").strip()
        if not observed_path or not synthetic_path:
            continue
        try:
            observed_trace = select_waveform_trace(_cached_loaded_waveform(observed_path, waveform_cache), station=row.get("station"), component=component_key)
            synthetic_trace = select_waveform_trace(_cached_loaded_waveform(synthetic_path, waveform_cache), station=row.get("station"), component=component_key)
        except Exception:
            continue
        origin = _event_origin_time(row)
        rows.append(
            {
                "event_id": row.get("event_id", ""),
                "event_name": row.get("event_name", row.get("event_title", "")),
                "station": row.get("station", ""),
                "component": component_key,
                "passband": row.get("passband", passband or ""),
                "distance_km": row.get("distance_km", np.nan),
                "sta_lat": _first_present(row, "sta_lat", "station_lat", "lat", "lat_x", "lat_y"),
                "sta_lon": _first_present(row, "sta_lon", "station_lon", "lon", "lon_x", "lon_y"),
                "event_lat": _first_present(row, "event_lat", "event_lat_event", "source_lat"),
                "event_lon": _first_present(row, "event_lon", "event_lon_event", "source_lon"),
                "observed": observed_trace,
                "synthetic": synthetic_trace,
                "dt": _trace_dt(observed_trace),
                "synthetic_dt": _trace_dt(synthetic_trace),
                "observed_time_offset_s": _trace_offset_s(observed_trace, origin),
                "synthetic_time_offset_s": _trace_offset_s(synthetic_trace, origin),
            }
        )
    return pd.DataFrame(rows)


def export_manual_review_queue(
    qc_summary: pd.DataFrame | str | Path,
    output_path: str | Path | None = None,
    *,
    cfg: SpatialVTKConfig | None = None,
) -> Path:
    """Write a manual-review queue from QC summary rows.

    Parameters
    ----------
    qc_summary
        Metric QC summary table.
    output_path
        CSV or JSON output path. When omitted, the standard
        ``manual_review_queue`` output path is resolved from the active config.
    cfg
        Optional config object used when resolving the default output path.

    Returns
    -------
    pathlib.Path
        Written queue path.
    """

    resolved_path = output_path or _resolve_output_path("manual_review_queue", kind="table", cfg=cfg, create_parent=True)
    return write_manual_review_queue(_read_table(qc_summary), resolved_path)


def export_manual_review_queue_from_qc_inventory(
    qc_summary: pd.DataFrame | str | Path,
    output_path: str | Path | None = None,
    *,
    cfg: SpatialVTKConfig | None = None,
    chunksize: int = 1_000_000,
    overwrite: bool = True,
    verbose: bool = False,
) -> Path:
    """Write a manual-review queue from a large QC inventory in chunks.

    Set ``overwrite=False`` to reuse an existing queue on notebook reruns.
    """

    resolved_path = output_path or _resolve_output_path("manual_review_queue", kind="table", cfg=cfg, create_parent=True)
    resolved_path = Path(resolved_path).expanduser()
    if resolved_path.exists() and not overwrite:
        _progress(verbose, f"Manual review queue: reusing existing {resolved_path}")
        return resolved_path
    queue_columns = list(QUEUE_COLUMNS)
    rows_by_key: dict[tuple[str, str], dict[str, object]] = {}
    for index, chunk in enumerate(_iter_qc_chunks(qc_summary, chunksize=chunksize, usecols=queue_columns), start=1):
        missing = [column for column in ("event_id", "station") if column not in chunk.columns]
        if missing:
            raise KeyError(f"QC summary is missing required columns: {missing}")
        work = chunk.copy()
        for column in queue_columns:
            if column not in work.columns:
                work[column] = ""
        work["event_id"] = work["event_id"].astype(str)
        work["station"] = work["station"].astype(str).str.strip().str.upper()
        work = work.loc[work["event_id"].str.strip().ne("") & work["station"].str.strip().ne("")]
        for row in work.loc[:, queue_columns].drop_duplicates(subset=["event_id", "station"]).to_dict(orient="records"):
            key = (str(row["event_id"]).strip(), str(row["station"]).strip().upper())
            current = rows_by_key.setdefault(key, {column: "" for column in queue_columns})
            for column in queue_columns:
                value = row.get(column, "")
                if current.get(column, "") in ("", None) and not pd.isna(value) and str(value).strip():
                    current[column] = value
            current["event_id"] = key[0]
            current["station"] = key[1]
        _progress(verbose, f"Manual review queue: chunk {index} scanned {len(chunk)} row(s); {len(rows_by_key)} event-station row(s)")
    rows = [rows_by_key[key] for key in sorted(rows_by_key)]
    return write_manual_review_queue(rows, resolved_path)


def _read_table(value: pd.DataFrame | str | Path) -> pd.DataFrame:
    """Read a dataframe, CSV, or Parquet table."""

    if isinstance(value, pd.DataFrame):
        return value.copy()
    path = Path(value).expanduser()
    return _shared_read_table(path)


def _shared_read_table(*args: Any, **kwargs: Any) -> pd.DataFrame:
    """Load shared table reading only when a workflow reads a table."""

    from spatial_vtk.io.tables import read_table

    return read_table(*args, **kwargs)


def _write_table(*args: Any, **kwargs: Any) -> Path:
    """Load shared table writing only when a workflow writes a table."""

    from spatial_vtk.io.tables import write_table

    return write_table(*args, **kwargs)


def _load_output_table(*args: Any, **kwargs: Any) -> pd.DataFrame:
    """Load configured output-table reading only when needed."""

    from spatial_vtk.io.tables import load_output_table

    return load_output_table(*args, **kwargs)


def _write_output_table(*args: Any, **kwargs: Any) -> Path:
    """Load configured output-table writing only when needed."""

    from spatial_vtk.io.tables import write_output_table

    return write_output_table(*args, **kwargs)


def _table_columns(value: pd.DataFrame | str | Path) -> list[str]:
    """Return table columns without loading full CSV data when possible."""

    if isinstance(value, pd.DataFrame):
        return list(value.columns)
    path = Path(value).expanduser()
    return _shared_table_columns(path)


def _shared_table_columns(*args: Any, **kwargs: Any) -> list[str]:
    """Load table schema inspection only when needed."""

    from spatial_vtk.io.tables import table_columns

    return table_columns(*args, **kwargs)


def _metrics_settings_from_config(*args: Any, **kwargs: Any) -> Any:
    """Load metric config parsing only for config-backed QC workflows."""

    from spatial_vtk.config.metrics import metrics_settings_from_config

    return metrics_settings_from_config(*args, **kwargs)


def _resolve_output_path(*args: Any, **kwargs: Any) -> Path:
    """Load output-registry resolution only for config-backed outputs."""

    from spatial_vtk.config.outputs import resolve_output_path

    return resolve_output_path(*args, **kwargs)


def _active_config() -> Any:
    """Load active-config runtime only when a config default is needed."""

    from spatial_vtk.config.runtime import active_config

    return active_config()


def _spatial_vtk_config_type() -> Any:
    """Load config class only when parsing a config path."""

    from spatial_vtk.config.runtime import SpatialVTKConfig

    return SpatialVTKConfig


def _waveform_path_records_and_column(
    records: pd.DataFrame,
    source: str,
    *,
    explicit_column: str | None = None,
) -> tuple[pd.DataFrame, str]:
    """Return records and a source path column, coalescing default candidates."""

    if explicit_column:
        if explicit_column not in records.columns:
            raise KeyError(f"Configured waveform path column {explicit_column!r} is missing for source {source!r}.")
        return records, explicit_column

    candidates = _waveform_path_column_candidates(source)
    existing = [column for column in candidates if column in records.columns]
    usable = [column for column in existing if _column_has_path_values(records[column])]
    if not usable:
        tried = ", ".join(candidates)
        raise KeyError(f"Could not find a waveform path column with paths for source {source!r}. Tried: {tried}")
    if len(usable) == 1:
        return records, usable[0]

    coalesced = records.copy()
    column = f"__svtk_{source}_waveform_path"
    values: list[str] = []
    for _, row in records.iterrows():
        text = ""
        for candidate in usable:
            text = _path_cell_text(row.get(candidate, ""))
            if text:
                break
        values.append(text)
    coalesced[column] = values
    return coalesced, column


def _waveform_path_column_candidates(source: str) -> tuple[str, ...]:
    """Return preferred waveform path columns for one source."""

    return (
        f"{source}_processed_waveform",
        f"{source}_waveform",
        f"{source}_mseed",
        f"{source}_pickle",
        f"{source}_raw_waveform",
    )


def _column_has_path_values(series: pd.Series) -> bool:
    """Return whether a path column has at least one non-empty path value."""

    return any(_path_cell_text(value) for value in series)


def _path_cell_text(value: object) -> str:
    """Return one waveform path cell as text, treating missing values as blank."""

    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except Exception:
        pass
    text = str(value).strip()
    return "" if text.lower() in {"", "nan", "none", "null"} else text


def _period_band_label(passband: str | Sequence[float]) -> str:
    """Return a public period-band label."""

    if isinstance(passband, str):
        numbers = re.findall(r"\d*\.?\d+(?:[eE][-+]?\d+)?", passband)
        if len(numbers) >= 2:
            return f"{float(numbers[0]):g}-{float(numbers[1]):g} sec"
        return passband
    if len(passband) != 2:
        raise ValueError(f"Passband entries must be strings or two-value period ranges; got {passband!r}.")
    return f"{float(passband[0]):g}-{float(passband[1]):g} sec"


def _source_available(record: pd.Series, source: str, *, default: bool) -> bool:
    """Return source availability for one event-station record."""

    candidates = [f"{source}_available", f"{source}_exists", f"has_{source}"]
    for column in candidates:
        if column in record.index:
            value = record.get(column)
            if pd.isna(value):
                return default
            return str(value).strip().lower() not in {"0", "false", "no", "n", "missing", "nan", ""}
    path_columns = _source_waveform_path_columns(record.index, source)
    if path_columns:
        return any(_nonempty_path_value(record.get(column)) for column in path_columns)
    return default


def _record_has_source_data(record: pd.Series, source: str) -> bool:
    """Return whether one row has data for a source."""

    candidates = [f"{source}_available", f"{source}_exists", f"has_{source}"]
    for column in candidates:
        if column in record.index:
            value = record.get(column)
            if pd.isna(value):
                return False
            return str(value).strip().lower() not in {"0", "false", "no", "n", "missing", "nan", ""}
    path_columns = _source_waveform_path_columns(record.index, source)
    if not path_columns:
        return True
    return any(_nonempty_path_value(record.get(column)) for column in path_columns)


def _source_waveform_path_columns(columns: Sequence[str], source: str) -> list[str]:
    """Return likely waveform path columns for one source."""

    source_key = str(source).strip().lower()
    aliases = {
        "observed": ("observed", "obs"),
        "synthetic": ("synthetic", "syn"),
    }.get(source_key, (source_key,))
    explicit = []
    for alias in aliases:
        explicit.extend(
            [
                f"{alias}_processed_waveform",
                f"{alias}_raw_waveform",
                f"{alias}_waveform",
                f"{alias}_waveform_path",
                f"{alias}_path",
                f"{alias}_mseed",
                f"{alias}_pickle",
            ]
        )
    present = [column for column in explicit if column in columns]
    if present:
        return present
    out: list[str] = []
    for column in columns:
        text = str(column).strip().lower()
        if not any(text.startswith(f"{alias}_") for alias in aliases):
            continue
        if "preprocessing" in text:
            continue
        if any(token in text for token in ("path", "waveform", "mseed", "pickle", "pkl", "asdf")):
            out.append(str(column))
    return out


def _nonempty_path_value(value: object) -> bool:
    """Return whether a table cell contains a plausible non-empty path."""

    if value is None:
        return False
    try:
        if pd.isna(value):
            return False
    except Exception:
        pass
    text = str(value).strip()
    return text.lower() not in {"", "nan", "none", "null"}


def _normalize_source_overlap_scope(value: object) -> str:
    """Normalize observed/synthetic overlap scope values."""

    token = str(value or "event").strip().lower().replace("-", "_")
    aliases = {
        "events": "event",
        "event_id": "event",
        "event_station_pair": "event_station",
        "event_station_pairs": "event_station",
        "event_station_record": "event_station",
        "records": "event_station",
        "record": "event_station",
        "pair": "event_station",
        "pairs": "event_station",
    }
    token = aliases.get(token, token)
    if token not in {"event", "event_station"}:
        raise ValueError("source_overlap_scope must be 'event' or 'event_station'.")
    return token


def _first_present(record: pd.Series, *columns: str) -> object:
    """Return the first present, non-empty value from a row."""

    for column in columns:
        if column not in record.index:
            continue
        value = record.get(column)
        if pd.isna(value) or str(value).strip() == "":
            continue
        return value
    return ""


def _event_origin_time(record: pd.Series) -> pd.Timestamp | None:
    """Resolve event origin time from common event-station columns.

    Parameters
    ----------
    record
        Event-station row.

    Returns
    -------
    pandas.Timestamp | None
        Parsed UTC event origin time, when available.
    """

    for column in ("start", "origin_time", "event_time", "time"):
        if column not in record.index:
            continue
        value = record.get(column)
        if pd.isna(value) or str(value).strip() == "":
            continue
        timestamp = pd.to_datetime(value, errors="coerce", utc=True)
        if not pd.isna(timestamp):
            return timestamp
    return None


def _qc_status(
    *,
    source: str,
    available: bool,
    metric_group: str,
    period_s: float,
    synthetic_max_frequency_hz: float | None,
) -> tuple[str, str]:
    """Return QC status and reason for one side/metric/period row."""

    if not available:
        return "fail", f"missing_{source}_waveform"
    if source == "synthetic" and metric_group == "spectral" and synthetic_max_frequency_hz:
        min_period_s = 1.0 / float(synthetic_max_frequency_hz)
        if np.isfinite(period_s) and float(period_s) < min_period_s:
            return "fail", "period_below_synthetic_min_period"
    return "pass", ""


def _read_trace_qc_lookup_table(trace_qc_summary: pd.DataFrame | str | Path) -> pd.DataFrame:
    """Read only the trace-QC columns needed by metric-QC lookup."""

    if isinstance(trace_qc_summary, pd.DataFrame):
        return trace_qc_summary.copy()
    path = Path(trace_qc_summary).expanduser()
    wanted = set(_TRACE_QC_REQUIRED_COLUMNS) | set(_TRACE_QC_PAYLOAD_COLUMNS)
    if path.suffix.lower() in {".csv", ""}:
        columns = [column for column in _table_columns(path) if column in wanted]
        return pd.read_csv(path, usecols=columns, low_memory=False)
    if path.suffix.lower() in {".parquet", ".pq"}:
        available = set(_table_columns(path))
        columns = [column for column in wanted if column in available]
        return pd.read_parquet(path, columns=columns)
    return _read_table(path)


def _trace_qc_lookup(
    trace_qc_summary: pd.DataFrame | str | Path | None,
    *,
    verbose: bool = False,
) -> dict[tuple[str, str, str, str, str], dict[str, object]]:
    """Build a lookup for side-specific waveform QC rows."""

    if trace_qc_summary is None:
        _progress(verbose, "Metric QC: no trace QC summary provided")
        return {}
    load_start = time.monotonic()
    if isinstance(trace_qc_summary, pd.DataFrame):
        _progress(verbose, f"Metric QC: indexing trace QC dataframe with {len(trace_qc_summary)} row(s)")
    else:
        _progress(verbose, f"Metric QC: loading trace QC summary {Path(trace_qc_summary).expanduser()}")
    qc = _read_trace_qc_lookup_table(trace_qc_summary)
    _progress(
        verbose,
        f"Metric QC: loaded {len(qc)} trace QC row(s) in {_format_duration(time.monotonic() - load_start)}",
    )
    missing = [column for column in _TRACE_QC_REQUIRED_COLUMNS if column not in qc.columns]
    if missing:
        raise KeyError(f"Trace QC summary is missing required columns: {missing}")
    index_start = time.monotonic()
    _progress(verbose, "Metric QC: building trace QC lookup")
    columns = list(_TRACE_QC_REQUIRED_COLUMNS)
    columns.extend(column for column in _TRACE_QC_PAYLOAD_COLUMNS if column in qc.columns)
    lookup: dict[tuple[str, str, str, str, str], dict[str, object]] = {}
    for values in qc.loc[:, columns].itertuples(index=False, name=None):
        row = dict(zip(columns, values))
        key = (
            str(row.get("source", "")).strip().lower(),
            str(row.get("event_id", "")).strip(),
            str(row.get("station", "")).strip().upper(),
            str(row.get("component", "")).strip().upper(),
            _period_band_label(str(row.get("passband", ""))),
        )
        status = str(row.get("qc_status", "")).strip().lower() or "pass"
        reason = str(row.get("qc_reason", "") if not pd.isna(row.get("qc_reason", "")) else "").strip()
        if key not in lookup or status == "fail":
            payload = dict(row)
            payload["qc_status"] = status
            payload["qc_reason"] = reason
            lookup[key] = payload
    _progress(
        verbose,
        f"Metric QC: indexed {len(lookup)} trace QC group(s) in {_format_duration(time.monotonic() - index_start)}",
    )
    return lookup


def _trace_qc_payload(
    trace_qc: dict[tuple[str, str, str, str, str], dict[str, object]],
    *,
    source: str,
    event_id: object,
    station: object,
    component: object,
    passband: str,
) -> dict[str, object]:
    """Return waveform-level QC payload for one metric-QC row."""

    if not trace_qc:
        return {}
    key = (
        str(source).strip().lower(),
        str(event_id).strip(),
        str(station).strip().upper(),
        str(component).strip().upper(),
        _period_band_label(passband),
    )
    return trace_qc.get(key, {})


def _apply_trace_qc(
    trace_payload: dict[str, object],
    *,
    current_status: str,
    current_reason: str,
) -> tuple[str, str]:
    """Apply waveform-level QC to one metric-QC row."""

    if not trace_payload:
        return current_status, current_reason
    trace_status = str(trace_payload.get("qc_status", "")).strip().lower() or "pass"
    trace_reason = str(trace_payload.get("qc_reason", "") if not pd.isna(trace_payload.get("qc_reason", "")) else "").strip()
    if str(trace_status).strip().lower() == "fail":
        return "fail", trace_reason or "trace_qc_failed"
    return current_status, current_reason


def _event_ids_from_inventory(
    inventory: pd.DataFrame | str | Path | None,
    root: str | Path | None,
    *,
    dataset: str,
) -> set[str]:
    """Infer event IDs from an inventory table or waveform root."""

    if inventory is None and root is not None:
        inventory = build_file_inventory(root, dataset=dataset, include_sha256=False)
    if inventory is None:
        return set()
    table = _read_table(inventory)
    event_ids: set[str] = set()
    for column in ("event_id", "filename", "path"):
        if column not in table.columns:
            continue
        for value in table[column].dropna().astype(str):
            match = re.search(r"(ci\\d+)", value)
            event_ids.add(match.group(1) if match else Path(value).stem)
    return event_ids


def _cached_loaded_waveform(path: str | Path, cache: dict[str, object]) -> object:
    """Load one waveform file with a small local cache.

    Parameters
    ----------
    path
        Waveform file path.
    cache
        Mutable cache keyed by expanded path string.

    Returns
    -------
    object
        Loaded waveform object.
    """

    key = str(Path(path).expanduser())
    if key not in cache:
        cache[key] = read_waveform_file(key)
    return cache[key]


def _trace_dt(trace: object) -> float:
    """Return the sample interval from one trace-like object.

    Parameters
    ----------
    trace
        ObsPy-like or mapping trace.

    Returns
    -------
    float
        Sample interval in seconds.
    """

    stats = _trace_stats(trace)
    value = _stat_value(stats, "delta", None)
    if value in (None, ""):
        sampling_rate = _stat_value(stats, "sampling_rate", None)
        value = 1.0 / float(sampling_rate) if sampling_rate not in (None, "", 0) else np.nan
    try:
        out = float(value)
    except Exception:
        out = np.nan
    return out if np.isfinite(out) and out > 0.0 else np.nan


def _trace_offset_s(trace: object, origin: pd.Timestamp | None) -> float:
    """Return trace start time relative to event origin.

    Parameters
    ----------
    trace
        ObsPy-like or mapping trace.
    origin
        Event origin time.

    Returns
    -------
    float
        Seconds from event origin to trace start, or zero when unavailable.
    """

    if origin is None:
        return 0.0
    start = _stat_value(_trace_stats(trace), "starttime", None)
    timestamp = pd.to_datetime(str(start), errors="coerce", utc=True) if start not in (None, "") else pd.NaT
    if pd.isna(timestamp):
        return 0.0
    return float((timestamp - origin).total_seconds())


def _trace_stats(trace: object) -> object:
    """Return stats metadata from trace-like objects."""

    if isinstance(trace, dict):
        return trace.get("stats", trace)
    return getattr(trace, "stats", None)


def _stat_value(stats: object, key: str, default: object = None) -> object:
    """Read one trace metadata value from mapping or attribute stats."""

    if stats is None:
        return default
    if isinstance(stats, dict):
        return stats.get(key, default)
    return getattr(stats, key, default)


def _qc_availability_from_summary(
    event_station_rows: pd.DataFrame,
    qc_summary: pd.DataFrame | str | Path,
    *,
    aggregate: str,
) -> pd.DataFrame:
    """Build post-QC event/station availability from side-specific QC rows."""

    qc = _read_table(qc_summary).copy()
    required = {"source", "event_id", "station", "qc_status"}
    missing = sorted(required - set(qc.columns))
    if missing:
        raise KeyError(f"QC summary is missing required columns: {missing}")
    aggregate_key = str(aggregate).strip().lower()
    if aggregate_key not in {"all_pass", "any_pass"}:
        raise ValueError("qc_aggregate must be 'all_pass' or 'any_pass'.")
    qc["_is_pass"] = qc["qc_status"].astype(str).str.lower().eq("pass")
    reducer = "all" if aggregate_key == "all_pass" else "any"
    side_status = (
        qc.assign(
            source=qc["source"].astype(str).str.lower(),
            station=qc["station"].astype(str).str.upper(),
            event_id=qc["event_id"].astype(str),
        )
        .groupby(["event_id", "station", "source"], as_index=False)["_is_pass"]
        .agg(reducer)
    )
    observed = side_status.loc[side_status["source"].eq("observed"), ["event_id", "station", "_is_pass"]].rename(columns={"_is_pass": "observed_available"})
    synthetic = side_status.loc[side_status["source"].eq("synthetic"), ["event_id", "station", "_is_pass"]].rename(columns={"_is_pass": "synthetic_available"})
    out = event_station_rows.copy()
    out["event_id"] = out["event_id"].astype(str)
    out["station"] = out["station"].astype(str).str.upper()
    out = out.merge(observed, on=["event_id", "station"], how="left")
    out = out.merge(synthetic, on=["event_id", "station"], how="left")
    out["observed_available"] = out["observed_available"].fillna(False).astype(bool)
    out["synthetic_available"] = out["synthetic_available"].fillna(False).astype(bool)
    return out


__all__ = [
    "build_comparison_eligibility",
    "build_metric_pair_retention_table",
    "build_metric_pair_retention_table_from_qc_inventory",
    "build_metric_qc_summary",
    "build_post_qc_record_table",
    "build_post_qc_record_table_from_qc_inventory",
    "build_qc_waveform_comparison_records",
    "build_qc_availability_table",
    "build_qc_drop_cause_table_from_qc_inventory",
    "build_event_station_pair_retention_table",
    "build_event_station_pair_retention_table_from_qc_inventory",
    "build_retention_figure_table",
    "build_waveform_qc_summary",
    "export_manual_review_queue",
    "export_manual_review_queue_from_qc_inventory",
    "filter_event_station_records_for_source_overlap",
    "load_standard_qc_inputs",
    "load_standard_qc_workflow_outputs",
    "load_comparison_eligible_records",
    "QCSummaryWorkflowResult",
    "qc_checkpoint_status_frame",
    "qc_inventory_readiness_from_config",
    "qc_overlap_readiness_from_config",
    "qc_summary_readiness_from_config",
    "StandardQCInputResult",
    "StandardQCWorkflowOutputResult",
    "run_qc_summary_workflow",
    "run_qc_summary_workflow_from_config",
    "write_comparison_eligibility_from_qc_inventory",
    "write_qc_inventory_overlap_from_config",
    "write_qc_inventory_overlap_from_full",
]

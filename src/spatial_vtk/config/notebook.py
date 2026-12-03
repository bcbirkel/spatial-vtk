"""Notebook display helpers.

Purpose
-------
This module registers lightweight IPython helpers used by the public tutorial
notebooks. The timing helpers print only wall-clock run time and can be
toggled from the active Spatial-VTK configuration.

Usage examples
--------------
Register automatic timing for later notebook cells:
  ``from spatial_vtk.config import register_svtk_cell_timer``
  ``register_svtk_cell_timer()``
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import importlib
import json
import os
import math
from pathlib import Path
import shlex
from time import perf_counter
from typing import Any, Callable, Iterator, Sequence
import warnings

from spatial_vtk.config.runtime import SpatialVTKConfig, active_config, get_saved_config_path
from spatial_vtk.config.compute import (
    SlurmSubmission,
    slurm_settings_from_config,
    slurm_settings_with_overrides,
    submit_or_print_slurm_script,
    write_inline_python_slurm_script,
)


@dataclass(frozen=True)
class NotebookRunContext:
    """Resolved paths and flags for a workflow notebook.

    Parameters
    ----------
    repo_root
        Repository or project root used by the notebook.
    config_path
        Config file loaded for the run.
    cfg
        Activated Spatial-VTK config.
    run_scenario
        Resolved run scenario applied to the config, or ``None`` when no
        scenario overlay is active.
    outputs_root, tables_dir, figures_dir, dashboards_dir, slurm_dir, logs_dir
        Standard output directories resolved from the config.
    run_local, submit_slurm, overwrite
        Common notebook execution flags read from environment variables.
    preview_rows, qc_chunksize, dashboard_chunksize, metric_batch_count
        Common notebook row/chunk controls read from environment variables.
    preprocess_continue_on_error
        Whether preprocessing should allow a partial event-station table when
        configured input waveform files are missing.
    """

    repo_root: Path
    config_path: Path
    cfg: SpatialVTKConfig
    run_scenario: str | None
    outputs_root: Path
    tables_dir: Path
    figures_dir: Path
    dashboards_dir: Path
    slurm_dir: Path
    logs_dir: Path
    run_local: bool
    submit_slurm: bool
    overwrite: bool
    preview_rows: int
    qc_chunksize: int
    dashboard_chunksize: int
    metric_batch_count: int
    preprocess_continue_on_error: bool

    def status_frame(self) -> Any:
        """Return a compact notebook table for the resolved run context.

        This is intended for setup cells. It gives notebooks one labelled
        display for the active config, run scenario, output directories, and
        execution flags instead of ad hoc ``print`` statements or local
        path tables.
        """

        import pandas as pd

        rows = [
            ("repo_root", self.repo_root),
            ("config_path", self.config_path),
            ("run_scenario", self.run_scenario),
            ("outputs_root", self.outputs_root),
            ("tables_dir", self.tables_dir),
            ("figures_dir", self.figures_dir),
            ("dashboards_dir", self.dashboards_dir),
            ("slurm_dir", self.slurm_dir),
            ("logs_dir", self.logs_dir),
            ("run_local", self.run_local),
            ("submit_slurm", self.submit_slurm),
            ("overwrite", self.overwrite),
            ("preview_rows", self.preview_rows),
            ("qc_chunksize", self.qc_chunksize),
            ("dashboard_chunksize", self.dashboard_chunksize),
            ("metric_batch_count", self.metric_batch_count),
            ("preprocess_continue_on_error", self.preprocess_continue_on_error),
        ]
        frame = pd.DataFrame(rows, columns=["name", "value"])
        roles_and_labels = frame["name"].astype(str).map(_notebook_context_role_and_label)
        frame["artifact"] = frame["name"].astype(str).map(lambda value: f"notebook_context_{value}")
        frame["artifact_role"] = roles_and_labels.map(lambda item: item[0])
        frame["artifact_label"] = roles_and_labels.map(lambda item: item[1])
        frame["status"] = [
            _notebook_context_status(str(row["name"]), row["value"])
            for _, row in frame.iterrows()
        ]
        frame["resolved_path"] = ""
        frame["path"] = ""
        frame["exists"] = pd.NA
        path_mask = frame["artifact_role"].isin({"project_root", "config_file", "output_directory"})
        for index, row in frame.loc[path_mask].iterrows():
            value = row["value"]
            if _is_blank_status_value(value):
                continue
            path = Path(value).expanduser()
            frame.at[index, "value"] = str(path)
            frame.at[index, "resolved_path"] = str(path)
            frame.at[index, "path"] = str(path)
            frame.at[index, "exists"] = path.exists()
            frame.at[index, "status"] = "ready" if path.exists() else "missing"
        return frame


def _notebook_context_role_and_label(name: str) -> tuple[str, str]:
    """Return a stable role and display label for one run-context field."""

    mapping = {
        "repo_root": ("project_root", "project root"),
        "config_path": ("config_file", "Spatial-VTK config"),
        "run_scenario": ("run_setting", "run scenario"),
        "outputs_root": ("output_directory", "output root directory"),
        "tables_dir": ("output_directory", "tables output directory"),
        "figures_dir": ("output_directory", "figures output directory"),
        "dashboards_dir": ("output_directory", "dashboard output directory"),
        "slurm_dir": ("output_directory", "Slurm script directory"),
        "logs_dir": ("output_directory", "log output directory"),
        "run_local": ("execution_flag", "run steps locally"),
        "submit_slurm": ("execution_flag", "submit Slurm jobs"),
        "overwrite": ("execution_flag", "overwrite existing outputs"),
        "preview_rows": ("notebook_setting", "preview row count"),
        "qc_chunksize": ("notebook_setting", "QC chunk size"),
        "dashboard_chunksize": ("notebook_setting", "dashboard chunk size"),
        "metric_batch_count": ("notebook_setting", "metric batch count"),
        "preprocess_continue_on_error": ("execution_flag", "allow partial preprocessing"),
    }
    return mapping.get(name, ("notebook_run_context", name.replace("_", " ")))


def _is_blank_status_value(value: object) -> bool:
    """Return whether a status-frame cell means "unset".

    pandas 3 stores ``None`` in mixed object columns as ``NaN``, so blank
    checks must treat missing scalars the same as ``None`` and ``""``.
    """

    if value is None or (isinstance(value, str) and value == ""):
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    return type(value).__name__ in {"NAType", "NaTType"}


def _notebook_context_status(name: str, value: object) -> str:
    """Return one compact status code for a run-context field."""

    if name in {"repo_root", "config_path", "outputs_root", "tables_dir", "figures_dir", "dashboards_dir", "slurm_dir", "logs_dir"}:
        if _is_blank_status_value(value):
            return "missing"
        return "ready" if Path(value).expanduser().exists() else "missing"
    if name == "run_scenario":
        return "not_configured" if _is_blank_status_value(value) else "active"
    if isinstance(value, bool):
        return "enabled" if value else "disabled"
    if _is_blank_status_value(value):
        return "not_configured"
    return "ok"


@dataclass(frozen=True)
class NotebookFigureSidecarSettings:
    """Environment-backed figure sidecar controls for notebooks.

    Parameters
    ----------
    enabled
        Whether figures should write row-provenance sidecars.
    rows
        Maximum sidecar rows to write. ``None`` means write all rows.
    directory
        Optional sidecar directory. Plotting functions default to a
        ``sidecars`` folder next to the figure when omitted.
    """

    enabled: bool = False
    rows: int | None = None
    directory: Path | None = None

    def kwargs(self, *, plural: bool = False) -> dict[str, object]:
        """Return keyword arguments accepted by Spatial-VTK plotting helpers.

        Parameters
        ----------
        plural
            Return ``write_sidecars`` instead of ``write_sidecar`` for helper
            contexts that manage several figure calls.
        """

        write_key = "write_sidecars" if plural else "write_sidecar"
        return {
            write_key: self.enabled,
            "sidecar_rows": self.rows,
            "sidecar_dir": self.directory,
        }

    def status_frame(self) -> Any:
        """Return a compact status table for sidecars written by these settings.

        The helper reads only the small JSON metadata files, not the plotted-row
        CSV sidecars. It is intended for notebook review cells after a figure
        block has run. When no figure metadata has been written yet, the frame
        contains one explanatory settings row instead of displaying as a blank
        notebook output.
        """

        import pandas as pd

        from spatial_vtk.visualize.figure_sidecars import figure_sidecar_status_frame

        frame = figure_sidecar_status_frame(self.directory)
        if not frame.empty:
            return frame

        metadata_count = None
        directory_path = None if self.directory is None else Path(self.directory).expanduser()
        if directory_path is not None:
            metadata_count = len(list(directory_path.glob("*.json")))
        status = self._readiness_status(metadata_count)
        row: dict[str, object] = {column: "" for column in frame.columns}
        row.update(
            {
                "figure": "figure_sidecar_status",
                "metadata_path": "" if directory_path is None else str(directory_path),
                "sidecar_status": status,
                "sidecar_message": self._readiness_message(metadata_count),
                "sidecars_enabled": bool(self.enabled),
                "sidecar_dir": "" if directory_path is None else str(directory_path),
                "sidecar_dir_exists": False if directory_path is None else directory_path.exists(),
                "sidecar_metadata_count": metadata_count,
                "sidecar_row_policy": "all_rows"
                if self.rows is None or int(self.rows) <= 0
                else "deterministic_sample",
                "sidecar_row_limit": None if self.rows is None or int(self.rows) <= 0 else int(self.rows),
            }
        )
        return pd.DataFrame([row], columns=[*frame.columns, *[key for key in row if key not in frame.columns]])

    def readiness_frame(self) -> Any:
        """Return a compact notebook table describing sidecar readiness.

        Unlike :meth:`status_frame`, this does not summarize individual figure
        metadata. It tells users whether sidecars are enabled, which directory
        will be inspected, how many JSON metadata files are present, and what
        row-sampling policy is configured.
        """

        import pandas as pd

        metadata_count = None
        if self.directory is not None:
            metadata_count = len(list(Path(self.directory).expanduser().glob("*.json")))
        row_policy = "all_rows" if self.rows is None or int(self.rows) <= 0 else "deterministic_sample"
        frame = pd.DataFrame(
            [
                ("enabled", bool(self.enabled)),
                ("directory", None if self.directory is None else str(self.directory)),
                ("metadata_file_count", metadata_count),
                ("row_policy", row_policy),
                ("row_limit", None if self.rows is None or int(self.rows) <= 0 else int(self.rows)),
                (
                    "message",
                    self._readiness_message(metadata_count),
                ),
            ],
            columns=["name", "value"],
        )
        frame["artifact"] = frame["name"].astype(str).map(lambda value: f"figure_sidecar_{value}")
        frame["artifact_label"] = frame["name"].astype(str).map(lambda value: value.replace("_", " ").title())
        frame["artifact_role"] = "figure_sidecar_setting"
        frame["status"] = self._readiness_status(metadata_count)
        frame["resolved_path"] = ""
        frame["path"] = ""
        frame["exists"] = pd.NA
        directory_path = None if self.directory is None else Path(self.directory).expanduser()
        directory_mask = frame["name"].eq("directory")
        if directory_path is not None:
            frame.loc[directory_mask, "resolved_path"] = str(directory_path)
            frame.loc[directory_mask, "path"] = str(directory_path)
            frame.loc[directory_mask, "exists"] = directory_path.exists()
        return frame

    def _readiness_status(self, metadata_count: int | None) -> str:
        """Return a compact machine-readable sidecar readiness status."""

        if not self.enabled:
            return "disabled"
        if self.directory is None:
            return "not_configured"
        if not Path(self.directory).expanduser().exists():
            return "missing_directory"
        if metadata_count == 0:
            return "empty"
        return "ready"

    def _readiness_message(self, metadata_count: int | None) -> str:
        """Return a human-readable sidecar readiness message."""

        if not self.enabled:
            return "Figure sidecars are disabled. Set SVTK_FIGURE_SIDECARS=1 or the figure-family sidecar flag to enable row provenance."
        if self.directory is None:
            return "Figure sidecars are enabled, but no sidecar directory is configured."
        if not Path(self.directory).expanduser().exists():
            return "Figure sidecars are enabled, but the sidecar directory has not been created yet."
        if metadata_count == 0:
            return "Figure sidecars are enabled, but no figure metadata JSON files are present yet."
        return "Figure sidecar metadata is available; inspect status_frame() for per-figure provenance."


@dataclass(frozen=True)
class NotebookFigureRenderGate:
    """Decision object for notebook figure rendering blocks."""

    ready: bool
    message: str
    missing_paths: tuple[Path, ...] = ()
    figures_enabled: bool = True

    def status_frame(self) -> Any:
        """Return a compact dataframe describing the render decision."""

        import pandas as pd

        status = self._status()
        common = {
            "name": "figure_render_gate",
            "artifact": "figure_render_gate",
            "artifact_label": "figure render gate",
            "artifact_role": "notebook_render_gate",
            "status": status,
        }
        if self.missing_paths:
            rows = [
                {
                    **common,
                    "ready": self.ready,
                    "figures_enabled": self.figures_enabled,
                    "message": self.message,
                    "missing_path": str(path),
                }
                for path in self.missing_paths
            ]
        else:
            rows = [
                {
                    **common,
                    "ready": self.ready,
                    "figures_enabled": self.figures_enabled,
                    "message": self.message,
                    "missing_path": "",
                }
            ]
        return pd.DataFrame(rows)

    def _status(self) -> str:
        """Return a compact machine-readable render-gate status."""

        if self.ready:
            return "ready"
        if not self.figures_enabled:
            return "disabled"
        return "missing_inputs"


_PLOT_SELECTION_DEFAULT = object()


@dataclass(frozen=True)
class NotebookFigureSettings:
    """Environment-backed figure controls for workflow notebooks.

    The settings object keeps notebook cells from repeating ``os.environ``
    parsing for common figure switches. Family-specific variables such as
    ``SVTK_METRIC_FIGURE_PASSBAND`` are checked before generic variables such
    as ``SVTK_FIGURE_PASSBAND``.
    """

    figure_kind: str | None = None
    figure_dir: Path | None = None
    make_figures: bool = False
    add_basemap: bool = False
    showfig: bool = False
    metric: str | None = None
    passband: str | None = None
    component: str | None = None
    components: list[str] | None = None
    model: str | None = None
    value_col: str = "log2_residual"
    sample_rows: int = 200_000
    robust_axis_percentile: float = 95.0
    station_aggregation: str = "mean"
    compare_to: str | None = None
    comparison_table: bool = False
    score_columns: list[str] | None = None
    pca_mode: str = "PC1"
    sidecars: NotebookFigureSidecarSettings = field(default_factory=NotebookFigureSidecarSettings)

    def context_kwargs(self, *, include_station_aggregation: bool = False) -> dict[str, object]:
        """Return keyword arguments accepted by large-run figure contexts."""

        kwargs: dict[str, object] = {
            "make_figures": self.make_figures,
            "sample_rows": self.sample_rows,
            "default_passband": self.passband,
            "default_components": self.components,
            "default_showfig": self.showfig,
            "default_model": self.model,
            "add_basemap": self.add_basemap,
            "robust_axis_percentile": self.robust_axis_percentile,
            **self.sidecars.kwargs(plural=True),
        }
        if include_station_aggregation:
            kwargs["station_aggregation"] = self.station_aggregation
        return kwargs

    def plot_kwargs(self, *, include_basemap: bool = False, plural_sidecars: bool = False) -> dict[str, object]:
        """Return keyword arguments accepted by individual plotting helpers."""

        kwargs: dict[str, object] = {
            "showfig": self.showfig,
            **self.sidecars.kwargs(plural=plural_sidecars),
        }
        if include_basemap:
            kwargs["add_basemap"] = self.add_basemap
        return kwargs

    def plot_selection_kwargs(
        self,
        *,
        passband: object = _PLOT_SELECTION_DEFAULT,
        components: object = _PLOT_SELECTION_DEFAULT,
        model: object = _PLOT_SELECTION_DEFAULT,
        showfig: object = _PLOT_SELECTION_DEFAULT,
        value_col: str | None = None,
        include_basemap: bool = False,
        include_robust_axis_percentile: bool = False,
        compare_to: object = _PLOT_SELECTION_DEFAULT,
        table: object = _PLOT_SELECTION_DEFAULT,
    ) -> dict[str, object]:
        """Return common selection kwargs for context-managed plotting calls.

        Parameters
        ----------
        passband, components, model, showfig
            Optional per-call overrides. When omitted, the corresponding
            setting from this object is used. Pass ``None`` explicitly when a
            figure should intentionally show all values for that dimension.
        value_col
            Optional metric value column to forward.
        include_basemap
            Include ``add_basemap`` in the returned kwargs.
        include_robust_axis_percentile
            Include ``robust_axis_percentile`` in the returned kwargs.
        compare_to, table
            Optional standard diagnostic comparison settings to include. These
            are omitted by default because not every plotting context accepts
            them. Pass ``self.compare_to`` or ``self.comparison_table`` when
            calling a standard diagnostic plot that supports those options.
        """

        sentinel = _PLOT_SELECTION_DEFAULT
        resolved_passband = self.passband if passband is sentinel else passband
        resolved_components = self.components if components is sentinel else components
        resolved_model = self.model if model is sentinel else model
        resolved_showfig = self.showfig if showfig is sentinel else bool(showfig)
        kwargs: dict[str, object] = {
            "passband": resolved_passband,
            "components": resolved_components,
            "model": resolved_model,
            "showfig": resolved_showfig,
        }
        if value_col is not None:
            kwargs["value_col"] = value_col
        if include_basemap:
            kwargs["add_basemap"] = self.add_basemap
        if include_robust_axis_percentile:
            kwargs["robust_axis_percentile"] = self.robust_axis_percentile
        if compare_to is not sentinel:
            kwargs["compare_to"] = compare_to
        if table is not sentinel:
            kwargs["table"] = bool(table)
        return kwargs

    def status_frame(self) -> Any:
        """Return a compact sidecar status table for this figure family."""

        return self.sidecars.status_frame()

    def render_gate(
        self,
        required_paths: Iterable[str | Path | None] | None = None,
        *,
        disabled_message: str | None = None,
        missing_message: str | None = None,
        ready_message: str = "Figure inputs are ready.",
    ) -> NotebookFigureRenderGate:
        """Return whether a notebook figure block should render.

        Parameters
        ----------
        required_paths
            Optional paths that must exist before the figure block can load
            inputs. Missing paths are reported without loading any tables. A
            ``None`` value is reported as ``"<not configured>"``.
        disabled_message
            Message used when ``make_figures`` is false. When omitted, a
            standard ``SVTK_MAKE_FIGURES`` hint is used.
        missing_message
            Message used when one or more required paths are missing. The
            returned gate also exposes the exact missing paths.
        ready_message
            Message used when figures are enabled and all required paths exist.
        """

        if not self.make_figures:
            return NotebookFigureRenderGate(
                ready=False,
                message=disabled_message or "Skipping figures. Set SVTK_MAKE_FIGURES=1 to render them.",
                figures_enabled=False,
            )
        missing_list: list[Path] = []
        for item in required_paths or ():
            if item is None:
                missing_list.append(Path("<not configured>"))
                continue
            path = Path(item)
            if not path.exists():
                missing_list.append(path)
        missing = tuple(missing_list)
        if missing:
            if missing_message is None:
                missing_message = f"Skipping figures until {len(missing)} required input path(s) exist."
            return NotebookFigureRenderGate(
                ready=False,
                message=missing_message,
                missing_paths=missing,
                figures_enabled=True,
            )
        return NotebookFigureRenderGate(ready=True, message=ready_message, figures_enabled=True)


def render_notebook_figure(
    plot_func: Callable[..., Any],
    outputs: Any,
    figure_path_name: str,
    settings: NotebookFigureSettings,
    *args: Any,
    stem: str | None = None,
    stem_parts: Sequence[object] | None = None,
    include_basemap: bool = False,
    display_func: Callable[[Any], Any] | None = None,
    display_result: bool | None = None,
    close: bool = True,
    savefig: bool = True,
    **kwargs: Any,
) -> Any:
    """Render one notebook figure with configured output and sidecar defaults.

    Parameters
    ----------
    plot_func
        Plotting function to call.
    outputs
        Output group that owns the configured figure path.
    figure_path_name
        Figure artifact name in ``outputs``.
    settings
        Notebook figure settings that provide ``showfig``, optional basemap,
        and sidecar keyword arguments.
    *args
        Positional arguments forwarded to ``plot_func``.
    stem, stem_parts
        Optional figure filename stem override passed to
        ``outputs.figure_path``.
    include_basemap
        Whether to pass ``settings.add_basemap`` to ``plot_func``.
    display_func
        Optional display callable, such as IPython ``display``.
    display_result
        Whether to call ``display_func``. When omitted, the helper displays
        only when ``settings.showfig`` is false, avoiding duplicate notebook
        output when plotting functions are asked to show figures themselves.
    close
        Whether to close the returned Matplotlib figure after optional display.
    savefig
        Whether to request figure saving from ``plot_func``.
    **kwargs
        Additional keyword arguments forwarded to ``plot_func``. Explicit
        values here override settings-derived defaults.

    Returns
    -------
    object
        The object returned by ``plot_func``.
    """

    output_path = outputs.figure_path(figure_path_name, stem=stem, stem_parts=stem_parts)
    plot_kwargs = {
        **settings.plot_kwargs(include_basemap=include_basemap),
        "savefig": savefig,
        "outpath": output_path,
        **kwargs,
    }
    figure = plot_func(*args, **plot_kwargs)
    should_display = display_func is not None and (
        not settings.showfig if display_result is None else bool(display_result)
    )
    if should_display:
        display_func(figure)
    if close:
        import matplotlib.pyplot as plt

        plt.close(figure)
    return figure


@dataclass(frozen=True)
class NotebookDashboardCommands:
    """Config-backed dashboard launch plan for workflow notebooks.

    Parameters
    ----------
    metrics_command, qc_command
        Shell-safe fallback commands for launching the metrics and QC
        dashboards from a terminal.
    metrics_port, qc_port
        Requested ports before any ``auto_port`` fallback.
    launch_metrics_dashboard, launch_qc_dashboard
        Whether notebooks should launch dashboards from the kernel. When false,
        notebooks can display or print the terminal command instead.
    auto_port
        Whether dashboard launch helpers may move to the next available port.
    proxy_mode
        Whether launch helpers use reverse-proxy settings for notebook
        environments.
    metrics_row_limit, metrics_summary_display_rows, metrics_download_rows
        Optional metrics-dashboard runtime limits forwarded to the Streamlit
        process and terminal command fallback.
    config_path
        Resolved config path passed to package dashboard launch helpers.
    run_scenario
        Optional run scenario passed to dashboard launch helpers.
    """

    metrics_command: str
    qc_command: str
    metrics_port: int
    qc_port: int
    launch_metrics_dashboard: bool
    launch_qc_dashboard: bool
    auto_port: bool
    proxy_mode: bool
    config_path: Path
    metrics_row_limit: int | str | None = None
    metrics_summary_display_rows: int | str | None = None
    metrics_download_rows: int | str | None = None
    run_scenario: str | None = None

    def metrics_launch_kwargs(self, *, show: bool = True) -> dict[str, object]:
        """Return keyword arguments for ``launch_configured_metrics_dashboard``."""

        kwargs: dict[str, object] = {
            "config_path": self.config_path,
            "server_port": self.metrics_port,
            "auto_port": self.auto_port,
            "proxy_mode": self.proxy_mode,
            "show": bool(show),
        }
        if self.metrics_row_limit is not None:
            kwargs["row_limit"] = self.metrics_row_limit
        if self.metrics_summary_display_rows is not None:
            kwargs["summary_display_rows"] = self.metrics_summary_display_rows
        if self.metrics_download_rows is not None:
            kwargs["download_rows"] = self.metrics_download_rows
        if self.run_scenario is not None:
            kwargs["run_scenario"] = self.run_scenario
        return kwargs

    def qc_launch_kwargs(self, *, show: bool = True) -> dict[str, object]:
        """Return keyword arguments for ``launch_configured_qc_dashboard``."""

        kwargs: dict[str, object] = {
            "config_path": self.config_path,
            "server_port": self.qc_port,
            "auto_port": self.auto_port,
            "proxy_mode": self.proxy_mode,
            "show": bool(show),
        }
        if self.run_scenario is not None:
            kwargs["run_scenario"] = self.run_scenario
        return kwargs

    def status_frame(self) -> Any:
        """Return a display-ready dashboard launch plan.

        The frame shows both the Python-launch settings and the terminal command
        fallback, plus the configured dashboard paths that each dashboard will
        read. It is intended for notebooks, where users need to verify launch
        inputs without resolving paths manually.
        """

        import pandas as pd

        from spatial_vtk.visualize.dashboard import dashboard_output_paths

        cfg = SpatialVTKConfig.from_file(self.config_path, run_scenario=self.run_scenario)
        paths = dashboard_output_paths(cfg=cfg, create_parent=False, include_summary_tables=False)
        metrics_dataset_dir = paths["metrics_dashboard_root"]
        dashboard_summary_table_dir = paths["dashboard_summary_root"]
        qc_trace_summary_table = paths["qc_trace_summary_path"]
        common = {
            "config_path": str(self.config_path),
            "config_exists": self.config_path.exists(),
            "run_scenario": self.run_scenario or "",
            "auto_port": self.auto_port,
            "proxy_mode": self.proxy_mode,
            "metrics_row_limit": self.metrics_row_limit if self.metrics_row_limit is not None else "",
            "metrics_summary_display_rows": (
                self.metrics_summary_display_rows if self.metrics_summary_display_rows is not None else ""
            ),
            "metrics_download_rows": self.metrics_download_rows if self.metrics_download_rows is not None else "",
        }
        rows = [
            {
                "name": "metrics_dashboard",
                "artifact": "metrics_dashboard",
                "artifact_label": "metrics dashboard launch plan",
                "artifact_role": "dashboard_launch_plan",
                "status": "launch_requested" if self.launch_metrics_dashboard else "command",
                "dashboard": "metrics",
                "requested_port": self.metrics_port,
                "launch_requested": self.launch_metrics_dashboard,
                "metrics_dataset_dir": str(metrics_dataset_dir),
                "metrics_dataset_dir_exists": metrics_dataset_dir.exists(),
                "dashboard_summary_table_dir": str(dashboard_summary_table_dir),
                "dashboard_summary_table_dir_exists": dashboard_summary_table_dir.exists(),
                "qc_trace_summary_table": "",
                "qc_trace_summary_table_exists": None,
                "terminal_command": self.metrics_command,
                **common,
            },
            {
                "name": "qc_dashboard",
                "artifact": "qc_dashboard",
                "artifact_label": "QC dashboard launch plan",
                "artifact_role": "dashboard_launch_plan",
                "status": "launch_requested" if self.launch_qc_dashboard else "command",
                "dashboard": "qc",
                "requested_port": self.qc_port,
                "launch_requested": self.launch_qc_dashboard,
                "metrics_dataset_dir": "",
                "metrics_dataset_dir_exists": None,
                "dashboard_summary_table_dir": "",
                "dashboard_summary_table_dir_exists": None,
                "qc_trace_summary_table": str(qc_trace_summary_table),
                "qc_trace_summary_table_exists": qc_trace_summary_table.exists(),
                "terminal_command": self.qc_command,
                **common,
            },
        ]
        return pd.DataFrame(rows)


def find_repo_root(start: str | Path | None = None) -> Path:
    """Find the nearest Spatial-VTK repository root.

    Parameters
    ----------
    start
        Directory to search from. When omitted, the current working directory
        is used.

    Returns
    -------
    pathlib.Path
        First parent containing ``pyproject.toml`` and ``src/spatial_vtk``.
        If none is found, the resolved start directory is returned.
    """

    current = Path(start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "pyproject.toml").exists() and (candidate / "src" / "spatial_vtk").exists():
            return candidate
    return current


def prepare_notebook_geospatial_environment(
    *,
    clear_proj_env: bool | None = None,
    loky_max_cpu_count: int | str | None = None,
) -> dict[str, str]:
    """Prepare environment variables that affect notebook geospatial workflows.

    Some shell environments export ``PROJ_LIB`` or ``PROJ_DATA`` for a separate
    GIS installation. Rasterio, pyproj, and contextily may then read an
    incompatible ``proj.db`` before they can use the package environment's
    database. Tutorial notebooks call this during bootstrap so a fresh checkout
    can run without relying on the user's shell-specific GIS settings.

    Spatial-statistics notebooks can also request ``LOKY_MAX_CPU_COUNT`` to keep
    joblib/loky CPU detection quiet and bounded in containerized notebook
    environments.

    Parameters
    ----------
    clear_proj_env
        Whether to remove ``PROJ_LIB`` and ``PROJ_DATA`` from ``os.environ``.
        When omitted, the default is ``True`` unless
        ``SVTK_KEEP_PROJ_ENV=1`` is set.
    loky_max_cpu_count
        Optional value to set as ``LOKY_MAX_CPU_COUNT`` when the variable is not
        already defined. Pass ``1`` for small tutorial notebooks that use
        spatial-statistics helpers with joblib-backed dependencies.

    Returns
    -------
    dict
        Mapping of environment variables that were removed to their previous
        values. The return value is intended for debugging; notebooks do not
        print it by default.
    """

    if clear_proj_env is None:
        clear_proj_env = not _env_bool("SVTK_KEEP_PROJ_ENV", default=False)
    if not clear_proj_env:
        removed: dict[str, str] = {}
    else:
        removed = {}
        for name in ("PROJ_LIB", "PROJ_DATA"):
            value = os.environ.pop(name, None)
            if value:
                removed[name] = value

    if loky_max_cpu_count is not None:
        os.environ.setdefault("LOKY_MAX_CPU_COUNT", str(loky_max_cpu_count))
    return removed


def notebook_run_context(
    config_path: str | Path | None = None,
    *,
    run_scenario: str | None = None,
    start: str | Path | None = None,
    activate: bool = True,
    create_dirs: bool = True,
) -> NotebookRunContext:
    """Resolve the standard context for Spatial-VTK workflow notebooks.

    Parameters
    ----------
    config_path
        Explicit config path. When omitted, common project-relative locations
        and ``SVTK_CONFIG`` discovery are used.
    run_scenario
        Optional ``run_scenarios`` overlay to apply before activating the
        config. When omitted, ``SVTK_RUN_SCENARIO`` is honored if set.
    start
        Directory used to find the repository root.
    activate
        Whether to activate the loaded config.
    create_dirs
        Whether to create standard output directories.

    Returns
    -------
    NotebookRunContext
        Resolved config, output directories, and execution flags.
    """

    repo_root = find_repo_root(start)
    resolved_config = _resolve_notebook_config_path(repo_root, config_path)
    scenario = run_scenario if run_scenario is not None else os.environ.get("SVTK_RUN_SCENARIO")
    cfg = SpatialVTKConfig.from_file(resolved_config, run_scenario=scenario)
    if activate:
        cfg.activate()

    outputs_root = Path(cfg.path("outputs.root", create_parent=create_dirs) or (cfg.root_dir / "outputs"))
    tables_dir = Path(cfg.path("outputs.tables", create_parent=create_dirs) or (outputs_root / "tables"))
    figures_dir = Path(cfg.path("outputs.figures", create_parent=create_dirs) or (outputs_root / "figures"))
    dashboards_dir = Path(cfg.path("outputs.dashboards", create_parent=create_dirs) or (outputs_root / "dashboards"))
    slurm_dir = outputs_root / "slurm"
    logs_dir = outputs_root / "logs"
    if create_dirs:
        for directory in (outputs_root, tables_dir, figures_dir, dashboards_dir, slurm_dir, logs_dir):
            directory.mkdir(parents=True, exist_ok=True)

    return NotebookRunContext(
        repo_root=repo_root,
        config_path=resolved_config,
        cfg=cfg,
        run_scenario=scenario,
        outputs_root=outputs_root,
        tables_dir=tables_dir,
        figures_dir=figures_dir,
        dashboards_dir=dashboards_dir,
        slurm_dir=slurm_dir,
        logs_dir=logs_dir,
        run_local=_env_bool("SVTK_RUN_LOCAL", default=False),
        submit_slurm=_env_bool("SVTK_SUBMIT_SLURM", default=False),
        overwrite=_env_bool("SVTK_OVERWRITE", default=False),
        preview_rows=_env_int("SVTK_PREVIEW_ROWS", default=5),
        qc_chunksize=_env_int("SVTK_QC_CHUNKSIZE", default=1_000_000),
        dashboard_chunksize=_env_int("SVTK_DASHBOARD_CHUNKSIZE", default=100_000),
        metric_batch_count=_env_int("SVTK_METRIC_BATCH_COUNT", default=100),
        preprocess_continue_on_error=_env_bool("SVTK_PREPROCESS_CONTINUE_ON_ERROR", default=True),
    )


def print_notebook_context(context: NotebookRunContext) -> None:
    """Print a compact run-context summary for a notebook setup cell."""

    print(f"repo_root: {context.repo_root}")
    print(f"config_path: {context.config_path}")
    print(f"run_scenario: {context.run_scenario or ''}")
    print(f"outputs_root: {context.outputs_root}")
    print(f"tables_dir: {context.tables_dir}")
    print(f"figures_dir: {context.figures_dir}")
    print(
        "SUBMIT_SLURM="
        f"{context.submit_slurm} RUN_LOCAL={context.run_local} OVERWRITE={context.overwrite}"
    )
    print(
        "PREVIEW_ROWS="
        f"{context.preview_rows} QC_CHUNKSIZE={context.qc_chunksize} "
        f"DASHBOARD_CHUNKSIZE={context.dashboard_chunksize} "
        f"METRIC_BATCH_COUNT={context.metric_batch_count}"
    )
    print(f"PREPROCESS_CONTINUE_ON_ERROR={context.preprocess_continue_on_error}")


def display_output_table_previews(
    keys: Iterable[str | tuple[str, str]] | dict[str, str],
    *,
    cfg: SpatialVTKConfig | None = None,
    nrows: int = 5,
    display_fn: Callable[[Any], Any] | None = None,
) -> dict[str, Path]:
    """Print paths and display bounded previews for configured output tables.

    Parameters
    ----------
    keys
        Output table keys, ``(label, key)`` pairs, or a ``label -> key``
        mapping. Labels are printed before each preview; keys are resolved
        through the configured output registry.
    cfg
        Optional Spatial-VTK config. When omitted, the active config is used by
        the underlying output resolver.
    nrows
        Number of rows to preview from each existing table.
    display_fn
        Optional display function. When omitted, IPython's ``display`` is used
        if available, otherwise dataframes are printed as plain text.

    Returns
    -------
    dict
        Mapping from display labels to resolved output paths.
    """

    from spatial_vtk.config.outputs import resolve_output_path
    from spatial_vtk.io import preview_output_table

    display = _notebook_display(display_fn)
    resolved: dict[str, Path] = {}
    for label, key in _preview_key_items(keys):
        path = resolve_output_path(key, kind="table", cfg=cfg)
        resolved[label] = path
        print(f"\n{label}: {path}")
        if not path.exists():
            print(f"{label} is not ready yet.")
            continue
        preview = preview_output_table(key, cfg=cfg, nrows=nrows)
        if display is not None:
            display(preview)
        elif hasattr(preview, "to_string"):
            print(preview.to_string(index=False))
        else:
            print(preview)
    return resolved


def _preview_key_items(keys: Iterable[str | tuple[str, str]] | dict[str, str]) -> list[tuple[str, str]]:
    """Return ``(label, output_key)`` pairs for preview requests."""

    items = keys.items() if isinstance(keys, dict) else keys
    normalized: list[tuple[str, str]] = []
    for item in items:
        if isinstance(item, str):
            normalized.append((item, item))
        else:
            label, key = item
            normalized.append((str(label), str(key)))
    return normalized


def _notebook_display(display_fn: Callable[[Any], Any] | None = None) -> Callable[[Any], Any] | None:
    """Return a notebook display function when available."""

    if display_fn is not None:
        return display_fn
    try:
        from IPython.display import display as ipython_display

        return ipython_display
    except Exception:
        return None


def notebook_figure_sidecar_settings(
    figure_kind: str | None = None,
    *,
    figure_dir: str | Path | None = None,
    sidecar_dir: str | Path | None = None,
    default_enabled: bool = False,
    default_rows: int | None = None,
) -> NotebookFigureSidecarSettings:
    """Return standard notebook figure sidecar settings from the environment.

    Parameters
    ----------
    figure_kind
        Optional figure family token such as ``"metric"``, ``"spatial"``,
        ``"context"``, ``"qc"``, or ``"waveform"``. Family-specific
        variables such as ``SVTK_METRIC_FIGURE_SIDECARS`` and
        ``SVTK_METRIC_FIGURE_SIDECAR_ROWS`` are checked before generic
        ``SVTK_FIGURE_SIDECARS`` and ``SVTK_FIGURE_SIDECAR_ROWS``.
    figure_dir
        Figure output directory. When provided and ``sidecar_dir`` is omitted,
        the returned directory is ``figure_dir / "sidecars"``.
    sidecar_dir
        Explicit sidecar directory override.
    default_enabled
        Fallback enabled value when no environment variable is set.
    default_rows
        Fallback row limit. ``None`` writes all rows.

    Returns
    -------
    NotebookFigureSidecarSettings
        Parsed settings suitable for ``plot(..., **settings.kwargs())``.
    """

    prefix = _figure_env_prefix(figure_kind)
    enabled_names = []
    row_names = []
    if prefix:
        enabled_names.append(f"SVTK_{prefix}_FIGURE_SIDECARS")
        row_names.append(f"SVTK_{prefix}_FIGURE_SIDECAR_ROWS")
    enabled_names.extend(("SVTK_FIGURE_SIDECARS", "SVTK_WRITE_FIGURE_SIDECARS", "SVTK_WRITE_SIDECARS"))
    row_names.append("SVTK_FIGURE_SIDECAR_ROWS")

    enabled = _env_bool_first(enabled_names, default=default_enabled)
    rows = _env_optional_int_first(row_names, default=default_rows)
    directory = Path(sidecar_dir).expanduser() if sidecar_dir is not None else None
    if directory is None and figure_dir is not None:
        directory = Path(figure_dir).expanduser() / "sidecars"
    return NotebookFigureSidecarSettings(enabled=enabled, rows=rows, directory=directory)


def notebook_figure_settings(
    figure_kind: str | None = None,
    *,
    figure_dir: str | Path | None = None,
    figure_subdir: str | Path | None = None,
    sidecar_dir: str | Path | None = None,
    default_make_figures: bool = False,
    default_add_basemap: bool = False,
    default_showfig: bool = False,
    default_metric: str | None = None,
    default_passband: str | None = None,
    default_component: str | None = None,
    default_model: str | None = None,
    default_value_col: str = "log2_residual",
    default_sample_rows: int = 200_000,
    default_robust_axis_percentile: float = 95.0,
    default_station_aggregation: str = "mean",
    default_score_columns: list[str] | tuple[str, ...] | None = None,
    default_pca_mode: str = "PC1",
    default_sidecar_rows: int | None = None,
) -> NotebookFigureSettings:
    """Return standard notebook figure settings from environment variables.

    Parameters
    ----------
    figure_kind
        Optional figure family token such as ``"metric"``, ``"spatial"``,
        ``"context"``, ``"qc"``, ``"region"``, or ``"waveform"``.
        Family-specific variables are checked before generic variables. For
        example, ``figure_kind="metric"`` checks
        ``SVTK_MAKE_METRIC_FIGURES`` before ``SVTK_MAKE_FIGURES`` and
        ``SVTK_METRIC_FIGURE_PASSBAND`` before ``SVTK_FIGURE_PASSBAND``.
    figure_dir, figure_subdir, sidecar_dir
        Figure and sidecar directories passed through to
        :func:`notebook_figure_sidecar_settings`. When ``figure_dir`` is
        omitted, the active config's ``outputs.figures`` directory is used
        when available. ``figure_subdir`` appends a family-specific
        subdirectory such as ``"metrics"`` to that configured root.
    default_make_figures, default_add_basemap, default_showfig
        Fallback booleans when no corresponding environment variable is set.
    default_metric, default_passband, default_component, default_model,
    default_value_col
        Fallback single-figure filters and value column.
    default_sample_rows, default_robust_axis_percentile
        Fallback dense-plot controls.
    default_station_aggregation
        Fallback station aggregation method for station-summary figures.
    default_score_columns
        Fallback score columns for optional GOF/score trend diagnostics.
    default_pca_mode
        Fallback PCA mode name for spatial PCA summary figures.
    default_sidecar_rows
        Fallback sidecar row count.

    Returns
    -------
    NotebookFigureSettings
        Parsed settings suitable for large-run figure contexts and individual
        plotting helpers.
    """

    prefix = _figure_env_prefix(figure_kind)

    make_names: list[str] = []
    if prefix:
        make_names.append(f"SVTK_MAKE_{prefix}_FIGURES")
    make_names.append("SVTK_MAKE_FIGURES")

    passband_names = _figure_setting_names(prefix, "PASSBAND")
    metric_names = _figure_setting_names(prefix, "METRIC")
    component_names = _figure_setting_names(prefix, "COMPONENTS")
    component_names.extend(_figure_setting_names(prefix, "COMPONENT"))
    model_names = _figure_setting_names(prefix, "MODEL")
    value_col_names = _figure_setting_names(prefix, "VALUE_COL")
    showfig_names = _figure_setting_names(prefix, "SHOWFIG")
    sample_row_names = _figure_setting_names(prefix, "SAMPLE_ROWS")
    robust_names = _figure_setting_names(prefix, "ROBUST_PERCENTILE")
    compare_to_names = _figure_setting_names(prefix, "COMPARE_TO")
    comparison_table_names = _figure_setting_names(prefix, "COMPARISON_TABLE")
    score_column_names = _figure_setting_names(prefix, "SCORE_COLUMNS")
    pca_mode_names = _figure_setting_names(prefix, "PCA_MODE")

    aggregation_names = []
    if prefix:
        aggregation_names.append(f"SVTK_{prefix}_STATION_AGGREGATION")
    aggregation_names.append("SVTK_STATION_AGGREGATION")
    if prefix == "SCORE_TREND":
        make_names = ["SVTK_MAKE_SCORE_TRENDS", "SVTK_MAKE_SCORE_TREND_FIGURES"]
        score_column_names.insert(0, "SVTK_SCORE_TREND_COLUMNS")
    if prefix == "REGION":
        metric_names.insert(0, "SVTK_REGION_BOX_METRIC")
        passband_names.insert(0, "SVTK_REGION_BOX_PASSBAND")
        component_names.insert(0, "SVTK_REGION_BOX_COMPONENT")
        model_names.insert(0, "SVTK_REGION_BOX_MODEL")
        value_col_names.insert(0, "SVTK_REGION_VALUE_COL")
        compare_to_names.insert(0, "SVTK_REGION_COMPARE_TO")
        sample_row_names.insert(0, "SVTK_REGION_FIGURE_ROWS")
    if prefix == "SPATIAL":
        pca_mode_names.insert(0, "SVTK_PCA_MODE")

    component = _env_text_first(component_names, default=default_component)
    components = _env_list_first(component_names)
    if components is None and component:
        components = [component]
    default_scores = list(default_score_columns) if default_score_columns is not None else None

    resolved_figure_dir = _resolve_notebook_figure_dir(figure_dir, figure_subdir=figure_subdir)

    return NotebookFigureSettings(
        figure_kind=figure_kind,
        figure_dir=resolved_figure_dir,
        make_figures=_env_bool_first(make_names, default=default_make_figures),
        add_basemap=_env_bool("SVTK_ADD_BASEMAP", default=default_add_basemap),
        showfig=_env_bool_first(showfig_names, default=default_showfig),
        metric=_env_text_first(metric_names, default=default_metric),
        passband=_env_text_first(passband_names, default=default_passband),
        component=component,
        components=components,
        model=_env_text_first(model_names, default=default_model),
        value_col=_env_text_first(value_col_names, default=default_value_col) or default_value_col,
        sample_rows=_env_int_first(sample_row_names, default=default_sample_rows),
        robust_axis_percentile=_env_float_first(robust_names, default=default_robust_axis_percentile),
        station_aggregation=_env_text_first(aggregation_names, default=default_station_aggregation)
        or default_station_aggregation,
        compare_to=_env_text_first(compare_to_names),
        comparison_table=_env_bool_first(comparison_table_names, default=False),
        score_columns=_env_list_first(score_column_names) or default_scores,
        pca_mode=_env_text_first(pca_mode_names, default=default_pca_mode) or default_pca_mode,
        sidecars=notebook_figure_sidecar_settings(
            figure_kind,
            figure_dir=resolved_figure_dir,
            sidecar_dir=sidecar_dir,
            default_rows=default_sidecar_rows,
        ),
    )


def _resolve_notebook_figure_dir(
    figure_dir: str | Path | None,
    *,
    figure_subdir: str | Path | None = None,
) -> Path | None:
    """Resolve the figure directory used by notebook figure settings."""

    if figure_dir is not None:
        resolved = Path(figure_dir).expanduser()
    else:
        try:
            cfg = active_config()
            resolved = cfg.path("outputs.figures", create_parent=True)
        except Exception:
            return None
        if resolved is None:
            return None
        resolved = Path(resolved)
    path = Path(resolved)
    if figure_subdir is not None:
        path = path / Path(figure_subdir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def notebook_dashboard_launch_commands(
    config_path: str | Path | NotebookRunContext | None = None,
    *,
    metrics_port: int | None = None,
    qc_port: int | None = None,
    launch_metrics_dashboard: bool | None = None,
    launch_qc_dashboard: bool | None = None,
    auto_port: bool | None = None,
    proxy_mode: bool | None = None,
    metrics_row_limit: int | str | None = None,
    metrics_summary_display_rows: int | str | None = None,
    metrics_download_rows: int | str | None = None,
    run_scenario: str | None = None,
) -> NotebookDashboardCommands:
    """Return config-backed dashboard launch settings for notebooks.

    Parameters
    ----------
    config_path
        Config file or ``NotebookRunContext`` passed to dashboard launch
        helpers. When omitted, the active config path or ``SVTK_CONFIG`` is
        used when available.
    metrics_port, qc_port
        Optional dashboard ports. Defaults come from
        ``SVTK_METRICS_DASHBOARD_PORT`` and ``SVTK_QC_DASHBOARD_PORT``.
    launch_metrics_dashboard, launch_qc_dashboard
        Optional launch flags. Defaults come from
        ``SVTK_LAUNCH_METRICS_DASHBOARD`` and ``SVTK_LAUNCH_QC_DASHBOARD``.
    auto_port
        Whether to include ``--auto-port``. The notebook default is ``True`` so
        a stale dashboard does not make the cell fail.
    proxy_mode
        Whether to include ``--proxy-mode`` for reverse-proxy notebook
        sessions. Defaults to ``SVTK_DASHBOARD_PROXY_MODE``.
    metrics_row_limit, metrics_summary_display_rows, metrics_download_rows
        Optional metrics-dashboard runtime limits. When omitted, environment
        defaults are read from ``SVTK_METRICS_DASHBOARD_ROW_LIMIT``,
        ``SVTK_METRICS_DASHBOARD_SUMMARY_DISPLAY_ROWS`` or
        ``SVTK_DASHBOARD_DISPLAY_ROWS``, and
        ``SVTK_METRICS_DASHBOARD_DOWNLOAD_ROWS`` or
        ``SVTK_DASHBOARD_DOWNLOAD_ROWS``.
    run_scenario
        Optional run scenario forwarded to dashboard commands.

    Returns
    -------
    NotebookDashboardCommands
        Resolved package-launch settings plus terminal command fallbacks for
        notebook users who prefer to start long-lived dashboard servers outside
        the notebook kernel.
    """

    context_run_scenario = getattr(config_path, "run_scenario", None)
    resolved_run_scenario = run_scenario if run_scenario is not None else context_run_scenario
    resolved_config_path = _resolve_dashboard_config_path(config_path)
    resolved_metrics_port = int(
        metrics_port if metrics_port is not None else _env_int("SVTK_METRICS_DASHBOARD_PORT", default=8501)
    )
    resolved_qc_port = int(
        qc_port if qc_port is not None else _env_int("SVTK_QC_DASHBOARD_PORT", default=8502)
    )
    resolved_launch_metrics = (
        _env_bool("SVTK_LAUNCH_METRICS_DASHBOARD", default=False)
        if launch_metrics_dashboard is None
        else bool(launch_metrics_dashboard)
    )
    resolved_launch_qc = (
        _env_bool("SVTK_LAUNCH_QC_DASHBOARD", default=False)
        if launch_qc_dashboard is None
        else bool(launch_qc_dashboard)
    )
    resolved_auto_port = _env_bool("SVTK_DASHBOARD_AUTO_PORT", default=True) if auto_port is None else bool(auto_port)
    resolved_proxy_mode = _env_bool("SVTK_DASHBOARD_PROXY_MODE", default=False) if proxy_mode is None else bool(proxy_mode)
    resolved_metrics_row_limit = (
        _env_dashboard_limit_first(("SVTK_METRICS_DASHBOARD_ROW_LIMIT",), default=None)
        if metrics_row_limit is None
        else metrics_row_limit
    )
    resolved_metrics_summary_display_rows = (
        _env_dashboard_limit_first(
            ("SVTK_METRICS_DASHBOARD_SUMMARY_DISPLAY_ROWS", "SVTK_DASHBOARD_DISPLAY_ROWS"),
            default=None,
        )
        if metrics_summary_display_rows is None
        else metrics_summary_display_rows
    )
    resolved_metrics_download_rows = (
        _env_dashboard_limit_first(
            ("SVTK_METRICS_DASHBOARD_DOWNLOAD_ROWS", "SVTK_DASHBOARD_DOWNLOAD_ROWS"),
            default=None,
        )
        if metrics_download_rows is None
        else metrics_download_rows
    )

    def command(kind: str, port: int) -> str:
        parts = ["svtk", "dashboard", kind, "--config", str(resolved_config_path), "--port", str(port)]
        if resolved_run_scenario:
            parts.extend(["--run-scenario", str(resolved_run_scenario)])
        if resolved_auto_port:
            parts.append("--auto-port")
        if resolved_proxy_mode:
            parts.append("--proxy-mode")
        if kind == "metrics":
            if resolved_metrics_row_limit is not None:
                parts.extend(["--row-limit", str(resolved_metrics_row_limit)])
            if resolved_metrics_summary_display_rows is not None:
                parts.extend(["--summary-display-rows", str(resolved_metrics_summary_display_rows)])
            if resolved_metrics_download_rows is not None:
                parts.extend(["--download-rows", str(resolved_metrics_download_rows)])
        return shlex.join(parts)

    return NotebookDashboardCommands(
        metrics_command=command("metrics", resolved_metrics_port),
        qc_command=command("qc", resolved_qc_port),
        metrics_port=resolved_metrics_port,
        qc_port=resolved_qc_port,
        launch_metrics_dashboard=resolved_launch_metrics,
        launch_qc_dashboard=resolved_launch_qc,
        auto_port=resolved_auto_port,
        proxy_mode=resolved_proxy_mode,
        config_path=resolved_config_path,
        metrics_row_limit=resolved_metrics_row_limit,
        metrics_summary_display_rows=resolved_metrics_summary_display_rows,
        metrics_download_rows=resolved_metrics_download_rows,
        run_scenario=resolved_run_scenario,
    )


def write_notebook_python_slurm_script(
    context: NotebookRunContext,
    script_name: str,
    python_body: str,
    *,
    job_name: str,
    walltime: str = "24:00:00",
    memory: str = "32G",
    cpus: int = 1,
    section: str | None = "compute.slurm",
) -> Path:
    """Write an inline-Python SLURM script for a workflow notebook.

    The job inherits Python command and environment setup from the active config
    and only overrides resources supplied by the notebook cell.
    """

    settings = slurm_settings_with_overrides(
        context.cfg,
        section=section,
        job_name=job_name,
        walltime=walltime,
        memory=memory,
        cpus_per_task=cpus,
        working_directory=context.repo_root,
        log_dir=context.logs_dir,
    )
    return write_inline_python_slurm_script(
        context.slurm_dir / script_name,
        python_body,
        settings,
    )


def submit_notebook_slurm_script(
    context: NotebookRunContext,
    script_path: str | Path,
    *,
    section: str | None = "compute.slurm",
) -> SlurmSubmission | None:
    """Submit or print one notebook-generated SLURM script."""

    settings = slurm_settings_from_config(context.cfg, section=section)
    return submit_or_print_slurm_script(
        script_path,
        settings=settings,
        submit=context.submit_slurm,
    )


def run_or_submit_notebook_cli_command(
    context: NotebookRunContext,
    command: list[str] | tuple[str, ...],
    *,
    script_name: str,
    job_name: str,
    walltime: str = "12:00:00",
    memory: str = "32G",
    cpus: int = 1,
    run_local: bool | None = None,
    section: str | None = "compute.slurm",
) -> SlurmSubmission | None:
    """Run a Spatial-VTK CLI command locally or wrap it in a SLURM script.

    Deprecated compatibility helper for older notebooks. New notebooks should
    use :func:`run_notebook_step_if_needed` with an importable package function
    so workflow work stays on the public Python API surface. When running
    locally, the command is dispatched through
    :func:`spatial_vtk.cli.main` so callers do not depend on a shell ``svtk``
    executable. When not running locally, an inline-Python SLURM script is
    written and then submitted or printed according to ``context.submit_slurm``.
    """

    warnings.warn(
        "run_or_submit_notebook_cli_command is deprecated for notebooks; use "
        "run_notebook_step_if_needed with an importable package function instead.",
        DeprecationWarning,
        stacklevel=2,
    )
    cmd = [str(part) for part in command]
    print(shlex.join(cmd))
    should_run_local = context.run_local if run_local is None else bool(run_local)
    cli_args = _spatial_vtk_cli_args(cmd)
    if should_run_local:
        return_code = _run_spatial_vtk_cli(cli_args)
        if int(return_code or 0) != 0:
            raise RuntimeError(f"Spatial-VTK CLI command failed with return code {return_code}: {shlex.join(cmd)}")
        return None
    script = write_notebook_python_slurm_script(
        context,
        script_name,
        f"""
        from spatial_vtk.cli import main
        raise SystemExit(main({cli_args!r}))
        """,
        job_name=job_name,
        walltime=walltime,
        memory=memory,
        cpus=cpus,
        section=section,
    )
    return submit_notebook_slurm_script(context, script, section=section)


def run_or_submit_notebook_function(
    context: NotebookRunContext,
    function: str | Callable[..., Any],
    *,
    args: list[Any] | tuple[Any, ...] = (),
    kwargs: dict[str, Any] | None = None,
    script_name: str,
    job_name: str,
    walltime: str = "12:00:00",
    memory: str = "32G",
    cpus: int = 1,
    run_local: bool | None = None,
    section: str | None = "compute.slurm",
) -> Any | SlurmSubmission | None:
    """Run an importable package function locally or through Slurm.

    This execution primitive is used by :func:`run_notebook_step_if_needed`.
    New notebooks should usually call that readiness-aware wrapper so each
    heavy step displays its status table, skips current outputs, and then calls
    the package function only when work is needed. Use this helper directly
    only when a caller has already handled readiness and skip logic. Local
    execution calls the Python function directly. Slurm execution writes a
    small worker script that imports the same function and calls it with
    JSON-serializable arguments.

    Parameters
    ----------
    context
        Active notebook run context.
    function
        Top-level package callable, or an import path such as
        ``"spatial_vtk.io.preprocess_waveforms_from_config"`` for compatibility.
        New notebooks should pass the callable itself so cells stay tied to the
        public Python API rather than string paths.
    args, kwargs
        JSON-serializable arguments passed to ``function``.
    script_name, job_name, walltime, memory, cpus, run_local, section
        Slurm/local execution controls matching the notebook Slurm helpers.

    Returns
    -------
    object or SlurmSubmission or None
        Function result when run locally, Slurm submission record when
        submitted, or ``None`` when a script is only printed.
    """

    function_path = _notebook_function_import_path(function)
    payload_args = _notebook_json_payload(list(args))
    payload_kwargs = _notebook_json_payload(dict(kwargs or {}))
    print(_notebook_function_display(function_path, payload_args, payload_kwargs))
    should_run_local = context.run_local if run_local is None else bool(run_local)
    if should_run_local:
        resolved = _resolve_notebook_function(function)
        result = resolved(*payload_args, **payload_kwargs)
        _print_notebook_function_result(result)
        return result
    script = write_notebook_python_slurm_script(
        context,
        script_name,
        f"""
        from spatial_vtk.config.notebook import _run_notebook_function_worker
        raise SystemExit(_run_notebook_function_worker({function_path!r}, {json.dumps(payload_args)!r}, {json.dumps(payload_kwargs)!r}))
        """,
        job_name=job_name,
        walltime=walltime,
        memory=memory,
        cpus=cpus,
        section=section,
    )
    return submit_notebook_slurm_script(context, script, section=section)


def run_notebook_step_if_needed(
    context: NotebookRunContext,
    readiness: Any,
    function: str | Callable[..., Any],
    *,
    args: list[Any] | tuple[Any, ...] = (),
    kwargs: dict[str, Any] | None = None,
    script_name: str,
    job_name: str,
    walltime: str = "12:00:00",
    memory: str = "32G",
    cpus: int = 1,
    run_local: bool | None = None,
    section: str | None = "compute.slurm",
    display_fn: Callable[[Any], Any] | None = None,
) -> Any | SlurmSubmission | None:
    """Display readiness status and run a package workflow step when needed.

    Large-run notebooks frequently need the same pattern: show a readiness
    table, submit or run a package helper when outputs are missing/stale, and
    otherwise print the skip message while still showing the status table. This
    helper keeps that control flow in the package while preserving explicit
    function names and resource settings in notebook cells.

    Parameters
    ----------
    context
        Active notebook run context.
    readiness
        Object with ``should_run``, ``message``, and ``status_frame()``
        attributes, such as ``OutputReadiness`` or dashboard readiness objects.
    function
        Top-level package callable, or a compatibility import path passed to
        :func:`run_or_submit_notebook_function` when
        ``readiness.should_run`` is true.
    args, kwargs
        Positional and keyword arguments passed to ``function``.
    script_name, job_name, walltime, memory, cpus, run_local, section
        Passed through to :func:`run_or_submit_notebook_function` when
        ``readiness.should_run`` is true.
    display_fn
        Optional display function used for status frames. When omitted,
        ``IPython.display.display`` is used if available, otherwise the status
        frame is printed.

    Returns
    -------
    object or SlurmSubmission or None
        The underlying run/submission result when work runs, otherwise ``None``.
    """

    _display_notebook_readiness_status(readiness, display_fn=display_fn)
    message = getattr(readiness, "message", None)
    if bool(getattr(readiness, "should_run", False)):
        if message:
            print(f"Running notebook step: {message}")
        return run_or_submit_notebook_function(
            context,
            function,
            args=args,
            kwargs=kwargs,
            script_name=script_name,
            job_name=job_name,
            walltime=walltime,
            memory=memory,
            cpus=cpus,
            run_local=run_local,
            section=section,
        )
    if message:
        print(message)
    return None


def notebook_step_result(readiness: Any, **values: Any) -> dict[str, Any]:
    """Return a compact JSON-friendly notebook result for a skipped step.

    Standard workflow result objects use this helper internally for skipped
    ``run_*_step_if_needed()`` payloads. Custom workflow cells can call it
    directly when they already own the readiness object and fallback values.
    Keeping the fallback status in package code avoids notebook-local
    ``{"path": str(...), "reused": ...}`` dictionaries with generic keys.

    Parameters
    ----------
    readiness
        Object with ``should_run``, ``reason``, and ``message`` attributes,
        such as ``OutputReadiness``.
    **values
        Additional named values to include in the returned result. ``Path``
        values are converted to strings so the result can be printed in
        notebooks or Slurm logs.

    Returns
    -------
    dict
        JSON-friendly status payload containing ``reused``, ``reason``,
        ``message``, and any supplied values.
    """

    result: dict[str, Any] = {
        "reused": not bool(getattr(readiness, "should_run", False)),
        "reason": str(getattr(readiness, "reason", "")),
        "message": str(getattr(readiness, "message", "")),
    }
    for key, value in values.items():
        result[key] = _notebook_json_payload(value)
    return result


def notebook_step_result_frame(result: Any, *, label: str | None = None) -> Any:
    """Return one displayable dataframe for a notebook step result.

    Parameters
    ----------
    result
        Object returned by a notebook workflow gate. Payloads from
        :func:`notebook_step_result`, ``SlurmSubmission`` objects, objects with
        ``status_frame()`` or ``summary_frame()``, and arbitrary values are
        supported.
    label
        Optional step label stored in the returned frame.

    Returns
    -------
    pandas.DataFrame
        Compact display table suitable for notebook cells.
    """

    import pandas as pd

    if hasattr(result, "status_frame"):
        frame = result.status_frame()
        if label is not None and "step" not in frame.columns:
            frame.insert(0, "step", label)
        return frame
    if hasattr(result, "summary_frame"):
        frame = result.summary_frame()
        if label is not None and "step" not in frame.columns:
            frame.insert(0, "step", label)
        return frame
    if isinstance(result, SlurmSubmission):
        row = {
            "status": "submitted" if result.returncode == 0 else "submission_failed",
            "job_id": result.job_id,
            "script_path": str(result.script_path),
            "returncode": result.returncode,
            "stdout": result.stdout.strip(),
            "stderr": result.stderr.strip(),
        }
    elif isinstance(result, dict):
        row = dict(result)
        if "status" not in row:
            row["status"] = "reused" if row.get("reused") else "result"
    elif result is None:
        row = {"status": "no_result", "message": ""}
    else:
        row = {"status": "result", "result": str(result)}
    if label is not None:
        row = {"step": label, **row}
    return pd.DataFrame([row])


def display_notebook_step_result(
    result: Any,
    *,
    label: str | None = None,
    display: Callable[[Any], Any] | None = None,
) -> Any:
    """Display and return one compact notebook step-result frame.

    This keeps public notebooks from printing raw dictionaries or Slurm
    dataclass representations after package-owned run/skip gates. When
    ``display`` is omitted, IPython display is used when available; otherwise
    the frame is printed as text.
    """

    from spatial_vtk.config.labels import display_table

    frame = display_table(notebook_step_result_frame(result, label=label))
    display_fn = display
    if display_fn is None:
        try:
            from IPython.display import display as ipython_display

            display_fn = ipython_display
        except Exception:
            display_fn = None
    if display_fn is not None:
        display_fn(frame)
    else:
        print(frame.to_string(index=False))
    return frame


def _display_notebook_readiness_status(readiness: Any, *, display_fn: Callable[[Any], Any] | None = None) -> None:
    """Display one readiness status frame in notebooks or plain Python."""

    status_frame = readiness.status_frame() if hasattr(readiness, "status_frame") else readiness
    display = display_fn
    if display is None:
        try:
            from IPython.display import display as ipython_display

            display = ipython_display
        except Exception:
            display = None
    if display is not None:
        display(status_frame)
    elif hasattr(status_frame, "to_string"):
        print(status_frame.to_string(index=False))
    else:
        print(status_frame)


def _run_notebook_function_worker(function_path: str, args_json: str, kwargs_json: str) -> int:
    """Run one notebook function payload from a generated Slurm worker."""

    function = _resolve_notebook_function(function_path)
    args = json.loads(args_json)
    kwargs = json.loads(kwargs_json)
    result = function(*args, **kwargs)
    _print_notebook_function_result(result)
    return 0


def _spatial_vtk_cli_args(command: list[str]) -> list[str]:
    """Return arguments suitable for ``spatial_vtk.cli.main``."""

    if not command:
        raise ValueError("CLI command cannot be empty.")
    executable = Path(command[0]).name
    args = command[1:] if executable == "svtk" else command
    if not args:
        raise ValueError("Spatial-VTK CLI command must include a subcommand, for example: svtk qc summaries.")
    if args[0] == "--version":
        return args
    commands = {"config", "io", "qc", "metrics", "spatial", "plot", "map", "visualize", "dashboard", "call"}
    if args[0] not in commands:
        displayed = shlex.join(command)
        raise ValueError(
            "Notebook CLI helpers only run Spatial-VTK CLI commands. "
            f"Pass a command beginning with 'svtk' or a Spatial-VTK subcommand; got: {displayed}"
        )
    return args


def _run_spatial_vtk_cli(args: list[str]) -> int:
    """Run ``spatial_vtk.cli.main`` for a notebook helper."""

    from spatial_vtk.cli import main

    return int(main(args) or 0)


def _notebook_function_import_path(function: str | Callable[..., Any]) -> str:
    """Return an import path for a notebook workflow function."""

    if isinstance(function, str):
        if "." not in function:
            raise ValueError(f"Notebook function must be an import path, got {function!r}.")
        return function
    module = getattr(function, "__module__", "")
    qualname = getattr(function, "__qualname__", "")
    if not module or not qualname or "<locals>" in qualname:
        raise ValueError("Notebook function must be a top-level importable callable.")
    return f"{module}.{qualname}"


def _resolve_notebook_function(function: str | Callable[..., Any]) -> Callable[..., Any]:
    """Resolve one importable notebook workflow function."""

    if callable(function) and not isinstance(function, str):
        return function
    path = _notebook_function_import_path(str(function))
    module_name, _, attr_path = path.rpartition(".")
    if not module_name or not attr_path:
        raise ValueError(f"Notebook function must be a fully qualified import path, got {path!r}.")
    value: Any = importlib.import_module(module_name)
    for part in attr_path.split("."):
        value = getattr(value, part)
    if not callable(value):
        raise TypeError(f"Notebook function import path is not callable: {path}")
    return value


def _notebook_json_payload(value: Any) -> Any:
    """Return a JSON-compatible payload, normalizing Paths to strings."""

    def default(item: Any) -> Any:
        if isinstance(item, Path):
            return str(item)
        raise TypeError(f"Object of type {type(item).__name__} is not JSON serializable.")

    return json.loads(json.dumps(value, default=default))


def _notebook_function_display(function_path: str, args: list[Any], kwargs: dict[str, Any]) -> str:
    """Return one concise notebook task display line."""

    if kwargs:
        return f"{function_path}(**{json.dumps(kwargs, sort_keys=True)})"
    if args:
        return f"{function_path}(*{json.dumps(args)})"
    return f"{function_path}()"


def _print_notebook_function_result(result: Any) -> None:
    """Print a compact, stable result summary for notebook/Slurm output."""

    if result is None:
        return
    try:
        print(json.dumps(result, indent=2, sort_keys=True, default=str))
    except TypeError:
        print(repr(result))


def notebook_timing_enabled(config: SpatialVTKConfig | None = None, *, default: bool = True) -> bool:
    """Return whether notebook cell timing should be printed.

    Parameters
    ----------
    config
        Optional config object. When omitted, the active config is used if one
        is available.
    default
        Value returned when no config or setting is available.

    Returns
    -------
    bool
        ``True`` when timing output should be displayed.
    """

    cfg = config
    if cfg is None:
        try:
            cfg = active_config()
        except Exception:
            return bool(default)
    value = cfg.section("notebooks.show_cell_timing", default)
    return _as_bool(value, default=default)


def format_run_time(seconds: float) -> str:
    """Format elapsed wall-clock seconds as a compact run-time label.

    Parameters
    ----------
    seconds
        Elapsed wall-clock seconds.

    Returns
    -------
    str
        Text such as ``"Run time: 19.2 ms"``.
    """

    seconds = max(float(seconds), 0.0)
    if seconds < 1.0:
        return f"Run time: {seconds * 1000.0:.1f} ms"
    if seconds < 60.0:
        return f"Run time: {seconds:.2f} s"
    minutes, remainder = divmod(seconds, 60.0)
    if minutes < 60.0:
        return f"Run time: {int(minutes)} min {remainder:.1f} s"
    hours, minutes = divmod(minutes, 60.0)
    return f"Run time: {int(hours)} hr {int(minutes)} min {remainder:.1f} s"


def print_run_time(start_time: float, *, config: SpatialVTKConfig | None = None, default: bool = True) -> None:
    """Print elapsed wall-clock time when notebook timing is enabled.

    Parameters
    ----------
    start_time
        Value returned by ``time.perf_counter()`` before work started.
    config
        Optional config object used to check ``notebooks.show_cell_timing``.
    default
        Fallback timing behavior when no config is available.

    Returns
    -------
    None
        Prints a compact run-time line when enabled.
    """

    if notebook_timing_enabled(config, default=default):
        print(format_run_time(perf_counter() - float(start_time)))


@contextmanager
def notebook_timer(*, config: SpatialVTKConfig | None = None, default: bool = True) -> Iterator[None]:
    """Context manager that prints compact notebook run time.

    Parameters
    ----------
    config
        Optional config object used to check ``notebooks.show_cell_timing``.
    default
        Fallback timing behavior when no config is available.

    Returns
    -------
    contextlib.AbstractContextManager
        Context manager for timing setup/bootstrap cells.
    """

    start_time = perf_counter()
    try:
        yield
    finally:
        print_run_time(start_time, config=config, default=default)


def register_svtk_time_magic() -> None:
    """Register the ``%%svtk_time`` IPython cell magic.

    Parameters
    ----------
    None
        The active IPython shell is discovered automatically.

    Returns
    -------
    None
        Registers the magic when IPython is available.
    """

    try:
        from IPython import get_ipython
    except Exception:
        return
    shell = get_ipython()
    if shell is None:
        return

    def svtk_time(line: str, cell: str) -> Any:
        """Run one cell and print compact wall-clock timing."""

        start_time = perf_counter()
        result = shell.run_cell(cell, store_history=False)
        if getattr(result, "error_before_exec", None) is not None or getattr(result, "error_in_exec", None) is not None:
            result.raise_error()
        print_run_time(start_time)
        return None

    shell.register_magic_function(svtk_time, magic_kind="cell", magic_name="svtk_time")


def register_svtk_cell_timer(*, config: SpatialVTKConfig | None = None, default: bool = True) -> None:
    """Register automatic compact timing for later IPython code cells.

    Parameters
    ----------
    config
        Optional config object used to check ``notebooks.show_cell_timing``.
        When omitted, the active config is checked at the end of each cell.
    default
        Fallback timing behavior when no config is available.

    Returns
    -------
    None
        Registers IPython pre/post cell hooks when IPython is available.
    """

    try:
        from IPython import get_ipython
    except Exception:
        return
    shell = get_ipython()
    if shell is None or not hasattr(shell, "events"):
        return

    existing = getattr(shell, "_spatial_vtk_cell_timer_callbacks", None)
    if existing is not None:
        for event_name, callback in existing:
            try:
                shell.events.unregister(event_name, callback)
            except Exception:
                pass

    state: dict[str, float | str] = {}

    def pre_run_cell(info: Any) -> None:
        """Store the start time for one IPython code cell."""

        raw_cell = str(getattr(info, "raw_cell", "") or "")
        if raw_cell.strip():
            state["raw_cell"] = raw_cell
            state["start_time"] = perf_counter()

    def post_run_cell(result: Any) -> None:
        """Print compact run time after a successful IPython code cell."""

        start_time = state.pop("start_time", None)
        state.pop("raw_cell", None)
        if start_time is None:
            return
        if getattr(result, "error_before_exec", None) is not None or getattr(result, "error_in_exec", None) is not None:
            return
        print_run_time(float(start_time), config=config, default=default)

    shell.events.register("pre_run_cell", pre_run_cell)
    shell.events.register("post_run_cell", post_run_cell)
    shell._spatial_vtk_cell_timer_callbacks = (
        ("pre_run_cell", pre_run_cell),
        ("post_run_cell", post_run_cell),
    )


def _as_bool(value: object, *, default: bool) -> bool:
    """Interpret common boolean config values."""

    if value is None:
        return bool(default)
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "no", "n", "off"}:
        return False
    return bool(default)


def _resolve_notebook_config_path(repo_root: Path, config_path: str | Path | None) -> Path:
    """Resolve the config path used by workflow notebooks."""

    if config_path is not None:
        return Path(config_path).expanduser().resolve()
    env_path = os.environ.get("SVTK_CONFIG")
    if env_path:
        return Path(env_path).expanduser().resolve()
    saved = get_saved_config_path()
    if saved:
        return Path(saved).expanduser().resolve()
    candidates = [
        repo_root / "runs" / "spatial_vtk_config.yaml",
        Path.cwd() / "spatial_vtk_config.yaml",
        Path.cwd() / "runs" / "spatial_vtk_config.yaml",
        repo_root / "data" / "examples" / "configuration" / "example_spatial_vtk_config.yaml",
    ]
    return next((path.resolve() for path in candidates if path.exists()), candidates[0].resolve())


def _resolve_dashboard_config_path(config_path: str | Path | NotebookRunContext | None) -> Path:
    """Resolve a config path for dashboard commands without loading tables."""

    if config_path is not None:
        context_path = getattr(config_path, "config_path", None)
        if context_path is not None:
            return Path(context_path).expanduser().resolve()
        return Path(config_path).expanduser().resolve()
    try:
        active = active_config()
        active_path = getattr(active, "config_path", None)
        if active_path:
            return Path(active_path).expanduser().resolve()
    except Exception:
        pass
    saved = get_saved_config_path()
    if saved:
        return Path(saved).expanduser().resolve()
    env_path = os.environ.get("SVTK_CONFIG")
    if env_path:
        return Path(env_path).expanduser().resolve()
    return _resolve_notebook_config_path(find_repo_root(), None)


def _env_bool(name: str, *, default: bool) -> bool:
    """Read one boolean environment variable."""

    value = os.environ.get(name)
    if value is None:
        return bool(default)
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def _env_int(name: str, *, default: int) -> int:
    """Read one integer environment variable."""

    value = os.environ.get(name)
    if value is None:
        return int(default)
    try:
        return int(value)
    except (TypeError, ValueError):
        return int(default)


def _env_bool_first(names: list[str] | tuple[str, ...], *, default: bool) -> bool:
    """Read the first set boolean environment variable from ``names``."""

    for name in names:
        if name in os.environ:
            return _env_bool(name, default=default)
    return bool(default)


def _env_optional_int_first(names: list[str] | tuple[str, ...], *, default: int | None) -> int | None:
    """Read the first set optional integer environment variable from ``names``."""

    for name in names:
        if name not in os.environ:
            continue
        value = os.environ.get(name)
        if value is None:
            continue
        text = str(value).strip().lower()
        if text in {"", "0", "all", "none", "null"}:
            return None
        try:
            return int(text)
        except ValueError:
            return default
    return default


def _env_dashboard_limit_first(names: list[str] | tuple[str, ...], *, default: int | str | None) -> int | str | None:
    """Read one dashboard runtime limit while preserving explicit unlimited tokens."""

    for name in names:
        if name not in os.environ:
            continue
        value = os.environ.get(name)
        if value is None:
            continue
        text = str(value).strip().lower()
        if text in {"", "0", "none", "null"}:
            return None
        if text in {"all", "unlimited", "full"}:
            return "all"
        try:
            parsed = int(text)
        except ValueError:
            return default
        return parsed if parsed > 0 else None
    return default


def _env_int_first(names: list[str] | tuple[str, ...], *, default: int) -> int:
    """Read the first set integer environment variable from ``names``."""

    for name in names:
        if name in os.environ:
            return _env_int(name, default=default)
    return int(default)


def _env_float_first(names: list[str] | tuple[str, ...], *, default: float) -> float:
    """Read the first set float environment variable from ``names``."""

    for name in names:
        if name not in os.environ:
            continue
        try:
            return float(os.environ.get(name, default))
        except (TypeError, ValueError):
            return float(default)
    return float(default)


def _env_text_first(names: list[str] | tuple[str, ...], *, default: str | None = None) -> str | None:
    """Read the first non-empty text environment variable from ``names``."""

    for name in names:
        if name not in os.environ:
            continue
        value = os.environ.get(name)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return default


def _env_list_first(names: list[str] | tuple[str, ...]) -> list[str] | None:
    """Read the first comma-separated list environment variable from ``names``."""

    text = _env_text_first(names)
    if text is None:
        return None
    items = [item.strip() for item in text.split(",") if item.strip()]
    return items or None


def _figure_setting_names(prefix: str, setting: str) -> list[str]:
    """Return family-specific and generic environment names for a figure setting."""

    names: list[str] = []
    if prefix:
        names.append(f"SVTK_{prefix}_FIGURE_{setting}")
    names.append(f"SVTK_FIGURE_{setting}")
    return names


def _figure_env_prefix(figure_kind: str | None) -> str:
    """Return the environment-variable prefix for one figure family."""

    if not figure_kind:
        return ""
    return str(figure_kind).strip().upper().replace("-", "_").replace(" ", "_")


__all__ = [
    "NotebookDashboardCommands",
    "NotebookFigureRenderGate",
    "NotebookFigureSettings",
    "NotebookFigureSidecarSettings",
    "NotebookRunContext",
    "display_notebook_step_result",
    "display_output_table_previews",
    "find_repo_root",
    "format_run_time",
    "notebook_dashboard_launch_commands",
    "notebook_figure_settings",
    "notebook_figure_sidecar_settings",
    "notebook_timer",
    "notebook_timing_enabled",
    "notebook_run_context",
    "notebook_step_result",
    "notebook_step_result_frame",
    "prepare_notebook_geospatial_environment",
    "print_run_time",
    "print_notebook_context",
    "register_svtk_cell_timer",
    "register_svtk_time_magic",
    "render_notebook_figure",
    "run_notebook_step_if_needed",
    "run_or_submit_notebook_function",
    "submit_notebook_slurm_script",
    "write_notebook_python_slurm_script",
]

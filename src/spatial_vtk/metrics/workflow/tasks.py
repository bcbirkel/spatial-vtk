"""Metric workflow task planning.

Purpose
-------
This module converts normalized observed/synthetic waveform inventories into
explicit metric tasks that can be executed locally, in batches, or through a
metric Slurm array job.

Usage examples
--------------
Build tasks from inventories:
  ``tasks = plan_metric_tasks(obs_inventory, syn_inventory, plan=metric_plan)``
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import dataclasses
from pathlib import Path
from typing import Any
import hashlib

import numpy as np
import pandas as pd

from spatial_vtk.config.metric_catalog import DEFAULT_METRICS_BY_GROUP, LEGACY_METRIC_ALIASES, metric_group_for, resolve_metric_names
from spatial_vtk.metrics.calculate.arrival_picks import load_arrival_pick_catalog, normalize_pick_catalog


@dataclass(frozen=True)
class MetricWorkflowTask:
    """One file-based metric calculation task.

    Parameters
    ----------
    task_id
        Stable task identifier.
    event_id, station, component, model, passband
        Calculation identity fields.
    obs_waveform_path, syn_waveform_path
        Optional observed and synthetic waveform paths.
    dt
        Sample spacing in seconds.
    period_min_s, period_max_s
        Optional passband bounds in period seconds.
    metrics
        Metric names to calculate.
    transforms
        Requested observed/synthetic transforms.
    output_mode
        ``observed``, ``synthetic``, ``residual``, ``gof``, or ``full``.
    spectral_periods_s
        Requested PSA/FAS periods.
    synthetic_max_frequency_hz
        Optional maximum valid synthetic frequency.
    waveform_lowpass_hz
        Optional project-configured lowpass cutoff applied before passband
        filtering and metric calculations.
    waveform_resample_hz
        Optional target sample rate applied before passband filtering and
        metric calculations.
    use_qc
        Whether QC lookup rows should gate side values and comparisons.

    Returns
    -------
    MetricWorkflowTask
        Immutable workflow task.
    """

    task_id: str
    event_id: str
    station: str
    component: str
    model: str = ""
    passband: str = ""
    obs_waveform_path: str = ""
    syn_waveform_path: str = ""
    dt: float = np.nan
    period_min_s: float | None = None
    period_max_s: float | None = None
    metrics: tuple[str, ...] = ("PGA",)
    transforms: tuple[str, ...] = ("log2_residual",)
    output_mode: str = "full"
    spectral_periods_s: tuple[float, ...] = ()
    synthetic_max_frequency_hz: float | None = None
    waveform_lowpass_hz: float | None = None
    waveform_resample_hz: float | None = None
    waveform_filter_order: int | None = None
    delay_method: str = "legacy"
    obs_p_pick_abs: str = ""
    obs_p_pick_rel_s: float = np.nan
    obs_p_pick_probability: float = np.nan
    obs_p_pick_provenance: str = ""
    syn_p_pick_abs: str = ""
    syn_p_pick_rel_s: float = np.nan
    syn_p_pick_probability: float = np.nan
    syn_p_pick_provenance: str = ""
    spectral_relative_amplitude_threshold: float = 0.25
    spectral_min_cycles_in_record: float = 3.0
    disable_spectral_relative_amplitude_qc: bool = False
    use_qc: bool = True

    def to_dict(self) -> dict[str, Any]:
        """Return this task as a JSON/CSV-safe dictionary.

        Parameters
        ----------
        self
            Workflow task.

        Returns
        -------
        dict[str, object]
            Serialized task payload.
        """

        payload = asdict(self)
        payload["metrics"] = ",".join(self.metrics)
        payload["transforms"] = ",".join(self.transforms)
        payload["spectral_periods_s"] = ",".join(f"{float(period):g}" for period in self.spectral_periods_s)
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "MetricWorkflowTask":
        """Build one task from a serialized dictionary.

        Parameters
        ----------
        payload
            Serialized task payload.

        Returns
        -------
        MetricWorkflowTask
            Reconstructed task.
        """

        allowed_fields = {field.name for field in dataclasses.fields(cls)}
        data = {key: value for key, value in dict(payload).items() if key in allowed_fields}
        data["metrics"] = _tuple_from_serialized(data.get("metrics"))
        data["transforms"] = _tuple_from_serialized(data.get("transforms"))
        data["spectral_periods_s"] = tuple(float(item) for item in _tuple_from_serialized(data.get("spectral_periods_s")))
        for column in (
            "dt",
            "period_min_s",
            "period_max_s",
            "synthetic_max_frequency_hz",
            "waveform_lowpass_hz",
            "waveform_resample_hz",
            "obs_p_pick_rel_s",
            "obs_p_pick_probability",
            "syn_p_pick_rel_s",
            "syn_p_pick_probability",
            "spectral_relative_amplitude_threshold",
            "spectral_min_cycles_in_record",
        ):
            data[column] = _optional_float(data.get(column))
        for column in ("obs_p_pick_abs", "obs_p_pick_provenance", "syn_p_pick_abs", "syn_p_pick_provenance"):
            data[column] = str(data.get(column) or "")
        data["waveform_filter_order"] = _optional_int(data.get("waveform_filter_order"))
        data["delay_method"] = str(data.get("delay_method") or "legacy")
        for column in ("disable_spectral_relative_amplitude_qc", "use_qc"):
            data[column] = _bool_value(data.get(column))
        return cls(**data)


def plan_metric_tasks(
    observed_inventory: pd.DataFrame | str | Path | None,
    synthetic_inventory: pd.DataFrame | str | Path | None = None,
    *,
    plan: MetricPlan,
    use_qc: bool = True,
    qc_table: pd.DataFrame | str | Path | None = None,
    require_passing_qc_pairs: bool = True,
    require_source_overlap: bool | None = None,
    source_overlap_scope: str | None = None,
    spectral_relative_amplitude_threshold: float | None = None,
    spectral_min_cycles_in_record: float | None = None,
    disable_spectral_relative_amplitude_qc: bool | None = None,
    arrival_pick_catalog: pd.DataFrame | str | Path | None = None,
) -> list[MetricWorkflowTask]:
    """Plan metric workflow tasks from observed/synthetic inventories.

    Parameters
    ----------
    observed_inventory
        Observed waveform inventory or path. Required unless
        ``plan.output_mode == "synthetic"``.
    synthetic_inventory
        Synthetic waveform inventory or path. Required for pair modes and
        synthetic-only mode.
    plan
        Resolved metric plan.
    use_qc
        Whether tasks should honor QC tables during execution.
    qc_table
        Optional side-specific metric QC table. When supplied for pair output
        modes, planning keeps only event/station/component/passband task keys
        with at least one observed/synthetic metric pair that passed QC.
    require_passing_qc_pairs
        Whether ``qc_table`` should restrict planned pair-mode tasks to keys
        with at least one retained observed/synthetic metric row.
    require_source_overlap
        Override for whether source-specific task plans should keep only
        records whose event or event/station has both observed and synthetic
        data. When omitted, ``plan.require_source_overlap`` is used.
    source_overlap_scope
        Override for overlap scope: ``"event"`` or ``"event_station"``.
    spectral_relative_amplitude_threshold
        Relative amplitude threshold copied into each task for spectral QC.
    spectral_min_cycles_in_record
        Minimum usable cycles copied into each task for spectral QC.
    disable_spectral_relative_amplitude_qc
        Whether each task should skip relative-amplitude spectral QC.
    arrival_pick_catalog
        Optional normalized arrival-pick catalog. P picks are attached to pair
        tasks so PhaseNet-based delay methods can supersede xcorr-only delay
        estimates during execution.

    Returns
    -------
    list[MetricWorkflowTask]
        Planned workflow tasks.
    """

    output_mode = str(plan.output_mode or "full").lower()
    if output_mode not in {"observed", "synthetic", "residual", "gof", "full"}:
        raise ValueError("plan.output_mode must be observed, synthetic, residual, gof, or full.")
    spectral_threshold = (
        float(plan.spectral_relative_amplitude_threshold)
        if spectral_relative_amplitude_threshold is None
        else float(spectral_relative_amplitude_threshold)
    )
    spectral_min_cycles = (
        float(plan.spectral_min_cycles_in_record)
        if spectral_min_cycles_in_record is None
        else float(spectral_min_cycles_in_record)
    )
    disable_spectral_qc = (
        bool(plan.disable_spectral_relative_amplitude_qc)
        if disable_spectral_relative_amplitude_qc is None
        else bool(disable_spectral_relative_amplitude_qc)
    )
    obs = _normalize_inventory_or_empty(observed_inventory, source="observed") if observed_inventory is not None else pd.DataFrame()
    syn = _normalize_inventory_or_empty(
        synthetic_inventory,
        source="synthetic",
        synthetic_max_frequency_hz=plan.synthetic_max_frequency_hz,
    ) if synthetic_inventory is not None else pd.DataFrame()
    overlap_required = bool(plan.require_source_overlap if require_source_overlap is None else require_source_overlap)
    overlap_scope = _normalize_source_overlap_scope(source_overlap_scope or plan.source_overlap_scope)
    if overlap_required:
        if obs.empty or syn.empty:
            raise ValueError("Observed and synthetic inventories are both required when require_source_overlap is true.")
        obs, syn = _filter_inventories_for_overlap(obs, syn, scope=overlap_scope)
    metrics = resolve_metric_names(plan.metrics, plan.metric_groups)
    passband_metrics, spectral_metrics = _split_passband_and_spectral_metrics(metrics)
    passbands = plan.passbands or ((None, None),)
    pick_lookup = _arrival_pick_lookup(arrival_pick_catalog)
    tasks: list[MetricWorkflowTask] = []

    if output_mode == "observed":
        source_rows = _filter_inventory(obs, components=plan.components, models=())
        for _, obs_row in source_rows.iterrows():
            tasks.extend(
                _tasks_for_metric_families(
                    obs_row,
                    None,
                    plan,
                    passband_metrics,
                    spectral_metrics,
                    passbands,
                    use_qc,
                    spectral_threshold,
                    spectral_min_cycles,
                    disable_spectral_qc,
                    pick_lookup,
                )
            )
        return tasks

    if output_mode == "synthetic":
        source_rows = _filter_inventory(syn, components=plan.components, models=plan.models)
        for _, syn_row in source_rows.iterrows():
            tasks.extend(
                _tasks_for_metric_families(
                    None,
                    syn_row,
                    plan,
                    passband_metrics,
                    spectral_metrics,
                    passbands,
                    use_qc,
                    spectral_threshold,
                    spectral_min_cycles,
                    disable_spectral_qc,
                    pick_lookup,
                )
            )
        return tasks

    if obs.empty or syn.empty:
        raise ValueError("Observed and synthetic inventories are both required for residual, gof, and full metric modes.")
    obs_rows = _filter_inventory(obs, components=plan.components, models=())
    syn_rows = _filter_inventory(syn, components=plan.components, models=plan.models)
    syn_index = _synthetic_index(syn_rows)
    for _, obs_row in obs_rows.iterrows():
        candidates = syn_index.get((str(obs_row["event_id"]), str(obs_row["station"]), str(obs_row["component"])), [])
        for syn_row in candidates:
            tasks.extend(
                _tasks_for_metric_families(
                    obs_row,
                    syn_row,
                    plan,
                    passband_metrics,
                    spectral_metrics,
                    passbands,
                    use_qc,
                    spectral_threshold,
                    spectral_min_cycles,
                    disable_spectral_qc,
                    pick_lookup,
                )
            )
    if use_qc and require_passing_qc_pairs and qc_table is not None:
        tasks = _filter_tasks_for_retained_qc_pairs(tasks, qc_table)
    return tasks


def tasks_to_frame(tasks: list[MetricWorkflowTask]) -> pd.DataFrame:
    """Convert tasks to a dataframe.

    Parameters
    ----------
    tasks
        Workflow tasks.

    Returns
    -------
    pandas.DataFrame
        Serialized task table.
    """

    return pd.DataFrame([task.to_dict() for task in tasks])


def tasks_from_frame(table: pd.DataFrame | str | Path) -> list[MetricWorkflowTask]:
    """Read tasks from a dataframe or path to a CSV or Parquet table.

    Parameters
    ----------
    table
        Serialized task table.

    Returns
    -------
    list[MetricWorkflowTask]
        Reconstructed tasks.
    """

    df = _read_table(table)
    return [MetricWorkflowTask.from_dict(row.dropna().to_dict()) for _, row in df.iterrows()]


def summarize_metric_tasks(
    tasks: list[MetricWorkflowTask] | pd.DataFrame | str | Path,
    *,
    seconds_per_task: float = 60.0,
    memory_gb_per_task: float = 2.0,
    cpus_per_task: int = 1,
    parallel_tasks: int | None = None,
) -> pd.DataFrame:
    """Summarize metric task count and approximate resource needs.

    Parameters
    ----------
    tasks
        Metric task list, serialized task dataframe, or task table path.
    seconds_per_task
        Approximate runtime for one task in seconds.
    memory_gb_per_task
        Approximate memory required by one task in GB.
    cpus_per_task
        CPU cores requested per task.
    parallel_tasks
        Optional number of tasks expected to run at the same time.

    Returns
    -------
    pandas.DataFrame
        Compact estimate table with human-readable values and notes.
    """

    task_summary = _metric_task_summary_stats(tasks)
    task_count = int(task_summary["task_count"])
    seconds_per_task = max(float(seconds_per_task), 0.0)
    memory_gb_per_task = max(float(memory_gb_per_task), 0.0)
    cpus_per_task = max(int(cpus_per_task), 1)
    parallel_count = max(int(parallel_tasks), 1) if parallel_tasks is not None else None
    metric_evaluations = int(task_summary["metric_evaluations"])
    serial_cpu_hours = task_count * seconds_per_task * cpus_per_task / 3600.0

    rows = [
        {
            "Estimate": "Metric tasks",
            "Value": f"{task_count:,}",
            "Notes": "One row is one event-station-component-model calculation unit; spectral rows use a blank passband.",
        },
        {
            "Estimate": "Passband metric tasks",
            "Value": f"{int(task_summary['passband_task_count']):,}",
            "Notes": "Task rows containing passband-dependent metrics such as PGA, PGV, CAV, durations, delays, or correlations.",
        },
        {
            "Estimate": "Spectral metric tasks",
            "Value": f"{int(task_summary['spectral_task_count']):,}",
            "Notes": "Task rows containing broadband spectral metrics such as PSA or FAS; these should not repeat once per waveform passband.",
        },
        {
            "Estimate": "Approximate metric evaluations",
            "Value": f"{metric_evaluations:,}",
            "Notes": "Task count multiplied by the requested metrics per task.",
        },
        {
            "Estimate": "Unique events",
            "Value": _summary_unique_count_text(task_summary["event_ids"]),
            "Notes": "",
        },
        {
            "Estimate": "Unique stations",
            "Value": _summary_unique_count_text(task_summary["stations"]),
            "Notes": "",
        },
        {
            "Estimate": "Components",
            "Value": _summary_unique_values_text(task_summary["components"]),
            "Notes": "",
        },
        {
            "Estimate": "Models",
            "Value": _summary_unique_values_text(task_summary["models"]),
            "Notes": "",
        },
        {
            "Estimate": "Passbands",
            "Value": _summary_unique_values_text(task_summary["passbands"]),
            "Notes": "Period-band labels for passband-dependent tasks, for example 1-2 sec.",
        },
        {
            "Estimate": "Spectral periods",
            # No spectral tasks means there are no periods, not that they are unknown.
            "Value": _summary_unique_values_text(task_summary["spectral_periods_s"], empty_text="none"),
            "Notes": "Oscillator periods requested by broadband spectral tasks such as PSA and FAS.",
        },
        {
            "Estimate": "Approximate CPU-hours",
            "Value": _format_hours(serial_cpu_hours),
            "Notes": f"Uses {seconds_per_task:g} seconds/task and {cpus_per_task} CPU/task.",
        },
        {
            "Estimate": "Memory per task",
            "Value": f"{memory_gb_per_task:g} GB",
            "Notes": "Planning estimate; benchmark a small batch for final allocations.",
        },
    ]
    if parallel_count is not None:
        wall_seconds = task_count * seconds_per_task / parallel_count if parallel_count else 0.0
        rows.extend(
            [
                {
                    "Estimate": f"Wall time at {parallel_count} parallel tasks",
                    "Value": _format_duration(wall_seconds),
                    "Notes": "Approximate elapsed time if every task takes the same time.",
                },
                {
                    "Estimate": f"Peak memory at {parallel_count} parallel tasks",
                    "Value": f"{memory_gb_per_task * parallel_count:g} GB",
                    "Notes": "Memory per task multiplied by concurrent tasks.",
                },
            ]
        )
    return pd.DataFrame(rows)


def _task_from_rows(
    obs_row: pd.Series | None,
    syn_row: pd.Series | None,
    plan: MetricPlan,
    metrics: tuple[str, ...],
    period_min_s: float | None,
    period_max_s: float | None,
    use_qc: bool,
    spectral_relative_amplitude_threshold: float,
    spectral_min_cycles_in_record: float,
    disable_spectral_relative_amplitude_qc: bool,
    pick_lookup: dict[tuple[str, str, str, str], dict[str, Any]] | None = None,
) -> MetricWorkflowTask:
    """Build one workflow task from observed/synthetic inventory rows."""

    row = obs_row if obs_row is not None else syn_row
    if row is None:
        raise ValueError("At least one observed or synthetic row is required.")
    dt = _resolve_dt(obs_row, syn_row)
    model = str(syn_row.get("model", "") if syn_row is not None else row.get("model", ""))
    obs_pick = _pick_payload(pick_lookup, obs_row, "observed")
    syn_pick = _pick_payload(pick_lookup, syn_row, "synthetic")
    payload = {
        "event_id": str(row["event_id"]),
        "station": str(row["station"]).upper(),
        "component": str(row["component"]).upper(),
        "model": model,
        "passband": _passband_label(period_min_s, period_max_s),
        "obs_waveform_path": str(obs_row.get("waveform_path", "")) if obs_row is not None else "",
        "syn_waveform_path": str(syn_row.get("waveform_path", "")) if syn_row is not None else "",
        "dt": dt,
        "period_min_s": period_min_s,
        "period_max_s": period_max_s,
        "metrics": metrics,
        "transforms": plan.transforms,
        "output_mode": str(plan.output_mode or "full"),
        "spectral_periods_s": plan.spectral_periods_s,
        "synthetic_max_frequency_hz": _resolve_synthetic_max_frequency(syn_row, plan.synthetic_max_frequency_hz),
        "waveform_lowpass_hz": plan.waveform_lowpass_hz,
        "waveform_resample_hz": plan.waveform_resample_hz,
        "waveform_filter_order": plan.waveform_filter_order,
        "delay_method": plan.delay_method,
        **obs_pick,
        **syn_pick,
        "spectral_relative_amplitude_threshold": float(spectral_relative_amplitude_threshold),
        "spectral_min_cycles_in_record": float(spectral_min_cycles_in_record),
        "disable_spectral_relative_amplitude_qc": bool(disable_spectral_relative_amplitude_qc),
        "use_qc": bool(use_qc),
    }
    task_id = _task_id(payload)
    return MetricWorkflowTask(task_id=task_id, **payload)


def _tasks_for_metric_families(
    obs_row: pd.Series | None,
    syn_row: pd.Series | None,
    plan: MetricPlan,
    passband_metrics: tuple[str, ...],
    spectral_metrics: tuple[str, ...],
    passbands: tuple[tuple[float | None, float | None], ...],
    use_qc: bool,
    spectral_relative_amplitude_threshold: float,
    spectral_min_cycles_in_record: float,
    disable_spectral_relative_amplitude_qc: bool,
    pick_lookup: dict[tuple[str, str, str, str], dict[str, Any]] | None = None,
) -> list[MetricWorkflowTask]:
    """Build passband-dependent and broadband spectral tasks."""

    tasks: list[MetricWorkflowTask] = []
    if passband_metrics:
        for period_min_s, period_max_s in passbands:
            tasks.append(
                _task_from_rows(
                    obs_row,
                    syn_row,
                    plan,
                    passband_metrics,
                    period_min_s,
                    period_max_s,
                    use_qc,
                    spectral_relative_amplitude_threshold,
                    spectral_min_cycles_in_record,
                    disable_spectral_relative_amplitude_qc,
                    pick_lookup,
                )
            )
    if spectral_metrics:
        tasks.append(
            _task_from_rows(
                obs_row,
                syn_row,
                plan,
                spectral_metrics,
                None,
                None,
                use_qc,
                spectral_relative_amplitude_threshold,
                spectral_min_cycles_in_record,
                disable_spectral_relative_amplitude_qc,
                pick_lookup,
            )
        )
    return tasks


def _split_passband_and_spectral_metrics(metrics: tuple[str, ...]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Split metrics into passband-dependent and broadband spectral metrics."""

    passband_metrics: list[str] = []
    spectral_metrics: list[str] = []
    for metric in metrics:
        if metric_group_for(metric) == "spectral":
            spectral_metrics.append(metric)
        else:
            passband_metrics.append(metric)
    return tuple(passband_metrics), tuple(spectral_metrics)


def _filter_inventory(df: pd.DataFrame, *, components: tuple[str, ...], models: tuple[str, ...]) -> pd.DataFrame:
    """Filter inventory rows by component and model."""

    out = df.copy()
    if components:
        out = out[out["component"].isin([str(component).upper() for component in components])]
    if models and "model" in out.columns:
        out = out[out["model"].isin([str(model) for model in models])]
    return out.reset_index(drop=True)


def _synthetic_index(df: pd.DataFrame) -> dict[tuple[str, str, str], list[pd.Series]]:
    """Index synthetic rows by event, station, and component."""

    lookup: dict[tuple[str, str, str], list[pd.Series]] = {}
    for _, row in df.iterrows():
        key = (str(row["event_id"]), str(row["station"]).upper(), str(row["component"]).upper())
        lookup.setdefault(key, []).append(row)
    return lookup


def _filter_inventories_for_overlap(obs: pd.DataFrame, syn: pd.DataFrame, *, scope: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Filter observed/synthetic inventories to overlapping events or rows."""

    scope_key = _normalize_source_overlap_scope(scope)
    obs_keys = _overlap_keys(obs, scope=scope_key)
    syn_keys = _overlap_keys(syn, scope=scope_key)
    keep = obs_keys & syn_keys
    return _filter_inventory_to_keys(obs, keep, scope=scope_key), _filter_inventory_to_keys(syn, keep, scope=scope_key)


def _overlap_keys(df: pd.DataFrame, *, scope: str) -> set[tuple[str, ...]]:
    """Return overlap keys for one inventory."""

    if df.empty:
        return set()
    if scope == "event":
        return {(str(value),) for value in df["event_id"].dropna().astype(str)}
    return {
        (str(row["event_id"]), str(row["station"]).upper())
        for _, row in df.loc[:, ["event_id", "station"]].drop_duplicates().iterrows()
    }


def _filter_inventory_to_keys(df: pd.DataFrame, keys: set[tuple[str, ...]], *, scope: str) -> pd.DataFrame:
    """Keep inventory rows matching overlap keys."""

    if df.empty or not keys:
        return df.iloc[0:0].copy()
    if scope == "event":
        return df.loc[df["event_id"].astype(str).map(lambda value: (value,) in keys)].reset_index(drop=True)
    normalized = df.assign(
        _event_key=df["event_id"].astype(str),
        _station_key=df["station"].astype(str).str.upper(),
    )
    mask = normalized.apply(lambda row: (row["_event_key"], row["_station_key"]) in keys, axis=1)
    return normalized.loc[mask].drop(columns=["_event_key", "_station_key"]).reset_index(drop=True)


def _filter_tasks_for_retained_qc_pairs(
    tasks: list[MetricWorkflowTask],
    qc_table: pd.DataFrame | str | Path,
) -> list[MetricWorkflowTask]:
    """Keep tasks with at least one retained observed/synthetic QC pair."""

    if not tasks:
        return tasks
    retained_keys = _retained_task_keys_from_qc_table(qc_table)
    if not retained_keys:
        return []
    return [task for task in tasks if _task_key(task) in retained_keys]


def _retained_task_keys_from_qc_table(qc_table: pd.DataFrame | str | Path) -> set[tuple[str, str, str, str]]:
    """Return task keys with at least one passing observed/synthetic metric pair."""

    required_columns = ["source", "event_id", "station", "component", "passband", "metric_group", "metric", "period_s", "qc_status"]
    retained: set[tuple[str, str, str, str]] = set()
    observed_pass_keys: set[tuple[str, str, str, str, str, str, str]] = set()
    synthetic_pass_keys: set[tuple[str, str, str, str, str, str, str]] = set()
    for chunk in _iter_table_chunks(qc_table, columns=required_columns):
        missing = [column for column in required_columns if column not in chunk.columns]
        if missing:
            raise KeyError(f"QC table is missing required columns for retained-pair planning: {missing}")
        if chunk.empty:
            continue
        work = chunk.loc[:, required_columns].copy()
        work["source"] = work["source"].astype(str).str.strip().str.lower()
        work["event_id"] = work["event_id"].astype(str).str.strip()
        work["station"] = work["station"].astype(str).str.strip().str.upper()
        work["component"] = work["component"].astype(str).str.strip().str.upper()
        work["passband"] = work["passband"].astype(str).str.strip()
        work["metric_group"] = work["metric_group"].astype(str).str.strip()
        work["metric"] = work["metric"].astype(str).str.strip()
        work["period_s"] = work["period_s"].map(_qc_period_key)
        work["qc_pass"] = work["qc_status"].astype(str).str.strip().str.lower().eq("pass")
        key_columns = ["event_id", "station", "component", "passband", "metric_group", "metric", "period_s"]
        side = work.loc[
            work["qc_pass"] & work["source"].isin(("observed", "synthetic")),
            [*key_columns, "source"],
        ].drop_duplicates()
        if side.empty:
            continue
        observed_keys = _qc_side_keys(side.loc[side["source"].eq("observed")], key_columns)
        synthetic_keys = _qc_side_keys(side.loc[side["source"].eq("synthetic")], key_columns)
        retained.update(_qc_task_keys(observed_keys & synthetic_keys))
        retained.update(_qc_task_keys(observed_keys & synthetic_pass_keys))
        retained.update(_qc_task_keys(synthetic_keys & observed_pass_keys))
        observed_pass_keys.update(observed_keys)
        synthetic_pass_keys.update(synthetic_keys)
    return retained


def _qc_side_keys(frame: pd.DataFrame, key_columns: list[str]) -> set[tuple[str, str, str, str, str, str, str]]:
    """Return normalized side keys from one QC side frame."""

    return {tuple(str(value) for value in row) for row in frame.loc[:, key_columns].itertuples(index=False, name=None)}


def _qc_task_keys(keys: set[tuple[str, str, str, str, str, str, str]]) -> set[tuple[str, str, str, str]]:
    """Collapse metric-level QC keys to metric task keys."""

    task_keys: set[tuple[str, str, str, str]] = set()
    for event_id, station, component, passband, metric_group, *_ in keys:
        task_passband = "" if str(metric_group).strip().lower() == "spectral" else passband
        task_keys.add((event_id, station, component, task_passband))
    return task_keys


def _task_key(task: MetricWorkflowTask) -> tuple[str, str, str, str]:
    """Return the QC task key for one metric task."""

    return (
        str(task.event_id).strip(),
        str(task.station).strip().upper(),
        str(task.component).strip().upper(),
        str(task.passband).strip(),
    )


def _qc_period_key(value: object) -> str:
    """Normalize period values for QC row pairing."""

    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except Exception:
        pass
    text = str(value).strip()
    if text.lower() in {"", "nan", "none", "null"}:
        return ""
    try:
        number = float(text)
    except Exception:
        return text
    return f"{number:g}"


def _iter_table_chunks(
    table: pd.DataFrame | str | Path,
    *,
    columns: list[str],
    chunksize: int = 1_000_000,
):
    """Yield selected table chunks for planning filters."""

    if isinstance(table, pd.DataFrame):
        selected = [column for column in columns if column in table.columns]
        yield table.loc[:, selected].copy()
        return
    path = Path(table).expanduser()
    if path.suffix.lower() in {".parquet", ".pq"}:
        import pyarrow.parquet as pq

        parquet = pq.ParquetFile(path)
        selected = [column for column in parquet.schema.names if column in set(columns)]
        for batch in parquet.iter_batches(batch_size=max(int(chunksize), 1), columns=selected):
            yield batch.to_pandas()
        return
    if path.suffix.lower() in {"", ".csv"}:
        wanted = set(columns)
        yield from pd.read_csv(
            path,
            chunksize=max(int(chunksize), 1),
            low_memory=False,
            usecols=lambda column: column in wanted,
        )
        return
    frame = _read_table(path)
    selected = [column for column in columns if column in frame.columns]
    yield frame.loc[:, selected].copy()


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


def _normalize_inventory_or_empty(table: pd.DataFrame | str | Path, *, source: str, synthetic_max_frequency_hz: float | None = None) -> pd.DataFrame:
    """Normalize one inventory table."""

    from spatial_vtk.io.metric_inputs import normalize_metric_waveform_inventory

    return normalize_metric_waveform_inventory(table, source=source, synthetic_max_frequency_hz=synthetic_max_frequency_hz)


def _arrival_pick_lookup(arrival_pick_catalog: pd.DataFrame | str | Path | None) -> dict[tuple[str, str, str, str], dict[str, Any]]:
    """Build a source/event/station/component lookup for P picks."""

    if arrival_pick_catalog is None:
        return {}
    picks = (
        load_arrival_pick_catalog(arrival_pick_catalog)
        if not isinstance(arrival_pick_catalog, pd.DataFrame)
        else normalize_pick_catalog(arrival_pick_catalog)
    )
    if picks.empty:
        return {}
    p_picks = picks.loc[picks["phase"].astype(str).str.upper().eq("P")].copy()
    if p_picks.empty:
        return {}
    if "source" not in p_picks.columns:
        p_picks["source"] = ""
    p_picks["probability"] = pd.to_numeric(p_picks["probability"], errors="coerce")
    p_picks = p_picks.sort_values("probability", ascending=False, na_position="last")
    lookup: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for _, row in p_picks.iterrows():
        key = (
            _source_key(row.get("source")),
            str(row.get("event_id", "")).strip(),
            str(row.get("station", "")).strip().upper(),
            str(row.get("component", "")).strip().upper(),
        )
        if key[1] == "" or key[2] == "":
            continue
        lookup.setdefault(key, row.to_dict())
    return lookup


def _pick_payload(
    pick_lookup: dict[tuple[str, str, str, str], dict[str, Any]] | None,
    row: pd.Series | None,
    source: str,
) -> dict[str, Any]:
    """Return task-field payload for one source P pick."""

    prefix = "obs" if _source_key(source) == "observed" else "syn"
    empty = {
        f"{prefix}_p_pick_abs": "",
        f"{prefix}_p_pick_rel_s": np.nan,
        f"{prefix}_p_pick_probability": np.nan,
        f"{prefix}_p_pick_provenance": "",
    }
    if not pick_lookup or row is None:
        return empty
    event_id = str(row.get("event_id", "")).strip()
    station = str(row.get("station", "")).strip().upper()
    component = str(row.get("component", "")).strip().upper()
    for key in (
        (_source_key(source), event_id, station, component),
        (_source_key(source), event_id, station, "ALL"),
        (_source_key(source), event_id, station, ""),
        ("", event_id, station, component),
        ("", event_id, station, "ALL"),
        ("", event_id, station, ""),
    ):
        pick = pick_lookup.get(key)
        if pick is not None:
            return _format_pick_payload(pick, prefix=prefix, requested_component=component)
    for source_key in (_source_key(source), ""):
        pick = _best_station_pick(pick_lookup, source_key, event_id, station)
        if pick is not None:
            return _format_pick_payload(pick, prefix=prefix, requested_component=component)
    return empty


def _format_pick_payload(pick: dict[str, Any], *, prefix: str, requested_component: str) -> dict[str, Any]:
    """Format one pick row as serialized task fields."""

    provenance = str(pick.get("method", "") or "")
    pick_component = str(pick.get("component", "") or "").strip().upper()
    if pick_component and pick_component not in {requested_component, "ALL"}:
        provenance = f"{provenance}:component:{pick_component}" if provenance else f"component:{pick_component}"
    rel_s = _optional_float(pick.get("pick_time_rel_s"))
    probability = _optional_float(pick.get("probability"))
    return {
        f"{prefix}_p_pick_abs": str(pick.get("pick_time_abs", "") or ""),
        f"{prefix}_p_pick_rel_s": rel_s if rel_s is not None else np.nan,
        f"{prefix}_p_pick_probability": probability if probability is not None else np.nan,
        f"{prefix}_p_pick_provenance": provenance,
    }


def _best_station_pick(
    pick_lookup: dict[tuple[str, str, str, str], dict[str, Any]],
    source: str,
    event_id: str,
    station: str,
) -> dict[str, Any] | None:
    """Return the highest-probability component pick for one event-station."""

    best: dict[str, Any] | None = None
    best_probability = -np.inf
    for (pick_source, pick_event, pick_station, _component), pick in pick_lookup.items():
        if pick_source != source or pick_event != event_id or pick_station != station:
            continue
        probability = _optional_float(pick.get("probability"))
        score = probability if probability is not None else -np.inf
        if best is None or score > best_probability:
            best = pick
            best_probability = score
    return best


def _source_key(value: object) -> str:
    """Normalize source labels used in pick catalogs."""

    token = str(value or "").strip().lower()
    if token in {"obs", "observed", "data"}:
        return "observed"
    if token in {"syn", "synthetic", "simulation"}:
        return "synthetic"
    return token


def _resolve_dt(obs_row: pd.Series | None, syn_row: pd.Series | None) -> float:
    """Resolve sample spacing from task inventory rows."""

    for row in (obs_row, syn_row):
        if row is None:
            continue
        dt = _optional_float(row.get("dt"))
        if dt is not None and dt > 0.0:
            return float(dt)
        sampling_rate = _optional_float(row.get("sampling_rate"))
        if sampling_rate is not None and sampling_rate > 0.0:
            return 1.0 / float(sampling_rate)
    raise ValueError("Task rows must provide dt or sampling_rate.")


def _resolve_synthetic_max_frequency(syn_row: pd.Series | None, plan_value: float | None) -> float | None:
    """Resolve synthetic maximum frequency from row or plan."""

    row_value = _optional_float(syn_row.get("synthetic_max_frequency_hz")) if syn_row is not None else None
    return row_value if row_value is not None else plan_value


def _passband_label(period_min_s: float | None, period_max_s: float | None) -> str:
    """Return a compact period passband label."""

    if period_min_s is None or period_max_s is None:
        return ""
    return f"{_period_token(period_min_s)}-{_period_token(period_max_s)} sec"


def _period_token(value: float) -> str:
    """Format one period token."""

    number = float(value)
    return str(int(number)) if number.is_integer() else f"{number:g}"


def _task_id(payload: dict[str, Any]) -> str:
    """Return a stable task ID."""

    parts = [
        payload.get("event_id", ""),
        payload.get("station", ""),
        payload.get("component", ""),
        payload.get("model", ""),
        payload.get("passband", ""),
        payload.get("output_mode", ""),
        ",".join(payload.get("metrics", ())),
    ]
    digest = hashlib.sha1("|".join(str(part) for part in parts).encode("utf-8")).hexdigest()[:12]
    return f"metric-{digest}"


def _tuple_from_serialized(value: object) -> tuple[str, ...]:
    """Convert a serialized tuple value into strings."""

    if value in (None, "", np.nan):
        return ()
    if isinstance(value, str):
        return tuple(part.strip() for part in value.split(",") if part.strip() != "")
    if isinstance(value, (list, tuple, set)):
        return tuple(str(item) for item in value if item not in (None, ""))
    return (str(value),)


def _optional_float(value: object) -> float | None:
    """Return a finite float or None."""

    try:
        out = float(value)
    except Exception:
        return None
    return out if np.isfinite(out) else None


def _optional_int(value: object) -> int | None:
    """Return a finite integer or None."""

    value_float = _optional_float(value)
    return int(value_float) if value_float is not None else None


def _bool_value(value: object) -> bool:
    """Interpret common serialized boolean values."""

    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def _read_table(table: pd.DataFrame | str | Path) -> pd.DataFrame:
    """Read a dataframe or table path."""

    if isinstance(table, pd.DataFrame):
        return table.copy()
    path = Path(table).expanduser()
    suffix = path.suffix.lower()
    if suffix in {".parquet", ".pq"}:
        return pd.read_parquet(path)
    if suffix in {"", ".csv"}:
        return pd.read_csv(path, low_memory=False)
    from spatial_vtk.io.tables import read_table as read_disk_table

    return read_disk_table(path)


def _metric_task_summary_columns() -> tuple[str, ...]:
    """Return task-table columns needed for compact planning summaries."""

    return ("event_id", "station", "component", "model", "passband", "band", "metrics", "metric", "spectral_periods_s")


def _metric_task_summary_stats(tasks: list[MetricWorkflowTask] | pd.DataFrame | str | Path) -> dict[str, Any]:
    """Aggregate metric task summary stats without full path-backed reads."""

    if isinstance(tasks, list):
        chunks = [tasks_to_frame(tasks)]
    elif isinstance(tasks, pd.DataFrame):
        chunks = [tasks]
    else:
        chunks = _iter_table_chunks(tasks, columns=list(_metric_task_summary_columns()))
    summary: dict[str, Any] = {
        "task_count": 0,
        "metric_evaluations": 0,
        "event_ids": set(),
        "stations": set(),
        "components": set(),
        "models": set(),
        "passbands": set(),
        "spectral_periods_s": set(),
        "passband_task_count": 0,
        "spectral_task_count": 0,
    }
    for chunk in chunks:
        summary["task_count"] += int(len(chunk))
        summary["metric_evaluations"] += _estimate_metric_evaluations(chunk)
        passband_count, spectral_count = _metric_task_group_counts(chunk)
        summary["passband_task_count"] += passband_count
        summary["spectral_task_count"] += spectral_count
        _update_summary_values(summary["event_ids"], chunk, "event_id")
        _update_summary_values(summary["stations"], chunk, "station")
        _update_summary_values(summary["components"], chunk, "component")
        _update_summary_values(summary["models"], chunk, "model")
        _update_passband_task_values(summary["passbands"], chunk)
        _update_spectral_period_values(summary["spectral_periods_s"], chunk)
    return summary


def _update_summary_values(values: set[str], frame: pd.DataFrame, column: str) -> None:
    """Add normalized non-empty values from one optional summary column."""

    if column not in frame.columns:
        return
    for value in frame[column].dropna():
        text = str(value).strip()
        if text:
            values.add(text)


def _estimate_metric_evaluations(task_table: pd.DataFrame) -> int:
    """Estimate the number of metric values requested by a task table."""

    if task_table.empty:
        return 0
    if "metrics" in task_table.columns:
        return int(task_table["metrics"].apply(lambda value: max(len(_tuple_from_serialized(value)), 1)).sum())
    if "metric" in task_table.columns:
        return int(task_table["metric"].notna().sum())
    return int(len(task_table))


def _metric_task_group_counts(task_table: pd.DataFrame) -> tuple[int, int]:
    """Return passband-dependent and spectral task-row counts."""

    passband_tasks = 0
    spectral_tasks = 0
    for _, row in task_table.iterrows():
        metrics = _task_metric_names(row)
        groups = {metric_group_for(metric) for metric in metrics}
        if "spectral" in groups:
            spectral_tasks += 1
        if not metrics or any(group != "spectral" for group in groups):
            passband_tasks += 1
    return passband_tasks, spectral_tasks


def _task_metric_names(row: pd.Series) -> tuple[str, ...]:
    """Return metric names from a serialized task row."""

    if "metrics" in row.index:
        metrics = _clean_metric_tokens(_tuple_from_serialized(row.get("metrics")))
        if metrics:
            return metrics
    if "metric" in row.index:
        metrics = _clean_metric_tokens((row.get("metric", ""),))
        return metrics
    return ()


def _clean_metric_tokens(values: tuple[object, ...]) -> tuple[str, ...]:
    """Return normalized metric-name tokens from loose serialized values."""

    metrics: list[str] = []
    for value in values:
        text = str(value).strip().strip("[](){}'\"")
        if text.lower() in {"", "nan", "none", "null"}:
            continue
        metrics.append(text)
    return tuple(metrics)


def _update_passband_task_values(values: set[str], frame: pd.DataFrame) -> None:
    """Add passband labels only from passband-dependent task rows."""

    if frame.empty:
        return
    passband_rows: list[object] = []
    for index, row in frame.iterrows():
        metrics = _task_metric_names(row)
        groups = {metric_group_for(metric) for metric in metrics}
        if not metrics or any(group != "spectral" for group in groups):
            passband_rows.append(index)
    if not passband_rows:
        return
    subset = frame.loc[passband_rows]
    before_passbands = len(values)
    _update_summary_values(values, subset, "passband")
    if len(values) == before_passbands:
        _update_summary_values(values, subset, "band")


def _update_spectral_period_values(values: set[str], frame: pd.DataFrame) -> None:
    """Add serialized spectral periods from a projected task frame."""

    if "spectral_periods_s" not in frame.columns:
        return
    for value in frame["spectral_periods_s"].dropna():
        for period in _tuple_from_serialized(value):
            text = str(period).strip()
            if text:
                values.add(text)


def _summary_unique_count_text(values: set[str]) -> str:
    """Return a formatted unique-count value for summary values."""

    if not values:
        return "not available"
    return f"{len(values):,}"


def _summary_unique_values_text(values: set[str], *, max_values: int = 6, empty_text: str = "not available") -> str:
    """Return compact unique values for summary values."""

    if not values:
        return empty_text
    ordered = sorted(values)
    if len(ordered) <= max_values:
        return ", ".join(ordered)
    return f"{len(ordered):,} values"


def _format_hours(hours: float) -> str:
    """Format a CPU-hour estimate."""

    if hours == 0.0:
        return "0"
    return f"{hours:.3f}" if hours < 0.1 else f"{hours:.2f}"


def _format_duration(seconds: float) -> str:
    """Format a wall-clock duration estimate."""

    if seconds < 60.0:
        return f"{seconds:.0f} sec"
    minutes = seconds / 60.0
    if minutes < 90.0:
        return f"{minutes:.1f} min"
    return f"{minutes / 60.0:.2f} hr"


__all__ = [
    "DEFAULT_METRICS_BY_GROUP",
    "LEGACY_METRIC_ALIASES",
    "MetricWorkflowTask",
    "metric_group_for",
    "plan_metric_tasks",
    "resolve_metric_names",
    "summarize_metric_tasks",
    "tasks_from_frame",
    "tasks_to_frame",
]

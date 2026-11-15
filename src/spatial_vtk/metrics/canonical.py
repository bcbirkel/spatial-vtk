"""Build model-aware canonical QC and metric tables.

The legacy metric workflow stores comparison rows, while its QC overlap table
does not identify the synthetic model.  This module provides a deliberately
separate reconciliation layer: it preserves source availability, makes the
model part of every key, and emits a deterministic rerun ledger before any
expensive processing is submitted.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


PAIR_KEY = (
    "event_id",
    "network",
    "station",
    "component",
    "model",
    "passband",
    "metric",
    "period_s",
)
SOURCE_KEY = ("event_id", "network", "station", "model", "passband")
QC_KEY = (*PAIR_KEY, "source")
REQUIRED_PICK_COLUMNS = (
    "pick_time_abs_s_obs",
    "pick_time_abs_s_syn",
    "phasenet_pick_qc_pass",
)


def read_table(path: str | Path) -> pd.DataFrame:
    """Read a parquet or CSV table."""

    candidate = Path(path).expanduser()
    return pd.read_parquet(candidate) if candidate.suffix.lower() in {".parquet", ".pq"} else pd.read_csv(candidate)


def table_fingerprint(paths: Iterable[str | Path], *, settings: dict[str, Any] | None = None) -> str:
    """Return a reproducible provenance fingerprint for inputs and settings."""

    payload: dict[str, Any] = {"inputs": [], "settings": settings or {}}
    for raw_path in paths:
        path = Path(raw_path).expanduser()
        item: dict[str, Any] = {"path": str(path)}
        if path.exists():
            stat = path.stat()
            item.update({"size": int(stat.st_size), "mtime_ns": int(stat.st_mtime_ns)})
        payload["inputs"].append(item)
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def normalize_source_manifest(source_manifest: pd.DataFrame | str | Path) -> pd.DataFrame:
    """Normalize one observed-supported event--station--model manifest.

    The manifest is intentionally at event/station/model/passband grain.  It
    is expanded to metric rows only after a metric template has been derived
    from the configured workflow output.
    """

    frame = _as_frame(source_manifest)
    required = set(SOURCE_KEY)
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"Source manifest is missing required columns: {missing}")
    out = frame.copy()
    for column in SOURCE_KEY:
        out[column] = _normal_text(out[column])
    out["model"] = _canonical_model(out["model"])
    if "observed_available" not in out.columns:
        out["observed_available"] = True
    if "synthetic_available" not in out.columns:
        out["synthetic_available"] = True
    out["observed_available"] = _as_bool(out["observed_available"])
    out["synthetic_available"] = _as_bool(out["synthetic_available"])
    out["availability_status"] = np.select(
        [out["observed_available"] & out["synthetic_available"], out["observed_available"]],
        ["paired", "observed_only"],
        default="synthetic_only",
    )
    out["source_manifest_duplicate"] = out.duplicated(list(SOURCE_KEY), keep=False)
    # Prefer the latest complete source row deterministically if a prior
    # manifest contains passband-level duplicates.
    out = out.sort_values(list(SOURCE_KEY)).drop_duplicates(list(SOURCE_KEY), keep="last").reset_index(drop=True)
    return out


def metric_template(metrics: pd.DataFrame | str | Path) -> pd.DataFrame:
    """Extract the configured component/passband/metric/period task template."""

    frame = _as_frame(metrics)
    required = {"component", "passband", "metric"}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"Metric template input is missing required columns: {missing}")
    columns = ["component", "passband", "metric"]
    if "period_s" in frame.columns:
        columns.append("period_s")
    out = frame.reindex(columns=columns).copy()
    if "period_s" not in out.columns:
        out["period_s"] = np.nan
    for column in ("component", "passband", "metric"):
        out[column] = _normal_text(out[column])
    out["_period_key"] = _period_key(out["period_s"])
    return out.drop_duplicates(["component", "passband", "metric", "_period_key"]).drop(columns="_period_key")


def expand_expected_metric_keys(
    source_manifest: pd.DataFrame | str | Path,
    template: pd.DataFrame | str | Path,
) -> pd.DataFrame:
    """Expand source availability to the exact configured metric task keys."""

    source = normalize_source_manifest(source_manifest)
    pattern = metric_template(template)
    components = sorted(pattern["component"].dropna().unique())
    source = source.assign(_join=1)
    pattern = pattern.assign(_join=1)
    expanded = source.merge(pattern, on=["passband", "_join"], how="inner", validate="many_to_many").drop(columns="_join")
    # Do not emit metrics for a component absent from the physical observed
    # source.  Synthetic availability remains model-specific.
    if "observed_components_present" in expanded.columns:
        present = expanded["observed_components_present"].fillna("").astype(str)
        horizontal = present.str.contains("E") & present.str.contains("N")
        usable = expanded["component"].eq("Z") | horizontal
        expanded = expanded.loc[usable].copy()
    if not components:
        raise ValueError("Metric template is empty.")
    return _normalize_pair_key(expanded).sort_values(list(PAIR_KEY)).reset_index(drop=True)


def build_model_aware_qc_inventory(
    source_manifest: pd.DataFrame | str | Path,
    qc_tables: Iterable[pd.DataFrame | str | Path],
) -> pd.DataFrame:
    """Return paired QC rows keyed by model and source.

    QC input rows from the new workflow must carry ``model``.  Legacy rows
    without that field are retained only as an auditable ambiguous count and
    never marked reusable for synthetic QC.
    """

    source = normalize_source_manifest(source_manifest)
    frames: list[pd.DataFrame] = []
    legacy_rows = 0
    for raw in qc_tables:
        frame = _as_frame(raw)
        if frame.empty:
            continue
        if "model" not in frame.columns:
            legacy_rows += len(frame)
            continue
        required = {"event_id", "station", "component", "passband", "metric", "source", "qc_status"}
        missing = sorted(required - set(frame.columns))
        if missing:
            raise ValueError(f"Model-aware QC input is missing required columns: {missing}")
        current = frame.copy()
        if "network" not in current.columns:
            current = current.merge(source[list(SOURCE_KEY)].drop_duplicates(), on=["event_id", "station", "model", "passband"], how="left")
        if "period_s" not in current.columns:
            current["period_s"] = np.nan
        if "qc_reason" not in current.columns:
            current["qc_reason"] = ""
        current = _normalize_pair_key(current)
        current["source"] = _normal_text(current["source"])
        frames.append(current)

    if frames:
        raw_qc = pd.concat(frames, ignore_index=True, sort=False)
        raw_qc["_period_key"] = _period_key(raw_qc["period_s"])
        pivot_key = [*PAIR_KEY[:-1], "_period_key"]
        duplicate = raw_qc.duplicated([*pivot_key, "source"], keep=False)
        if duplicate.any():
            raise ValueError(f"Model-aware QC has {int(duplicate.sum())} duplicate source keys.")
        status = raw_qc.pivot(index=pivot_key, columns="source", values="qc_status").add_prefix("").reset_index()
        reason = raw_qc.pivot(index=pivot_key, columns="source", values="qc_reason").add_prefix("").reset_index()
        status = status.rename(columns={"observed": "obs_qc_status", "synthetic": "syn_qc_status"})
        reason = reason.rename(columns={"observed": "obs_qc_reason", "synthetic": "syn_qc_reason"})
        out = status.merge(reason, on=pivot_key, how="outer", validate="one_to_one")
        out["period_s"] = pd.to_numeric(out.pop("_period_key"), errors="coerce")
    else:
        out = pd.DataFrame(columns=[*PAIR_KEY, "obs_qc_status", "syn_qc_status", "obs_qc_reason", "syn_qc_reason"])
    out["qc_provenance"] = "model_aware" if not out.empty else "missing"
    out["legacy_model_ambiguous_rows_excluded"] = int(legacy_rows)
    return out


def build_rerun_ledger(
    expected: pd.DataFrame | str | Path,
    metrics: pd.DataFrame | str | Path,
    canonical_qc: pd.DataFrame | str | Path | None = None,
    *,
    provenance_fingerprint: str = "",
) -> pd.DataFrame:
    """Classify each expected metric key for reusable or incremental work."""

    expected_frame = _normalize_pair_key(_as_frame(expected))
    metric_frame = _normalize_phasenet_columns(_normalize_pair_key(_as_frame(metrics)))
    metric_frame["_metric_present"] = True
    duplicate = metric_frame.duplicated(list(PAIR_KEY), keep=False)
    metric_frame["_metric_duplicate"] = duplicate
    metric_frame = metric_frame.sort_values(list(PAIR_KEY)).drop_duplicates(list(PAIR_KEY), keep="last")
    merged = expected_frame.merge(metric_frame, on=list(PAIR_KEY), how="left", suffixes=("", "_existing"), validate="one_to_one")
    if canonical_qc is None:
        qc = pd.DataFrame(columns=[*PAIR_KEY, "obs_qc_status", "syn_qc_status", "obs_qc_reason", "syn_qc_reason", "qc_provenance"])
    else:
        qc = _normalize_pair_key(_as_frame(canonical_qc))
    qc_columns = [column for column in [*PAIR_KEY, "obs_qc_status", "syn_qc_status", "obs_qc_reason", "syn_qc_reason", "qc_provenance"] if column in qc.columns]
    merged = merged.merge(qc[qc_columns], on=list(PAIR_KEY), how="left", suffixes=("", "_canonical"), validate="one_to_one")
    status = merged.get("availability_status", pd.Series("paired", index=merged.index)).astype(str)
    paired = status.eq("paired")
    missing_qc = paired & ~merged.get("qc_provenance", pd.Series("", index=merged.index)).eq("model_aware")
    metric_present = merged.get("_metric_present", pd.Series(False, index=merged.index)).eq(True)
    duplicate_metric = merged.get("_metric_duplicate", pd.Series(False, index=merged.index)).eq(True)
    metric_missing = paired & ~metric_present
    is_delay = merged["metric"].astype(str).isin({"traveltime_delay", "delay_corrected_cc"})
    pick_columns_present = [column for column in REQUIRED_PICK_COLUMNS if column in merged.columns]
    if pick_columns_present:
        pick_complete = merged[pick_columns_present].notna().any(axis=1)
    else:
        pick_complete = pd.Series(False, index=merged.index)
    missing_pick = paired & is_delay & ~metric_missing & ~pick_complete
    stale = duplicate_metric
    merged["rerun_state"] = np.select(
        [~paired, stale, missing_qc, metric_missing, missing_pick],
        ["unpaired", "stale", "missing_qc", "missing_metric", "missing_pick"],
        default="reusable",
    )
    merged["rerun_action"] = np.select(
        [
            merged["rerun_state"].eq("missing_qc"),
            merged["rerun_state"].eq("missing_pick"),
            merged["rerun_state"].eq("missing_metric") & is_delay,
            merged["rerun_state"].isin(["missing_metric", "stale"]),
        ],
        ["qc,picks,metrics", "picks,metrics", "picks,metrics", "metrics"],
        default="none",
    )
    merged["canonical_provenance_fingerprint"] = str(provenance_fingerprint)
    return merged.sort_values(list(PAIR_KEY)).reset_index(drop=True)


def build_canonical_metrics_table(
    expected: pd.DataFrame | str | Path,
    metrics: pd.DataFrame | str | Path,
    ledger: pd.DataFrame | str | Path,
    *,
    provenance_fingerprint: str,
) -> pd.DataFrame:
    """Create the authoritative full-outer, model-aware metrics table."""

    expected_frame = _normalize_pair_key(_as_frame(expected))
    metric_frame = _normalize_phasenet_columns(_normalize_pair_key(_as_frame(metrics)))
    duplicate = metric_frame.duplicated(list(PAIR_KEY), keep=False)
    if duplicate.any():
        raise ValueError(f"Metrics input has {int(duplicate.sum())} duplicate canonical keys.")
    ledger_frame = _normalize_pair_key(_as_frame(ledger))
    metric_columns = [column for column in metric_frame.columns if column not in expected_frame.columns or column in PAIR_KEY]
    out = expected_frame.merge(metric_frame[metric_columns], on=list(PAIR_KEY), how="left", validate="one_to_one")
    ledger_columns = [column for column in ("rerun_state", "rerun_action", "canonical_provenance_fingerprint") if column in ledger_frame.columns]
    out = out.merge(ledger_frame[[*PAIR_KEY, *ledger_columns]], on=list(PAIR_KEY), how="left", validate="one_to_one")
    out["canonical_schema_version"] = "1"
    if "canonical_provenance_fingerprint" not in out.columns:
        out["canonical_provenance_fingerprint"] = provenance_fingerprint
    else:
        out["canonical_provenance_fingerprint"] = out["canonical_provenance_fingerprint"].fillna(provenance_fingerprint)
    if "value_original_before_phasenet" not in out.columns:
        out["value_original_before_phasenet"] = np.nan
    if "metric" in out.columns:
        delay = out["metric"].astype(str).eq("traveltime_delay")
        cc = out["metric"].astype(str).eq("delay_corrected_cc")
        if "value" in out.columns and "phasenet_cycle_corrected_delay_s" in out.columns:
            original = out.loc[delay, "value"].copy()
            out.loc[delay & out["value_original_before_phasenet"].isna(), "value_original_before_phasenet"] = original
            corrected = -pd.to_numeric(out["phasenet_cycle_corrected_delay_s"], errors="coerce")
            out.loc[delay & corrected.notna(), "value"] = corrected.loc[delay & corrected.notna()]
        if "value" in out.columns and "phasenet_cycle_corrected_cc" in out.columns:
            original = out.loc[cc, "value"].copy()
            out.loc[cc & out["value_original_before_phasenet"].isna(), "value_original_before_phasenet"] = original
            corrected = pd.to_numeric(out["phasenet_cycle_corrected_cc"], errors="coerce")
            out.loc[cc & corrected.notna(), "value"] = corrected.loc[cc & corrected.notna()]
    _assert_unique(out, PAIR_KEY, "canonical metrics")
    return out.sort_values(list(PAIR_KEY)).reset_index(drop=True)


def attach_independent_pick_audits(
    canonical: pd.DataFrame,
    pick_audits: dict[str, pd.DataFrame | str | Path],
) -> pd.DataFrame:
    """Attach native observed/synthetic pick outcomes to every canonical row.

    Metric outputs commonly retain only usable picks.  The native picker
    checkpoint is the authoritative outcome record, including explicit
    no-pick and exception reasons.  This merge preserves both sources under
    distinct columns, making it impossible for a synthetic pick to silently
    inherit the observed value.
    """

    out = canonical.copy()
    audit_frames: list[pd.DataFrame] = []
    for raw_model, raw_audit in pick_audits.items():
        model = _canonical_model(pd.Series([raw_model])).iloc[0]
        audit = _as_frame(raw_audit).copy()
        required = {"event_id", "station", "source", "pick_time_abs", "pick_time_rel_s", "probability", "method"}
        missing = sorted(required - set(audit.columns))
        if missing:
            raise ValueError(f"Pick audit for {model!r} is missing required columns: {missing}")
        audit["event_id"] = _normal_text(audit["event_id"])
        audit["station"] = _normal_text(audit["station"]).str.upper()
        audit["source"] = _normal_text(audit["source"]).str.lower()
        audit = audit.loc[audit["source"].isin(("observed", "synthetic"))].copy()
        audit["model"] = model
        if "failure_reason" not in audit.columns:
            audit["failure_reason"] = ""
        key = ["event_id", "station", "model", "source"]
        duplicate = audit.duplicated(key, keep=False)
        if duplicate.any():
            raise ValueError(f"Pick audit for {model!r} has {int(duplicate.sum())} duplicate source outcomes.")
        audit_frames.append(
            audit.loc[:, [*key, "pick_time_abs", "pick_time_rel_s", "probability", "method", "failure_reason"]]
        )
    if not audit_frames:
        return out
    audit = pd.concat(audit_frames, ignore_index=True)
    fields = ("pick_time_abs", "pick_time_rel_s", "probability", "method", "failure_reason")
    pivot = audit.pivot(index=["event_id", "station", "model"], columns="source", values=list(fields))
    pivot.columns = [f"phasenet_{field}_{'obs' if source == 'observed' else 'syn'}" for field, source in pivot.columns]
    pivot = pivot.reset_index()
    out["event_id"] = _normal_text(out["event_id"])
    out["station"] = _normal_text(out["station"]).str.upper()
    out["model"] = _canonical_model(out["model"])
    out = out.merge(pivot, on=["event_id", "station", "model"], how="left", validate="many_to_one")
    obs_method = out.get("phasenet_method_obs", pd.Series("", index=out.index)).fillna("").astype(str)
    syn_method = out.get("phasenet_method_syn", pd.Series("", index=out.index)).fillna("").astype(str)
    out["phasenet_pick_audit_independent"] = obs_method.ne("") & syn_method.ne("")
    out["phasenet_pick_audit_provenance"] = "native_phasenet2018_checkpoint"
    return out


def canonical_summary(canonical: pd.DataFrame | str | Path, ledger: pd.DataFrame | str | Path) -> dict[str, Any]:
    """Return machine-readable coverage, QC, picker, and rerun counts."""

    frame = _as_frame(canonical)
    ledger_frame = _as_frame(ledger)
    result: dict[str, Any] = {
        "canonical_rows": int(len(frame)),
        "canonical_unique_keys": int(len(frame.drop_duplicates(list(PAIR_KEY)))),
        "availability": _count(frame, ["model", "passband", "availability_status"]),
        "rerun_states": _count(ledger_frame, ["model", "passband", "rerun_state"]),
    }
    if {"obs_qc_status", "syn_qc_status"}.issubset(frame.columns):
        result["qc"] = _count(frame, ["model", "passband", "obs_qc_status", "syn_qc_status"])
    pick_columns = [column for column in REQUIRED_PICK_COLUMNS if column in frame.columns]
    if pick_columns:
        result["picker"] = {column: int(frame[column].notna().sum()) for column in pick_columns}
    return result


def _as_frame(value: pd.DataFrame | str | Path) -> pd.DataFrame:
    return value.copy() if isinstance(value, pd.DataFrame) else read_table(value)


def _normal_text(series: pd.Series) -> pd.Series:
    return series.fillna("").astype(str).str.strip()


def _canonical_model(series: pd.Series) -> pd.Series:
    """Collapse physical inventory identifiers to the canonical model key."""

    out = _normal_text(series)
    compact = out.str.lower().str.replace(r"[^a-z0-9]", "", regex=True)
    return out.mask(compact.str.startswith("cvmsi"), "cvmsi").mask(compact.str.startswith("cvmh"), "cvmh")


def _period_key(series: pd.Series) -> pd.Series:
    numeric = pd.to_numeric(series, errors="coerce")
    return numeric.map(lambda value: "" if pd.isna(value) else f"{float(value):.12g}")


def _normalize_pair_key(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    for column in PAIR_KEY:
        if column not in out.columns:
            if column == "period_s":
                out[column] = np.nan
            else:
                raise ValueError(f"Table is missing canonical key column: {column}")
    for column in PAIR_KEY:
        if column != "period_s":
            out[column] = _normal_text(out[column])
    out["model"] = _canonical_model(out["model"])
    out["period_s"] = pd.to_numeric(out["period_s"], errors="coerce")
    return out


def _normalize_phasenet_columns(frame: pd.DataFrame) -> pd.DataFrame:
    """Expose one public PhaseNet column contract across legacy task schemas."""

    out = frame.copy()
    aliases = {
        "obs_p_pick_abs": "pick_time_abs_s_obs",
        "syn_p_pick_abs": "pick_time_abs_s_syn",
        "obs_p_pick_rel_s": "pick_time_rel_s_obs",
        "syn_p_pick_rel_s": "pick_time_rel_s_syn",
        "obs_p_pick_probability": "phase_score_obs",
        "syn_p_pick_probability": "phase_score_syn",
        "obs_p_pick_provenance": "pick_provenance_obs",
        "syn_p_pick_provenance": "pick_provenance_syn",
    }
    for source, target in aliases.items():
        if target not in out.columns and source in out.columns:
            out[target] = out[source]
    if {"pick_time_abs_s_obs", "pick_time_abs_s_syn"}.issubset(out.columns) and "has_obs_syn_picks" not in out.columns:
        out["has_obs_syn_picks"] = out["pick_time_abs_s_obs"].notna() & out["pick_time_abs_s_syn"].notna()
    if "phasenet_metric_value" not in out.columns and "metric" in out.columns:
        out["phasenet_metric_value"] = np.nan
        if "phasenet_cycle_corrected_delay_s" in out.columns:
            mask = out["metric"].astype(str).eq("traveltime_delay")
            out.loc[mask, "phasenet_metric_value"] = -pd.to_numeric(out.loc[mask, "phasenet_cycle_corrected_delay_s"], errors="coerce")
        if "phasenet_cycle_corrected_cc" in out.columns:
            mask = out["metric"].astype(str).eq("delay_corrected_cc")
            out.loc[mask, "phasenet_metric_value"] = pd.to_numeric(out.loc[mask, "phasenet_cycle_corrected_cc"], errors="coerce")
    if "phasenet_pick_qc_pass" not in out.columns and "has_obs_syn_picks" in out.columns:
        out["phasenet_pick_qc_pass"] = out["has_obs_syn_picks"]
    return out


def _as_bool(series: pd.Series) -> pd.Series:
    return series.fillna(False).map(lambda value: str(value).strip().lower() in {"1", "true", "t", "yes", "y"} if not isinstance(value, bool) else value)


def _assert_unique(frame: pd.DataFrame, key: Iterable[str], label: str) -> None:
    duplicate = frame.duplicated(list(key), keep=False)
    if duplicate.any():
        raise ValueError(f"{label} has {int(duplicate.sum())} duplicate keys.")


def _count(frame: pd.DataFrame, columns: list[str]) -> list[dict[str, Any]]:
    available = [column for column in columns if column in frame.columns]
    if not available:
        return []
    return frame.groupby(available, dropna=False).size().reset_index(name="rows").to_dict(orient="records")


__all__ = [
    "PAIR_KEY",
    "QC_KEY",
    "SOURCE_KEY",
    "build_canonical_metrics_table",
    "build_model_aware_qc_inventory",
    "build_rerun_ledger",
    "canonical_summary",
    "expand_expected_metric_keys",
    "metric_template",
    "normalize_source_manifest",
    "table_fingerprint",
]

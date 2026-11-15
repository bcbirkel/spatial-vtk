#!/usr/bin/env python3
"""Create authoritative model-aware QC, rerun-ledger, and metric tables.

This command is intentionally additive.  It never modifies a legacy
``metrics_final_enriched*`` or ``metrics_enriched_wdelay*`` parquet; callers
provide those files as inputs and receive versioned canonical outputs.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from spatial_vtk.metrics.canonical import (
    PAIR_KEY,
    SOURCE_KEY,
    build_canonical_metrics_table,
    build_model_aware_qc_inventory,
    build_rerun_ledger,
    canonical_summary,
    attach_independent_pick_audits,
    expand_expected_metric_keys,
    normalize_source_manifest,
    table_fingerprint,
)


CANONICAL_METRICS = "metrics_final_canonical_phasenet_cycle.parquet"
CANONICAL_QC = "qc_inventory_canonical_model_aware.parquet"
CANONICAL_SOURCE = "source_manifest_canonical_model_aware.parquet"
CANONICAL_LEDGER = "metrics_rerun_ledger.parquet"
CANONICAL_RERUN_SOURCE = "canonical_rerun_source_manifest.parquet"
CANONICAL_SUMMARY = "metrics_canonical_summary.json"
POINTER_MANIFEST = "CANONICAL_METRICS_POINTER.json"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-manifest", type=Path, required=True, help="Observed-supported physical source manifest.")
    parser.add_argument("--metrics", type=Path, nargs="+", required=True, help="Existing canonical-candidate and/or incremental final metric tables.")
    parser.add_argument(
        "--qc",
        type=Path,
        action="append",
        default=[],
        help="Model-aware QC table produced by an incremental batch; repeat for each model.",
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=None, help="Metric workflow configuration captured in provenance.")
    parser.add_argument("--legacy-table", type=Path, action="append", default=[], help="Deprecated table retained as a provenance pointer.")
    parser.add_argument(
        "--pick-audit",
        action="append",
        default=[],
        metavar="MODEL=PATH",
        help="Native picker checkpoint for one model; repeat for CVM-SI and CVM-H.",
    )
    parser.add_argument("--require-model-aware-qc", action="store_true", help="Fail rather than emit a ledger when no model-aware QC input is supplied.")
    return parser.parse_args()


def merge_metrics(paths: list[Path]) -> pd.DataFrame:
    """Merge input metric tables, letting later inputs replace exact keys."""

    frames = [pd.read_parquet(path) if path.suffix.lower() in {".parquet", ".pq"} else pd.read_csv(path) for path in paths]
    frame = pd.concat(frames, ignore_index=True, sort=False)
    missing = [column for column in PAIR_KEY if column not in frame.columns]
    if missing:
        raise ValueError(f"Metrics input is missing canonical keys: {missing}")
    # Incremental outputs are intentionally passed last, so they supersede
    # any stale legacy row without replacing unrelated event rows.
    period = pd.to_numeric(frame["period_s"], errors="coerce")
    frame["_period_key"] = period.map(lambda value: "" if pd.isna(value) else f"{float(value):.12g}")
    key = [*PAIR_KEY[:-1], "_period_key"]
    frame = frame.drop_duplicates(key, keep="last").drop(columns="_period_key")
    return frame


def parse_pick_audits(values: list[str]) -> dict[str, Path]:
    """Parse repeatable ``MODEL=PATH`` picker-audit arguments."""

    audits: dict[str, Path] = {}
    for value in values:
        if "=" not in value:
            raise ValueError(f"--pick-audit must use MODEL=PATH, got {value!r}")
        model, raw_path = value.split("=", 1)
        model = model.strip().lower()
        if not model or not raw_path.strip():
            raise ValueError(f"--pick-audit must use MODEL=PATH, got {value!r}")
        if model in audits:
            raise ValueError(f"Duplicate --pick-audit model {model!r}")
        audits[model] = Path(raw_path).expanduser()
    return audits


def main() -> int:
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    pick_audits = parse_pick_audits(args.pick_audit)
    source = normalize_source_manifest(args.source_manifest)
    metrics = merge_metrics(args.metrics)
    expected = expand_expected_metric_keys(source, metrics)
    qc = build_model_aware_qc_inventory(source, args.qc)
    if args.require_model_aware_qc and qc.empty:
        raise RuntimeError("No model-aware QC rows were supplied; refusing to mark legacy QC reusable.")
    provenance_inputs = [args.source_manifest, *args.metrics, *args.qc, *pick_audits.values()]
    if args.config is not None:
        provenance_inputs.append(args.config)
    fingerprint = table_fingerprint(
        provenance_inputs,
        settings={"canonical_schema_version": 1, "pair_key": list(PAIR_KEY), "qc_model_aware": bool(args.qc)},
    )
    ledger = build_rerun_ledger(expected, metrics, qc, provenance_fingerprint=fingerprint)
    canonical = build_canonical_metrics_table(expected, metrics, ledger, provenance_fingerprint=fingerprint)
    canonical = attach_independent_pick_audits(canonical, pick_audits)
    rerun = ledger.loc[
        ledger["availability_status"].eq("paired") & ledger["rerun_action"].ne("none"),
        [*SOURCE_KEY, "rerun_state", "rerun_action"],
    ].copy()
    if rerun.empty:
        rerun_source = source.iloc[:0].copy()
        rerun_source["rerun_actions"] = ""
        rerun_source["rerun_states"] = ""
    else:
        rerun = (
            rerun.groupby(list(SOURCE_KEY), dropna=False)
            .agg(
                # ``rerun_action`` can itself contain comma-separated
                # dependencies (for example ``picks,metrics``).  Flatten the
                # tokens before aggregation so downstream batch selectors see
                # a stable action set rather than values such as
                # ``metrics,picks,metrics``.
                rerun_actions=(
                    "rerun_action",
                    lambda values: ",".join(
                        sorted(
                            {
                                token.strip()
                                for value in values
                                for token in str(value).split(",")
                                if token.strip() and token.strip() != "none"
                            }
                        )
                    ),
                ),
                rerun_states=("rerun_state", lambda value: ",".join(sorted(set(value)))),
            )
            .reset_index()
        )
        rerun_source = source.merge(rerun, on=list(SOURCE_KEY), how="inner", validate="one_to_one")

    source.to_parquet(args.output_dir / CANONICAL_SOURCE, index=False)
    qc.to_parquet(args.output_dir / CANONICAL_QC, index=False)
    ledger.to_parquet(args.output_dir / CANONICAL_LEDGER, index=False)
    rerun_source.to_parquet(args.output_dir / CANONICAL_RERUN_SOURCE, index=False)
    canonical.to_parquet(args.output_dir / CANONICAL_METRICS, index=False)
    summary = canonical_summary(canonical, ledger)
    summary.update(
        {
            "provenance_fingerprint": fingerprint,
            "source_manifest": str(args.source_manifest),
            "metrics_inputs": [str(path) for path in args.metrics],
            "model_aware_qc_inputs": [str(path) for path in args.qc],
            "canonical_metrics": str(args.output_dir / CANONICAL_METRICS),
            "canonical_rerun_source_manifest": str(args.output_dir / CANONICAL_RERUN_SOURCE),
            "native_pick_audits": {model: str(path) for model, path in pick_audits.items()},
        }
    )
    (args.output_dir / CANONICAL_SUMMARY).write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    pointer = {
        "canonical_metrics": CANONICAL_METRICS,
        "canonical_qc": CANONICAL_QC,
        "canonical_source_manifest": CANONICAL_SOURCE,
        "canonical_rerun_ledger": CANONICAL_LEDGER,
        "canonical_rerun_source_manifest": CANONICAL_RERUN_SOURCE,
        "legacy_tables_preserved": [str(path) for path in args.legacy_table],
        "native_pick_audits": {model: str(path) for model, path in pick_audits.items()},
        "provenance_fingerprint": fingerprint,
        "schema_version": 1,
    }
    (args.output_dir / POINTER_MANIFEST).write_text(json.dumps(pointer, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

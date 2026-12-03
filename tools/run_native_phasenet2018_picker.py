#!/usr/bin/env python3
"""Generate independent observed/synthetic PhaseNet-2018 pick catalogs.

This wrapper targets the installed AI4EPS ``phasenet`` package directly.  It
is intentionally independent of the unavailable historical
``python -m phasenet.predict`` CLI and writes the public Spatial-VTK arrival
catalog used by cycle-corrected metric tasks.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

try:  # run as ``python tools/<script>.py``
    from site_paths import site_path
except ImportError:  # imported as ``tools.<module>``
    from tools.site_paths import site_path


COMPONENTS = ("R", "T", "Z")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--observed-inventory", type=Path, required=True)
    parser.add_argument("--synthetic-inventory", type=Path, required=True)
    parser.add_argument("--output-catalog", type=Path, required=True)
    parser.add_argument("--checkpoint-dir", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--device", default="cuda")
    parser.add_argument(
        "--waveform-export-python",
        type=Path,
        default=site_path("miniforge3/envs/gmprocess/bin/python"),
        help="gmprocess runtime used to export picklable waveform groups to NPZ.",
    )
    parser.add_argument(
        "--waveform-export-script",
        type=Path,
        default=Path("tools/export_picker_waveform.py"),
        help="Helper script executed by --waveform-export-python.",
    )
    parser.add_argument("--sampling-rate-hz", type=float, default=100.0)
    parser.add_argument("--min-p-prob", type=float, default=0.1)
    parser.add_argument("--checkpoint-interval", type=int, default=25)
    parser.add_argument("--max-groups", type=int, default=0, help="Optional small-run limit for validation.")
    parser.add_argument("--source-manifest", type=Path, default=None, help="Optional canonical rerun source manifest used to limit event-station groups.")
    parser.add_argument("--model", default="", help="Canonical model key used with --source-manifest.")
    parser.add_argument("--required-action", default="picks", help="Only manifest rows whose rerun_actions contain this token are selected.")
    parser.add_argument(
        "--retain-all-picks",
        action="store_true",
        help="Write every detected P candidate and its probability at candidate grain.",
    )
    parser.add_argument("--overwrite", action="store_true")
    return parser.parse_args()


def read_inventory(path: Path, source: str) -> pd.DataFrame:
    frame = pd.read_parquet(path) if path.suffix.lower() in {".parquet", ".pq"} else pd.read_csv(path)
    required = {"event_id", "station", "component", "waveform_path"}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise ValueError(f"{source} inventory missing required columns: {missing}")
    out = frame.copy()
    out["source"] = source
    out["station"] = out["station"].astype(str).str.upper()
    out["component"] = out["component"].astype(str).str.upper()
    return out[out["component"].isin(COMPONENTS)].copy()


def filter_to_canonical_sources(frame: pd.DataFrame, args: argparse.Namespace) -> pd.DataFrame:
    """Limit an inventory to the exact canonical rerun groups needing picks."""

    if args.source_manifest is None:
        return frame
    if not args.model:
        raise ValueError("--model is required with --source-manifest")
    manifest = pd.read_parquet(args.source_manifest) if args.source_manifest.suffix.lower() in {".parquet", ".pq"} else pd.read_csv(args.source_manifest)
    required = {"event_id", "station", "model", "rerun_actions"}
    missing = sorted(required - set(manifest.columns))
    if missing:
        raise ValueError(f"Canonical source manifest missing columns: {missing}")
    selected = manifest[
        manifest["model"].astype(str).str.lower().eq(str(args.model).lower())
        & manifest["rerun_actions"].fillna("").astype(str).str.split(",").map(lambda values: str(args.required_action) in values)
    ][["event_id", "station"]].copy()
    selected["event_id"] = selected["event_id"].astype(str)
    selected["station"] = selected["station"].astype(str).str.upper()
    selected = selected.drop_duplicates()
    out = frame.merge(selected, on=["event_id", "station"], how="inner", validate="many_to_one")
    print(f"canonical_selected_groups={len(selected)} inventory_rows={len(out)}", flush=True)
    return out


def load_group(group: pd.DataFrame, *, args: argparse.Namespace) -> tuple[np.ndarray, float, str]:
    """Export R/T/Z in gmprocess, then load a portable input into PhaseNet."""

    first = group.iloc[0]
    key = hashlib.sha256(
        f"{first.source}|{first.event_id}|{first.station}|{first.waveform_path}|{args.sampling_rate_hz}".encode()
    ).hexdigest()
    cache_path = args.work_dir / "waveform_cache" / f"{key}.npz"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    if not cache_path.exists():
        cmd = [
            str(args.waveform_export_python),
            str(args.waveform_export_script),
            "--waveform-path", str(first.waveform_path),
            "--station", str(first.station),
            "--output", str(cache_path),
            "--starttime", str(getattr(first, "starttime", "") or ""),
            "--sampling-rate-hz", str(args.sampling_rate_hz),
        ]
        subprocess.run(cmd, check=True, text=True, capture_output=True)
    with np.load(cache_path, allow_pickle=False) as payload:
        arrays = [np.asarray(payload[component], dtype=np.float32) for component in COMPONENTS]
        dt = float(np.asarray(payload["dt"]).item())
        starttime = str(np.asarray(payload["starttime"]).item())
    count = min(array.size for array in arrays)
    waveform = np.stack([array[:count] for array in arrays], axis=0)[:, np.newaxis, :]
    return waveform, dt, starttime


def all_p_picks(scores: np.ndarray, *, event_id: str, station: str, starttime: str, dt: float, min_probability: float, device: str) -> list[dict[str, object]]:
    from phasenet.utils.inference import detect_picks

    picks = detect_picks(
        scores,
        [station],
        event_id,
        starttime,
        dt_s=dt,
        vmin=float(min_probability),
        id_key="station",
        phases=["P"],
        device=device,
    )
    return sorted(
        picks or [],
        key=lambda row: (
            -float(row.get("phase_score", float("-inf"))),
            float(row.get("phase_index", float("inf"))),
        ),
    )


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_checkpoint(rows: list[dict[str, object]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_parquet(path, index=False)


def main() -> int:
    args = parse_args()
    import torch
    from phasenet.utils.inference import load_phasenet2018_model, predict_2d
    if not args.retain_all_picks:
        from spatial_vtk.metrics.calculate.arrival_picks import write_arrival_pick_catalog

    if args.output_catalog.exists() and not args.overwrite:
        print(f"using_existing_catalog={args.output_catalog}")
        return 0
    device = str(args.device)
    if device != "cpu" and not torch.cuda.is_available():
        device = "cpu"
    if device != "cpu":
        capability = torch.cuda.get_device_capability()
        required_arch = f"sm_{capability[0]}{capability[1]}"
        supported_arches = set(torch.cuda.get_arch_list())
        if required_arch not in supported_arches:
            raise RuntimeError(
                f"Assigned GPU requires {required_arch}, but this PyTorch build supports "
                f"{sorted(supported_arches)}"
            )
    args.work_dir.mkdir(parents=True, exist_ok=True)
    checkpoint = args.work_dir / "native_phasenet2018_checkpoint.parquet"
    rows: list[dict[str, object]] = pd.read_parquet(checkpoint).to_dict("records") if checkpoint.exists() and not args.overwrite else []
    completed = {
        (str(row["event_id"]), str(row["station"]), str(row["source"]), str(row.get("model", args.model)))
        for row in rows
    }
    inventories = [
        filter_to_canonical_sources(read_inventory(args.observed_inventory, "observed"), args),
        filter_to_canonical_sources(read_inventory(args.synthetic_inventory, "synthetic"), args),
    ]
    groups = pd.concat(inventories, ignore_index=True).sort_values(["source", "event_id", "station", "component"])
    model = load_phasenet2018_model(device=device, model_dir=str(args.checkpoint_dir))
    processed = 0
    for (source, event_id, station), group in groups.groupby(["source", "event_id", "station"], sort=False):
        key = (str(event_id), str(station), str(source), str(args.model))
        if key in completed:
            continue
        try:
            waveform, dt, starttime = load_group(group, args=args)
            scores = predict_2d(model, waveform, nx_win=1, nt_win=min(6000, waveform.shape[-1]), device=device, max_batch_size=16)
            picks = all_p_picks(scores, event_id=str(event_id), station=str(station), starttime=starttime, dt=dt, min_probability=args.min_p_prob, device=device)
            if picks:
                selected = picks if args.retain_all_picks else picks[:1]
                for rank, pick in enumerate(selected, start=1):
                    rows.append({
                        "event_id": str(event_id),
                        "station": str(station),
                        "model": str(args.model),
                        "component": "ALL",
                        "phase": "P",
                        "pick_time_abs": str(pick.get("phase_time", "")),
                        "pick_time_rel_s": float(pick.get("phase_index", np.nan)) * dt,
                        "probability": float(pick.get("phase_score", np.nan)),
                        "method": "phasenet2018_native_all_candidates" if args.retain_all_picks else "phasenet2018_native",
                        "source": str(source),
                        "candidate_rank": rank,
                        "candidate_count": len(picks),
                        "is_preferred_candidate": rank == 1,
                        "minimum_probability_threshold": float(args.min_p_prob),
                    })
            else:
                # A below-threshold/absent pick is a real, auditable picker
                # outcome.  Preserve it in the checkpoint and final catalog
                # rather than silently omitting this source group; omission
                # would make a resumed run repeat the work and would blur a
                # picker failure with a missing waveform.
                rows.append(
                    {
                        "event_id": str(event_id),
                        "station": str(station),
                        "model": str(args.model),
                        "component": "ALL",
                        "phase": "P",
                        "pick_time_abs": "",
                        "pick_time_rel_s": np.nan,
                        "probability": np.nan,
                        "method": "phasenet2018_native_no_pick",
                        "failure_reason": "no_pick_above_probability_threshold",
                        "source": str(source),
                        "candidate_rank": np.nan,
                        "candidate_count": 0,
                        "is_preferred_candidate": False,
                        "minimum_probability_threshold": float(args.min_p_prob),
                    }
                )
        except Exception as exc:
            rows.append(
                {
                    "event_id": str(event_id), "station": str(station), "model": str(args.model), "component": "ALL", "phase": "P",
                    "pick_time_abs": "", "pick_time_rel_s": np.nan, "probability": np.nan,
                    "method": f"phasenet2018_native_failed:{type(exc).__name__}",
                    "failure_reason": f"exception:{type(exc).__name__}",
                    "source": str(source),
                    "candidate_rank": np.nan, "candidate_count": np.nan,
                    "is_preferred_candidate": False,
                    "minimum_probability_threshold": float(args.min_p_prob),
                }
            )
        processed += 1
        if processed % max(1, args.checkpoint_interval) == 0:
            write_checkpoint(rows, checkpoint)
            print(f"processed_groups={processed} picks_or_failures={len(rows)}", flush=True)
        if args.max_groups and processed >= args.max_groups:
            break
    write_checkpoint(rows, checkpoint)
    if args.retain_all_picks:
        write_checkpoint(rows, args.output_catalog)
        output = args.output_catalog
        manifest = {
            "product_status": "conditional_pending_review",
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "output_catalog": str(args.output_catalog.resolve()),
            "output_sha256": file_sha256(args.output_catalog),
            "model": str(args.model),
            "device_requested": str(args.device),
            "device_used": device,
            "minimum_probability_threshold": float(args.min_p_prob),
            "retains_all_detected_p_candidates": True,
            "row_grain": "event_id, station, model, source, candidate_rank; one explicit row for no-pick or failure",
            "source_manifest": str(args.source_manifest.resolve()) if args.source_manifest else None,
            "source_manifest_sha256": file_sha256(args.source_manifest) if args.source_manifest else None,
            "observed_inventory": str(args.observed_inventory.resolve()),
            "synthetic_inventory": str(args.synthetic_inventory.resolve()),
            "groups_processed_this_run": int(processed),
            "output_rows": int(len(rows)),
        }
        args.output_catalog.with_suffix(args.output_catalog.suffix + ".manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
    else:
        output = write_arrival_pick_catalog(pd.DataFrame(rows), args.output_catalog, overwrite=True)
    print(f"output_catalog={output}")
    print(f"groups_processed={processed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

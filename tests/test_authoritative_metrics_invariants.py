from pathlib import Path
from collections import Counter

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from tools.build_authoritative_metrics import (
    apply_observation_invariants,
    load_fas,
    load_observation_invariants,
)


def _row(model: str, value_obs: float, value_syn: float, *, station: str = "CI.AAA") -> dict:
    return {
        "event_id": "ci1",
        "station_key": station,
        "component": "R",
        "passband": "1-2 sec",
        "metric": "PGA",
        "model": model,
        "value_obs": value_obs,
        "value_syn": value_syn,
        "obs_qc_status": "pass",
        "obs_qc_reason": "",
        "obs_waveform_path": f"{model}.pkl",
        "comparison_qc_status": "pass",
        "residual": np.nan,
        "log2_residual": np.log2(value_obs / value_syn),
    }


def test_observed_value_prefers_cvmsi_and_records_conflict(tmp_path: Path) -> None:
    frame = pd.DataFrame([_row("cvmh", 2.0, 1.0), _row("cvmsi", 3.0, 1.5)])
    path = tmp_path / "metrics.parquet"
    frame.to_parquet(path, index=False)

    resolved, audit, fields = load_observation_invariants(path)

    assert resolved.iloc[0]["value_obs"] == 3.0
    assert resolved.iloc[0]["value_obs_source_model"] == "cvmsi"
    assert bool(resolved.iloc[0]["value_obs_cross_model_conflict"])
    assert audit["keys_with_cross_model_value_conflict"] == 1
    assert "obs_waveform_path" in fields


def test_observed_value_and_log_residual_are_shared_across_models(tmp_path: Path) -> None:
    frame = pd.DataFrame([_row("cvmh", 2.0, 1.0), _row("cvmsi", 3.0, 1.5)])
    path = tmp_path / "metrics.parquet"
    frame.to_parquet(path, index=False)
    resolved, _, fields = load_observation_invariants(path)

    table = apply_observation_invariants(pa.Table.from_pandas(frame, preserve_index=False), resolved, fields, Counter())
    output = table.to_pandas()

    assert output["value_obs"].tolist() == [3.0, 3.0]
    assert np.allclose(output["log2_residual"], [np.log2(3.0 / 1.0), np.log2(3.0 / 1.5)])
    assert output["obs_waveform_path"].tolist() == ["cvmsi.pkl", "cvmsi.pkl"]


def test_fas_is_widened_by_period_and_model(tmp_path: Path) -> None:
    periods = np.arange(1.0, 5.0 + 0.25, 0.5)
    frame = pd.DataFrame(
        {
            "event_id": "ci1",
            "station_key": "CI.AAA",
            "component": "R",
            "period_s": periods,
            "observed_fas_cm_s": periods * 2.0,
            "cvmsi_fas_cm_s": periods,
            "cvmh_fas_cm_s": periods * 0.5,
            "residual_ln_cvmsi": np.log(2.0),
            "residual_ln_cvmh": np.log(4.0),
            "component_status": "valid",
            "common_duration_s": 60.0,
        }
    )
    path = tmp_path / "fas_component_period_metrics.csv"
    frame.to_csv(path, index=False)

    wide, found_periods = load_fas(path)

    assert found_periods == periods.tolist()
    assert wide.index.names == ["event_id", "station_key", "component", "model"]
    assert wide.loc[("ci1", "CI.AAA", "R", "cvmsi"), "fas_observed_cm_s_p1p0s"] == 2.0
    assert wide.loc[("ci1", "CI.AAA", "R", "cvmsi"), "fas_synthetic_cm_s_p5p0s"] == 5.0
    assert wide.loc[("ci1", "CI.AAA", "R", "cvmh"), "fas_residual_ln_p2p5s"] == np.log(4.0)

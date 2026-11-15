from __future__ import annotations

import numpy as np
import pandas as pd

from spatial_vtk.metrics.canonical import (
    PAIR_KEY,
    build_canonical_metrics_table,
    build_model_aware_qc_inventory,
    build_rerun_ledger,
    expand_expected_metric_keys,
)


def _source_manifest() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "event_id": "ci1",
                "network": "CI",
                "station": "TEST",
                "model": "cvm-si",
                "passband": "3-5 sec",
                "observed_available": True,
                "synthetic_available": True,
            },
            {
                "event_id": "ci2",
                "network": "CI",
                "station": "TEST",
                "model": "cvm-h",
                "passband": "3-5 sec",
                "observed_available": True,
                "synthetic_available": False,
            },
        ]
    )


def _metrics() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "event_id": "ci1",
                "network": "CI",
                "station": "TEST",
                "component": "R",
                "model": "cvm-si",
                "passband": "3-5 sec",
                "metric": "PGA",
                "period_s": np.nan,
                "value": 1.0,
            },
            {
                "event_id": "ci1",
                "network": "CI",
                "station": "TEST",
                "component": "R",
                "model": "cvm-si",
                "passband": "3-5 sec",
                "metric": "delay_corrected_cc",
                "period_s": np.nan,
                "value": 0.2,
                "obs_p_pick_abs": "2020-01-01T00:00:01Z",
                "syn_p_pick_abs": "2020-01-01T00:00:01.5Z",
                "phasenet_cycle_corrected_cc": 0.8,
            },
        ]
    )


def _model_aware_qc() -> pd.DataFrame:
    rows = []
    for metric in ("PGA", "delay_corrected_cc"):
        for source in ("observed", "synthetic"):
            rows.append(
                {
                    "event_id": "ci1",
                    "network": "CI",
                    "station": "TEST",
                    "component": "R",
                    "model": "cvm-si",
                    "passband": "3-5 sec",
                    "metric": metric,
                    "period_s": np.nan,
                    "source": source,
                    "qc_status": "pass",
                    "qc_reason": "",
                }
            )
    return pd.DataFrame(rows)


def test_canonical_metrics_preserve_model_aware_full_outer_rows() -> None:
    source = _source_manifest()
    metrics = _metrics()
    expected = expand_expected_metric_keys(source, metrics)
    qc = build_model_aware_qc_inventory(source, [_model_aware_qc()])
    ledger = build_rerun_ledger(expected, metrics, qc, provenance_fingerprint="test")
    canonical = build_canonical_metrics_table(expected, metrics, ledger, provenance_fingerprint="test")

    assert not canonical.duplicated(list(PAIR_KEY)).any()
    assert set(canonical["availability_status"]) == {"paired", "observed_only"}
    cc = canonical[canonical["metric"].eq("delay_corrected_cc")].iloc[0]
    assert cc["value"] == 0.8
    assert bool(cc["has_obs_syn_picks"])
    assert canonical[canonical["availability_status"].eq("observed_only")]["rerun_state"].eq("unpaired").all()


def test_legacy_model_ambiguous_qc_never_marks_a_pair_reusable() -> None:
    source = _source_manifest().iloc[:1]
    metrics = _metrics()
    expected = expand_expected_metric_keys(source, metrics)
    legacy_qc = _model_aware_qc().drop(columns="model")
    qc = build_model_aware_qc_inventory(source, [legacy_qc])
    ledger = build_rerun_ledger(expected, metrics, qc, provenance_fingerprint="test")

    assert qc.empty
    assert ledger["rerun_state"].eq("missing_qc").all()


def test_physical_inventory_model_identifiers_match_canonical_model_keys() -> None:
    source = _source_manifest().iloc[:1]
    metrics = _metrics().assign(model="cvmsi_20260506_material_0p6x1p2_asdf")
    qc_input = _model_aware_qc().assign(model="cvmsi_20260506_material_0p6x1p2_asdf")
    expected = expand_expected_metric_keys(source, metrics)
    qc = build_model_aware_qc_inventory(source, [qc_input])
    ledger = build_rerun_ledger(expected, metrics, qc, provenance_fingerprint="test")

    assert set(qc["model"]) == {"cvmsi"}
    assert not ledger["rerun_state"].eq("missing_qc").any()

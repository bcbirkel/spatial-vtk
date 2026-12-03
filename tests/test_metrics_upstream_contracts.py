from __future__ import annotations

import builtins
import sys
from types import ModuleType, SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from spatial_vtk.config.metrics import metric_settings_summary, metrics_settings_from_config
from spatial_vtk.config.runtime import SpatialVTKConfig
from spatial_vtk.io.metric_inputs import (
    comparison_qc_passed,
    metric_qc_lookup,
    normalize_metric_qc_table,
    normalize_metric_waveform_inventory,
)
from spatial_vtk.io.plans import expected_metric_rows_from_inventory, metric_plan_from_config
from spatial_vtk.qc.build.spectral import (
    qc_fas_periods,
    spectral_relative_amplitude_mask,
    spectral_valid_period_bounds,
)
from spatial_vtk.qc.build.workflow import build_metric_qc_summary


def test_metric_config_supports_multiple_transforms_and_spectral_settings() -> None:
    config = SpatialVTKConfig.empty(
        root_dir=".",
    )
    data = {
        "metrics": {
            "metrics": ["PSA", "PGA"],
            "components": ["z", "r"],
            "passbands": [[1, 2], "2-4 sec"],
            "transforms": ["residual", "log2_residual", "anderson", "olsen_mayhew"],
            "output_mode": "full",
            "require_source_overlap": True,
            "source_overlap_scope": "event_station",
            "synthetic_max_frequency_hz": 1.0,
            "spectral": {
                "periods_s": [1.0, 2.0, 10.0],
                "relative_amplitude_threshold": 0.2,
                "min_cycles_in_record": 4,
            },
        }
    }
    config = SpatialVTKConfig(config.config_path, config.root_dir, data)

    settings = metrics_settings_from_config(config)

    assert settings.groups == ("spectral", "amplitude")
    assert settings.metrics == ("PSA", "PGA")
    assert settings.components == ("Z", "R")
    assert settings.passbands == ((1.0, 2.0), "2-4 sec")
    assert settings.transforms == ("residual", "log2_residual", "anderson_2004_gof", "olsen_mayhew_gof")
    assert settings.require_source_overlap is True
    assert settings.source_overlap_scope == "event_station"
    assert settings.synthetic_max_frequency_hz == 1.0
    assert settings.spectral.periods_s == (1.0, 2.0, 10.0)
    assert settings.spectral.relative_amplitude_threshold == 0.2
    assert settings.spectral.min_cycles_in_record == 4.0
    summary = metric_settings_summary(settings)
    assert list(summary.columns) == ["Setting", "Value"]
    assert "Spectral periods" in set(summary["Setting"])
    assert "Require source overlap" in set(summary["Setting"])
    assert "1 s, 2 s, 10 s" in set(summary["Value"])


def test_metric_config_uses_either_groups_or_metrics() -> None:
    config = SpatialVTKConfig.empty(root_dir=".")
    group_config = SpatialVTKConfig(
        config.config_path,
        config.root_dir,
        {"metrics": {"groups": ["amplitude", "cross_correlation"]}},
    )
    settings = metrics_settings_from_config(group_config)
    assert settings.groups == ("amplitude", "cross_correlation")
    assert settings.metrics == ("PGA", "PGV", "PGD", "original_cc", "delay_corrected_cc")

    all_config = SpatialVTKConfig(config.config_path, config.root_dir, {"metrics": {"metrics": ["all"]}})
    all_settings = metrics_settings_from_config(all_config)
    assert "PGA" in all_settings.metrics
    assert "delay_corrected_cc" in all_settings.metrics

    invalid_config = SpatialVTKConfig(
        config.config_path,
        config.root_dir,
        {"metrics": {"groups": ["amplitude"], "metrics": ["PGA"]}},
    )
    with pytest.raises(ValueError, match="either metrics.groups or metrics.metrics"):
        metrics_settings_from_config(invalid_config)


def test_metric_plan_keeps_requested_transform_columns_and_period_rows() -> None:
    config = SpatialVTKConfig.empty(root_dir=".")
    data = {
        "metrics": {
            "metrics": ["PSA"],
            "models": ["m1"],
            "components": ["Z"],
            "transforms": ["residual", "ln_residual", "anderson_2004_gof"],
            "spectral": {"periods_s": [1.0, 2.0]},
        }
    }
    config = SpatialVTKConfig(config.config_path, config.root_dir, data)
    plan = metric_plan_from_config(config)
    inventory = pd.DataFrame({"event_id": ["e1"], "station": ["abc"], "component": ["z"]})

    rows = expected_metric_rows_from_inventory(inventory, plan)

    assert len(rows) == 2
    assert set(rows["period_s"]) == {1.0, 2.0}
    assert rows["requested_transforms"].iloc[0] == "residual,ln_residual,anderson_2004_gof"
    for column in ("residual", "ln_residual", "anderson_2004_gof"):
        assert column in rows.columns


def test_metric_input_and_qc_tables_are_side_specific() -> None:
    raw_inventory = pd.DataFrame(
        {
            "role": ["synthetic"],
            "event": ["e1"],
            "Station": ["abc"],
            "component": ["z"],
            "model_alias": ["m1"],
            "path": ["syn.npz"],
        }
    )
    inventory = normalize_metric_waveform_inventory(raw_inventory, synthetic_max_frequency_hz=1.25)
    assert inventory.loc[0, "source"] == "synthetic"
    assert inventory.loc[0, "synthetic_max_frequency_hz"] == 1.25

    qc = normalize_metric_qc_table(
        pd.DataFrame(
            {
                "source": ["observed", "synthetic"],
                "event_id": ["e1", "e1"],
                "station": ["abc", "abc"],
                "component": ["z", "z"],
                "metric": ["PGA", "PGA"],
                "qc_status": ["pass", "fail"],
                "qc_reason": ["", "above_max_frequency"],
            }
        )
    )
    lookup = metric_qc_lookup(qc)
    obs = lookup[("observed", "e1", "ABC", "Z", "", "PGA", "")]
    syn = lookup[("synthetic", "e1", "ABC", "Z", "", "PGA", "")]
    assert not comparison_qc_passed(obs, syn)


def test_metric_qc_lookup_warns_when_parquet_predicate_pushdown_falls_back(tmp_path, monkeypatch) -> None:
    """Scoped QC parquet reads should explain slow streaming fallbacks."""

    qc_path = tmp_path / "qc_inventory.parquet"
    qc = pd.DataFrame(
        {
            "source": ["observed", "synthetic", "observed"],
            "event_id": ["e1", "e1", "e2"],
            "station": ["abc", "abc", "other"],
            "component": ["z", "z", "n"],
            "metric": ["PGA", "PGA", "PGA"],
            "qc_status": ["pass", "pass", "fail"],
        }
    )
    fake_pyarrow = ModuleType("pyarrow")
    fake_parquet = ModuleType("pyarrow.parquet")

    class _FakeBatch:
        def to_pandas(self) -> pd.DataFrame:
            return qc.copy()

    class _FakeParquetFile:
        schema = SimpleNamespace(names=list(qc.columns))

        def __init__(self, path: object) -> None:
            self.path = path

        def iter_batches(self, *, batch_size: int, columns: list[str] | None):
            yield _FakeBatch()

    def _failing_filtered_read(*args, **kwargs):
        raise RuntimeError("test predicate failure")

    fake_parquet.ParquetFile = _FakeParquetFile
    fake_parquet.read_table = _failing_filtered_read
    fake_pyarrow.parquet = fake_parquet
    # pandas 3 reaches into pyarrow (``pa.types``, ``pa.compute``) for
    # string-backed columns, so everything not faked here stays real.
    real_pyarrow = pytest.importorskip("pyarrow")
    fake_pyarrow.__getattr__ = lambda name: getattr(real_pyarrow, name)
    monkeypatch.setitem(sys.modules, "pyarrow", fake_pyarrow)
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", fake_parquet)
    tasks = [SimpleNamespace(event_id="e1", station="ABC", component="Z")]

    with pytest.warns(RuntimeWarning, match="Parquet predicate pushdown failed"):
        lookup = metric_qc_lookup(qc_path, tasks=tasks)

    assert sorted(lookup) == [
        ("observed", "e1", "ABC", "Z", "", "PGA", ""),
        ("synthetic", "e1", "ABC", "Z", "", "PGA", ""),
    ]


def test_metric_qc_lookup_requires_pyarrow_for_scoped_parquet(tmp_path, monkeypatch) -> None:
    """Scoped QC parquet reads should not fall back to full table materialization."""

    qc_path = tmp_path / "qc_inventory.parquet"
    qc_path.write_bytes(b"not a real parquet file")
    tasks = [SimpleNamespace(event_id="e1", station="ABC", component="Z")]
    real_import = builtins.__import__

    def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):  # noqa: ANN001, ANN002
        if name == "pyarrow.parquet" or name == "pyarrow":
            raise ImportError("pyarrow unavailable for test")
        return real_import(name, globals, locals, fromlist, level)

    def fail_full_parquet_read(*args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        raise AssertionError("scoped metric QC parquet reads must not full-read fallback data")

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    monkeypatch.setattr(pd, "read_parquet", fail_full_parquet_read)

    with pytest.raises(RuntimeError, match="pyarrow is required"):
        metric_qc_lookup(qc_path, tasks=tasks)


def test_spectral_qc_uses_relative_support_and_synthetic_max_frequency() -> None:
    periods = np.array([0.25, 1.0, 10.0])
    amplitudes = np.array([1.0, 10.0, 2.0])
    mask = spectral_relative_amplitude_mask(periods, amplitudes, threshold=0.25)
    assert mask.tolist() == [False, True, False]
    assert spectral_valid_period_bounds(periods, mask) == (1.0, 1.0)

    trace = np.sin(np.linspace(0.0, 20.0 * np.pi, 400))
    qc = qc_fas_periods(
        trace,
        dt=0.1,
        periods_s=periods,
        threshold=0.0,
        min_cycles_in_record=3.0,
        synthetic_max_frequency_hz=0.5,
        source="synthetic",
        disable_relative_amplitude_qc=True,
    )
    status_by_period = dict(zip(qc["period_s"], qc["qc_status"]))
    assert status_by_period[0.25] == "fail"
    assert status_by_period[10.0] == "pass"


def test_metric_qc_synthetic_max_frequency_boundary_is_inclusive() -> None:
    records = pd.DataFrame({"event_id": ["e1"], "station": ["abc"]})

    qc = build_metric_qc_summary(
        records,
        metrics=["PSA"],
        components=["Z"],
        passbands=[[1.0, 2.0]],
        spectral_periods_s=[0.5, 1.0, 2.0],
        sources=["synthetic"],
        synthetic_max_frequency_hz=1.0,
    )
    status_by_period = {
        float(row.period_s): (row.qc_status, row.qc_reason)
        for row in qc.itertuples(index=False)
    }

    assert status_by_period[0.5] == ("fail", "period_below_synthetic_min_period")
    assert status_by_period[1.0] == ("pass", "")
    assert status_by_period[2.0] == ("pass", "")

"""Regression tests for state that must not leak between concurrent callers.

A Streamlit server runs every browser session in its own thread inside one
Python process, so process-wide module globals would let one session's choices
change another session's results.
"""

from __future__ import annotations

import threading
import warnings

import numpy as np
import pytest

from spatial_vtk.config import SpatialVTKConfig, active_config, clear_active_config, use_config
from spatial_vtk.metrics.calculate import gof
from spatial_vtk.metrics.calculate.bands import set_target_fs


def _write_config(path, root_name):
    path.write_text(f"project:\n  root_dir: .\noutputs:\n  root: {root_name}\n", encoding="utf-8")
    return SpatialVTKConfig.from_file(path)


def test_activate_in_worker_thread_does_not_change_other_threads(tmp_path):
    clear_active_config()
    main_cfg = _write_config(tmp_path / "main.yaml", "main_outputs").activate()
    seen: dict[str, object] = {}
    ready = threading.Barrier(2)

    def session(name: str) -> None:
        cfg = _write_config(tmp_path / f"{name}.yaml", f"{name}_outputs").activate()
        ready.wait()
        seen[name] = active_config() is cfg

    threads = [threading.Thread(target=session, args=(name,)) for name in ("alice", "bob")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert seen == {"alice": True, "bob": True}
    assert active_config() is main_cfg
    clear_active_config()


def test_use_config_is_scoped_to_the_with_block(tmp_path):
    clear_active_config()
    outer = _write_config(tmp_path / "outer.yaml", "outer").activate()
    inner = _write_config(tmp_path / "inner.yaml", "inner")
    with use_config(inner) as yielded:
        assert yielded is inner
        assert active_config() is inner
    assert active_config() is outer
    clear_active_config()


def test_scoring_function_argument_does_not_leak_into_later_calls():
    assert gof._eval_score(1.0, 2.0) == pytest.approx(gof._eval_score_decay(1.0, 2.0))
    with gof.scoring_function_context("anderson"):
        assert gof._eval_score(1.0, 2.0) == pytest.approx(gof._eval_score_anderson(1.0, 2.0))
    assert gof._eval_score(1.0, 2.0) == pytest.approx(gof._eval_score_decay(1.0, 2.0))


def test_concurrent_scoring_functions_stay_separate():
    results: dict[str, float] = {}
    inside = threading.Barrier(2)

    def score(name: str) -> None:
        with gof.scoring_function_context(name):
            inside.wait()
            results[name] = gof._eval_score(1.0, 2.0)

    threads = [threading.Thread(target=score, args=(name,)) for name in ("anderson", "decay")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results["anderson"] == pytest.approx(gof._eval_score_anderson(1.0, 2.0))
    assert results["decay"] == pytest.approx(gof._eval_score_decay(1.0, 2.0))


def test_compute_metrics_pair_keeps_signature_and_restores_default():
    import inspect

    params = inspect.signature(gof.compute_metrics_pair).parameters
    assert "scoring_function" in params and params["scoring_function"].default == "decay"
    rng = np.random.default_rng(0)
    obs = rng.normal(size=400)
    syn = obs * 1.3
    out = gof.compute_metrics_pair(obs, syn, 0.01, which=["C5"], scoring_function="anderson")
    assert np.isfinite(out["C5_score"])
    assert gof._scoring_override.get() is None


def test_unknown_scoring_function_raises():
    with pytest.raises(ValueError, match="Unknown scoring function"):
        with gof.scoring_function_context("nope"):
            pass


def test_set_target_fs_warns_that_it_has_no_effect():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        set_target_fs(50.0)
    assert any(issubclass(item.category, DeprecationWarning) and "waveform_resample_hz" in str(item.message) for item in caught)

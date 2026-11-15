from __future__ import annotations

import numpy as np
import pandas as pd

from spatial_vtk.spatial.calculate.model_predictors import (
    summarize_straight_path_samples,
    threshold_depth_km,
)


def test_threshold_depth_km() -> None:
    depths = np.array([0.0, 0.5, 1.0, 2.0])
    values = np.array([500.0, 900.0, 1200.0, 2500.0])
    assert threshold_depth_km(depths, values, 1000.0) == 1.0
    assert np.isnan(threshold_depth_km(depths, values, 3000.0))


def test_straight_path_summary_constant_material() -> None:
    points = np.array([[0.0, 0.0, 0.0], [1000.0, 0.0, 0.0], [2000.0, 0.0, 0.0]])
    samples = pd.DataFrame(
        {
            "sample_distance_m": [10.0, 20.0, 30.0],
            "qkappa": [100.0, 100.0, 100.0],
            "qmu": [50.0, 50.0, 50.0],
            "rho": [2500.0, 2500.0, 2500.0],
            "vp": [2000.0, 2000.0, 2000.0],
            "vs": [1000.0, 1000.0, 1000.0],
        }
    )
    result = summarize_straight_path_samples(samples, points)
    assert result["path_straight_p_time_s"] == 1.0
    assert result["path_straight_s_time_s"] == 2.0
    assert result["path_p_attenuation_proxy_s"] == 0.01
    assert result["path_s_attenuation_proxy_s"] == 0.04

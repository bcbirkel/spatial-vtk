from __future__ import annotations

import numpy as np

from spatial_vtk.metrics.radiation import (
    approximate_takeoff_angle_deg,
    double_couple_radiation,
    radiation_predictors,
    wrap_degrees,
)


def test_wrap_degrees_uses_half_open_interval() -> None:
    wrapped = wrap_degrees([-540, -180, -1, 0, 180, 540])
    np.testing.assert_allclose(wrapped, [-180, -180, -1, 0, -180, -180])


def test_takeoff_angle_increases_with_horizontal_distance() -> None:
    angles = approximate_takeoff_angle_deg([1.0, 10.0, 100.0], [10.0] * 3)
    assert np.all(np.diff(angles) > 0)
    assert np.all((angles >= 1.0) & (angles <= 89.5))


def test_strike_slip_vertical_fault_has_expected_p_nodal_directions() -> None:
    result = double_couple_radiation(
        strike_deg=np.zeros(4),
        dip_deg=np.full(4, 90.0),
        rake_deg=np.zeros(4),
        azimuth_deg=np.array([0.0, 45.0, 90.0, 135.0]),
        takeoff_angle_deg=np.full(4, 45.0),
    )
    # For a north-striking vertical strike-slip source, the P term is nodal
    # along and normal to strike and reaches opposite extrema at 45/135 deg.
    np.testing.assert_allclose(
        result["radiation_p"][[0, 2]],
        0.0,
        atol=1e-12,
    )
    assert result["radiation_p"][1] * result["radiation_p"][3] < 0
    np.testing.assert_allclose(
        abs(result["radiation_p"][1]),
        abs(result["radiation_p"][3]),
        rtol=1e-12,
    )


def test_radiation_predictor_bundle_is_finite_and_bounded() -> None:
    predictors = radiation_predictors(
        strike_deg=[0.0, 90.0],
        dip_deg=[90.0, 45.0],
        rake_deg=[0.0, 90.0],
        azimuth_deg=[45.0, 180.0],
        horizontal_distance_km=[20.0, 50.0],
        source_depth_km=[8.0, 12.0],
    )
    assert set(predictors) == {
        "relative_azimuth_deg",
        "takeoff_angle_deg",
        "radiation_p_abs",
        "radiation_sv_abs",
        "radiation_sh_abs",
        "radiation_s_abs",
    }
    for values in predictors.values():
        assert np.isfinite(values).all()
    for name in (
        "radiation_p_abs",
        "radiation_sv_abs",
        "radiation_sh_abs",
    ):
        assert np.all((predictors[name] >= 0.0) & (predictors[name] <= 1.0))

from __future__ import annotations

import numpy as np
import pandas as pd

from spatial_vtk.metrics.abf import decompose_abc


def test_abc_decomposition_is_exact_on_unbalanced_grid() -> None:
    data = pd.DataFrame(
        {
            "period_s": [2.0] * 5,
            "station": ["A", "A", "A", "B", "B"],
            "event": ["e1", "e2", "e3", "e1", "e3"],
            "ln_obs": [1.0, 2.0, 3.0, 4.0, 8.0],
            "ln_syn": [0.5, 1.5, 2.5, 3.0, 6.0],
        }
    )

    result = decompose_abc(
        data,
        values={"observed": "ln_obs", "cvmsi": "ln_syn"},
        strata=("period_s",),
        site="station",
        source="event",
    )

    for label in ("observed", "cvmsi"):
        reconstructed = (
            result.rows[f"A_{label}"]
            + result.rows[f"B_{label}"]
            + result.rows[f"C_{label}"]
        )
        np.testing.assert_allclose(reconstructed, result.rows[f"G_{label}"], atol=1e-14)
        np.testing.assert_allclose(
            result.sites.groupby("period_s")[f"B_{label}"].mean(), 0.0, atol=1e-14
        )
        np.testing.assert_allclose(
            result.rows.groupby(["period_s", "station"])[f"C_{label}"].mean(),
            0.0,
            atol=1e-14,
        )
    np.testing.assert_allclose(
        result.rows.groupby("period_s")["joint_weight"].sum(), 1.0, atol=1e-14
    )


def test_difference_terms_equal_factorization_of_log_ratio() -> None:
    data = pd.DataFrame(
        {
            "period_s": [3.0] * 4,
            "station": ["A", "A", "B", "B"],
            "event": ["e1", "e2", "e1", "e3"],
            "ln_obs": [2.0, 4.0, 5.0, 7.0],
            "ln_syn": [1.0, 3.5, 4.0, 8.0],
        }
    )
    joint = decompose_abc(
        data,
        values={"observed": "ln_obs", "cvmsi": "ln_syn"},
        strata=("period_s",),
        site="station",
        source="event",
    )
    direct = decompose_abc(
        data.assign(log_ratio=data["ln_obs"] - data["ln_syn"]),
        values={"residual": "log_ratio"},
        strata=("period_s",),
        site="station",
        source="event",
    )

    for term in ("A", "B", "C"):
        if term == "A":
            left = joint.regional[f"{term}_observed"] - joint.regional[f"{term}_cvmsi"]
            right = direct.regional[f"{term}_residual"]
        elif term == "B":
            left = joint.sites[f"{term}_observed"] - joint.sites[f"{term}_cvmsi"]
            right = direct.sites[f"{term}_residual"]
        else:
            left = joint.rows[f"{term}_observed"] - joint.rows[f"{term}_cvmsi"]
            right = direct.rows[f"{term}_residual"]
        np.testing.assert_allclose(left, right, atol=1e-14)

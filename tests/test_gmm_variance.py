from __future__ import annotations

import numpy as np
import pandas as pd

from spatial_vtk.metrics.gmm_variance import sequential_fixed_effect_budget


def test_sequential_fixed_effect_budget_is_nested_and_closes() -> None:
    x = np.linspace(-2.0, 2.0, 101)
    z = np.sin(np.linspace(0.0, 3.0 * np.pi, len(x)))
    data = pd.DataFrame({"x": x, "z": z, "y": 2.0 * x + 0.5 * z})
    result = sequential_fixed_effect_budget(
        data,
        response="y",
        stages={"Magnitude": "1 + x", "Other": "1 + x + z"},
    )

    assert result["incremental_removed_variance"].ge(-1.0e-14).all()
    np.testing.assert_allclose(
        result["incremental_share_of_sample_variance"].sum(), 1.0, atol=1.0e-12
    )
    assert result.iloc[-1]["stage"] == "Unexplained"
    assert result.iloc[-1]["incremental_share_of_sample_variance"] < 1.0e-20

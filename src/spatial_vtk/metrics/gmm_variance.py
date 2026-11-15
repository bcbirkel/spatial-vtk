"""Variance-budget helpers for GMM-style residual decompositions."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import warnings

import numpy as np
import pandas as pd
from patsy import dmatrix
from statsmodels.regression.mixed_linear_model import MixedLM


@dataclass(frozen=True)
class MixedVarianceFit:
    """Variance components and diagnostics from one crossed-intercept fit."""

    components: dict[str, float]
    fixed_coefficients: pd.Series
    converged: bool
    log_likelihood: float
    warning_messages: tuple[str, ...]


def sequential_fixed_effect_budget(
    frame: pd.DataFrame,
    *,
    response: str,
    stages: Mapping[str, str],
) -> pd.DataFrame:
    """Measure in-sample variance removed by nested fixed-effect stages.

    Every stage is fit to the same rows with ordinary least squares.  The
    returned incremental reductions are therefore order-dependent descriptive
    shares of the response's sample variance, not causal contributions.
    """

    if response not in frame:
        raise ValueError(f"Missing response column: {response}")
    y = pd.to_numeric(frame[response], errors="coerce").to_numpy(float)
    if not np.isfinite(y).all():
        raise ValueError("Response must be finite on the common analysis population")
    if not stages:
        raise ValueError("At least one fixed-effect stage is required")

    total_variance = float(np.var(y, ddof=0))
    if total_variance <= 0:
        raise ValueError("Response has no positive sample variance")
    rows: list[dict[str, float | int | str]] = []
    previous_variance = total_variance
    for index, (stage, formula) in enumerate(stages.items()):
        design = dmatrix(formula, frame, return_type="dataframe")
        x = design.to_numpy(float)
        coefficients, _, rank, _ = np.linalg.lstsq(x, y, rcond=None)
        residual = y - x @ coefficients
        residual_variance = float(np.mean(np.square(residual)))
        removed = total_variance - residual_variance if index == 0 else previous_variance - residual_variance
        if removed < 0 and abs(removed) < 1.0e-12 * total_variance:
            removed = 0.0
        if removed < 0:
            raise RuntimeError(
                f"Nested fixed-effect stage {stage!r} increased residual variance"
            )
        rows.append(
            {
                "stage": stage,
                "formula": formula,
                "design_columns": int(x.shape[1]),
                "design_rank": int(rank),
                "total_sample_variance": total_variance,
                "residual_variance": residual_variance,
                "incremental_removed_variance": removed,
                "incremental_share_of_sample_variance": removed / total_variance,
                "cumulative_removed_share": (total_variance - residual_variance)
                / total_variance,
            }
        )
        previous_variance = residual_variance

    rows.append(
        {
            "stage": "Unexplained",
            "formula": "",
            "design_columns": rows[-1]["design_columns"],
            "design_rank": rows[-1]["design_rank"],
            "total_sample_variance": total_variance,
            "residual_variance": previous_variance,
            "incremental_removed_variance": previous_variance,
            "incremental_share_of_sample_variance": previous_variance
            / total_variance,
            "cumulative_removed_share": 1.0,
        }
    )
    return pd.DataFrame(rows)


def fit_crossed_random_intercepts(
    frame: pd.DataFrame,
    *,
    response: str,
    fixed_formula: str,
    event_column: str,
    station_column: str,
    max_iterations: int = 400,
) -> MixedVarianceFit:
    """Fit event and station random intercepts by REML.

    A single constant top-level group plus two variance-component formulas
    creates genuinely crossed event and station intercepts in ``MixedLM``.
    """

    data = frame.copy()
    data["_crossed_group"] = "all"
    formula = f"{response} ~ {fixed_formula}"
    model = MixedLM.from_formula(
        formula,
        groups="_crossed_group",
        re_formula="0",
        vc_formula={
            "event": f"0 + C({event_column})",
            "station": f"0 + C({station_column})",
        },
        data=data,
        use_sparse=True,
    )
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = model.fit(
            reml=True,
            method="lbfgs",
            maxiter=max_iterations,
            disp=False,
        )
    variance_components = {
        name: float(value)
        for name, value in zip(model.exog_vc.names, result.vcomp, strict=True)
    }
    variance_components["remaining"] = float(result.scale)
    return MixedVarianceFit(
        components=variance_components,
        fixed_coefficients=result.fe_params.copy(),
        converged=bool(result.converged),
        log_likelihood=float(result.llf),
        warning_messages=tuple(str(item.message) for item in caught),
    )

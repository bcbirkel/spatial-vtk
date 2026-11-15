"""Averaging-based factorization for sparse site--source observations.

This module implements the first three levels of the Wang and Jordan (2014)
factorization for data with one excitation value per observed site--source
cell.  Sites receive equal weight.  Within each site, the available sources
receive equal conditional weight, which is an empirical ``p(k | r)`` for an
unbalanced observation grid.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class ABCDecomposition:
    """Tables produced by an empirical A+B+C factorization."""

    rows: pd.DataFrame
    sites: pd.DataFrame
    regional: pd.DataFrame


def decompose_abc(
    frame: pd.DataFrame,
    *,
    values: Mapping[str, str],
    strata: Sequence[str],
    site: str,
    source: str,
) -> ABCDecomposition:
    """Decompose logarithmic excitation into regional, site, and path terms.

    For every stratum, this function evaluates

    ``G(r, k) = A + B(r) + C(r, k)``

    using equal station weights and equal source weights conditional on each
    station's available source set.  The resulting terms satisfy
    ``mean_r(B) = 0`` and ``mean_k(C | r) = 0`` exactly up to floating-point
    precision, including on an unbalanced site--source grid.

    Parameters
    ----------
    frame
        One row per stratum, site, and source.
    values
        Mapping from short output labels to finite logarithmic-value columns.
    strata
        Columns defining independent decompositions, such as oscillator period.
    site, source
        Site and source identifier columns.

    Returns
    -------
    ABCDecomposition
        Cell-level terms, site-level terms, and regional terms.
    """

    strata = tuple(strata)
    labels = tuple(values)
    keys = [*strata, site, source]
    required = set(keys) | set(values.values())
    missing = sorted(required.difference(frame.columns))
    if missing:
        raise ValueError(f"ABF input is missing columns: {missing}")
    if not labels:
        raise ValueError("At least one logarithmic excitation column is required")

    work = frame[[*keys, *values.values()]].copy()
    if work[keys].isna().any().any():
        raise ValueError("ABF site, source, and stratum keys must be non-null")
    duplicated = work.duplicated(keys, keep=False)
    if duplicated.any():
        examples = work.loc[duplicated, keys].head(5).to_dict("records")
        raise ValueError(f"ABF input has duplicate site--source cells: {examples}")
    for label, column in values.items():
        numeric = pd.to_numeric(work[column], errors="coerce")
        if not np.isfinite(numeric.to_numpy(float)).all():
            raise ValueError(f"ABF value column {column!r} contains non-finite values")
        work[f"G_{label}"] = numeric.astype(float)
    work = work[[*keys, *(f"G_{label}" for label in labels)]]

    site_keys = [*strata, site]
    aggregations: dict[str, tuple[str, str]] = {
        "source_count": (source, "nunique"),
    }
    for label in labels:
        aggregations[f"mean_G_{label}"] = (f"G_{label}", "mean")
    sites = work.groupby(site_keys, as_index=False, sort=True).agg(**aggregations)

    regional_aggregations: dict[str, tuple[str, str]] = {
        "site_count": (site, "nunique"),
        "source_count_min": ("source_count", "min"),
        "source_count_median": ("source_count", "median"),
        "source_count_max": ("source_count", "max"),
    }
    for label in labels:
        regional_aggregations[f"A_{label}"] = (f"mean_G_{label}", "mean")
    regional = sites.groupby(list(strata), as_index=False, sort=True).agg(
        **regional_aggregations
    )

    source_counts = work.groupby(list(strata), as_index=False).agg(
        distinct_source_count=(source, "nunique"),
        cell_count=(source, "size"),
    )
    regional = regional.merge(source_counts, on=list(strata), validate="one_to_one")
    sites = sites.merge(
        regional[[*strata, "site_count", *(f"A_{label}" for label in labels)]],
        on=list(strata),
        validate="many_to_one",
    )
    sites["site_weight"] = 1.0 / sites["site_count"].astype(float)
    for label in labels:
        sites[f"B_{label}"] = sites[f"mean_G_{label}"] - sites[f"A_{label}"]

    row_columns = [
        *site_keys,
        "source_count",
        "site_count",
        "site_weight",
        *(f"A_{label}" for label in labels),
        *(f"B_{label}" for label in labels),
    ]
    rows = work.merge(sites[row_columns], on=site_keys, validate="many_to_one")
    rows["source_weight_conditional"] = 1.0 / rows["source_count"].astype(float)
    rows["joint_weight"] = rows["site_weight"] * rows["source_weight_conditional"]
    for label in labels:
        rows[f"C_{label}"] = (
            rows[f"G_{label}"] - rows[f"A_{label}"] - rows[f"B_{label}"]
        )
        rows[f"reconstruction_error_{label}"] = (
            rows[f"G_{label}"]
            - rows[f"A_{label}"]
            - rows[f"B_{label}"]
            - rows[f"C_{label}"]
        )

    return ABCDecomposition(
        rows=rows.sort_values(keys).reset_index(drop=True),
        sites=sites.sort_values(site_keys).reset_index(drop=True),
        regional=regional.sort_values(list(strata)).reset_index(drop=True),
    )

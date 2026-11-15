"""Sampling helpers for material-model site and straight-path predictors."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import h5py
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree


FIELD_INDEX = {"qkappa": 0, "qmu": 1, "rho": 2, "vp": 3, "vs": 4}


@dataclass
class MaterialModelSampler:
    """Nearest-node sampler for Salvus material-model HDF5 files."""

    h5_path: str | Path
    node_stride: int = 2

    def __post_init__(self) -> None:
        if self.node_stride < 1:
            raise ValueError("node_stride must be at least one")
        self.coordinates: np.ndarray | None = None
        self.values: dict[str, np.ndarray] = {}
        self.tree: cKDTree | None = None

    def load(self) -> None:
        if self.tree is not None:
            return
        with h5py.File(Path(self.h5_path), "r") as handle:
            coordinates = np.asarray(
                handle["/MODEL/coordinates"][:: self.node_stride],
                dtype=np.float64,
            ).reshape(-1, 3)
            data = handle["/MODEL/data"]
            values = {
                name: np.asarray(
                    data[:: self.node_stride, index, :],
                    dtype=np.float32,
                ).reshape(-1)
                for name, index in FIELD_INDEX.items()
            }
        finite = np.isfinite(coordinates).all(axis=1)
        for value in values.values():
            finite &= np.isfinite(value)
        self.coordinates = coordinates[finite]
        self.values = {
            name: value[finite] for name, value in values.items()
        }
        self.tree = cKDTree(self.coordinates)

    def sample(self, points_xyz_m: np.ndarray) -> pd.DataFrame:
        """Sample all material fields at UTM x/y/z points in metres."""

        self.load()
        assert self.tree is not None
        distance, index = self.tree.query(
            np.asarray(points_xyz_m, dtype=np.float64),
            k=1,
            workers=1,
        )
        result = pd.DataFrame({"sample_distance_m": distance.astype(float)})
        for name, values in self.values.items():
            result[name] = values[index].astype(float)
        return result


def summarize_straight_path_samples(
    samples: pd.DataFrame,
    points_xyz_m: np.ndarray,
) -> dict[str, float]:
    """Summarize material values and straight-line propagation proxies."""

    points = np.asarray(points_xyz_m, dtype=float)
    if len(points) != len(samples) or len(points) < 2:
        raise ValueError("Path points and samples must have equal length >= 2")
    segment_m = np.linalg.norm(np.diff(points, axis=0), axis=1)
    result: dict[str, float] = {
        "path_sample_distance_mean_m": float(
            pd.to_numeric(samples["sample_distance_m"], errors="coerce").mean()
        ),
        "path_sample_distance_max_m": float(
            pd.to_numeric(samples["sample_distance_m"], errors="coerce").max()
        ),
    }
    for field in FIELD_INDEX:
        values = pd.to_numeric(samples[field], errors="coerce").to_numpy(float)
        result[f"path_{field}_mean"] = float(np.nanmean(values))
        result[f"path_{field}_std"] = float(np.nanstd(values))
        result[f"path_{field}_min"] = float(np.nanmin(values))
        result[f"path_{field}_max"] = float(np.nanmax(values))
        mean = float(np.nanmean(values))
        result[f"path_{field}_cv"] = (
            float(np.nanstd(values) / abs(mean)) if mean != 0.0 else np.nan
        )
    for phase, velocity_field, q_field in (
        ("p", "vp", "qkappa"),
        ("s", "vs", "qmu"),
    ):
        velocity = pd.to_numeric(
            samples[velocity_field],
            errors="coerce",
        ).to_numpy(float)
        quality = pd.to_numeric(
            samples[q_field],
            errors="coerce",
        ).to_numpy(float)
        velocity_mid = 0.5 * (velocity[:-1] + velocity[1:])
        quality_mid = 0.5 * (quality[:-1] + quality[1:])
        valid = (
            np.isfinite(velocity_mid)
            & (velocity_mid > 0.0)
            & np.isfinite(segment_m)
        )
        result[f"path_straight_{phase}_time_s"] = float(
            np.sum(segment_m[valid] / velocity_mid[valid])
        )
        attenuation_valid = valid & np.isfinite(quality_mid) & (quality_mid > 0)
        result[f"path_{phase}_attenuation_proxy_s"] = float(
            np.sum(
                segment_m[attenuation_valid]
                / (
                    velocity_mid[attenuation_valid]
                    * quality_mid[attenuation_valid]
                )
            )
        )
    vs = pd.to_numeric(samples["vs"], errors="coerce").to_numpy(float)
    result["path_vs_below_1kms_fraction"] = float(
        np.mean(np.isfinite(vs) & (vs < 1000.0))
    )
    result["path_vs_below_2p5kms_fraction"] = float(
        np.mean(np.isfinite(vs) & (vs < 2500.0))
    )
    return result


def threshold_depth_km(
    depths_km: np.ndarray,
    values_m_s: np.ndarray,
    threshold_m_s: float,
) -> float:
    """Return shallowest sampled depth meeting a velocity threshold."""

    depth = np.asarray(depths_km, dtype=float)
    values = np.asarray(values_m_s, dtype=float)
    valid = np.isfinite(depth) & np.isfinite(values)
    meets = valid & (values >= threshold_m_s)
    return float(depth[np.flatnonzero(meets)[0]]) if meets.any() else np.nan

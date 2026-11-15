"""Approximate source-to-receiver geometry and double-couple radiation.

These helpers are intended for diagnostic predictor construction.  Takeoff
angles assume a straight ray through a homogeneous medium, so the resulting
radiation terms are approximations rather than finite-frequency kernels or
ray-traced amplitudes.
"""

from __future__ import annotations

import numpy as np


def wrap_degrees(values: object) -> np.ndarray:
    """Wrap angles in degrees to the half-open interval [-180, 180)."""

    angles = np.asarray(values, dtype=float)
    return (angles + 180.0) % 360.0 - 180.0


def approximate_takeoff_angle_deg(
    horizontal_distance_km: object,
    source_depth_km: object,
    *,
    minimum_distance_km: float = 0.05,
    minimum_depth_km: float = 1.0,
) -> np.ndarray:
    """Return straight-ray takeoff angle from vertical in degrees.

    Parameters
    ----------
    horizontal_distance_km
        Horizontal event-to-station distance.
    source_depth_km
        Positive source depth.
    minimum_distance_km, minimum_depth_km
        Positive numerical floors used only for the geometric approximation.
    """

    distance = np.asarray(horizontal_distance_km, dtype=float)
    depth = np.asarray(source_depth_km, dtype=float)
    distance = np.clip(distance, minimum_distance_km, None)
    depth = np.clip(depth, minimum_depth_km, None)
    return np.clip(np.degrees(np.arctan2(distance, depth)), 1.0, 89.5)


def double_couple_radiation(
    *,
    strike_deg: object,
    dip_deg: object,
    rake_deg: object,
    azimuth_deg: object,
    takeoff_angle_deg: object,
) -> dict[str, np.ndarray]:
    """Return approximate Aki-Richards P, SV, and SH radiation coefficients.

    ``azimuth_deg`` is the forward source-to-receiver azimuth.  The returned
    arrays are signed coefficients; callers commonly use their absolute values
    as amplitude predictors.
    """

    strike = np.deg2rad(np.asarray(strike_deg, dtype=float))
    dip = np.deg2rad(np.asarray(dip_deg, dtype=float))
    rake = np.deg2rad(np.asarray(rake_deg, dtype=float))
    azimuth = np.asarray(azimuth_deg, dtype=float)
    takeoff = np.deg2rad(np.asarray(takeoff_angle_deg, dtype=float))
    phi = np.deg2rad(wrap_degrees(azimuth - np.rad2deg(strike)))

    sd = np.sin(dip)
    cd = np.cos(dip)
    s2d = np.sin(2.0 * dip)
    c2d = np.cos(2.0 * dip)
    sl = np.sin(rake)
    cl = np.cos(rake)
    si = np.sin(takeoff)
    ci = np.cos(takeoff)
    s2i = np.sin(2.0 * takeoff)
    c2i = np.cos(2.0 * takeoff)
    sp = np.sin(phi)
    cp = np.cos(phi)
    s2p = np.sin(2.0 * phi)
    c2p = np.cos(2.0 * phi)

    radiation_p = (
        cl * sd * si**2 * s2p
        - cl * cd * s2i * cp
        + sl * s2d * (ci**2 - si**2 * sp**2)
        + sl * c2d * s2i * sp
    )
    radiation_sv = (
        sl * c2d * c2i * sp
        - cl * cd * c2i * cp
        + 0.5 * cl * sd * s2i * s2p
        - 0.5 * sl * s2d * s2i * (1.0 + sp**2)
    )
    radiation_sh = (
        cl * cd * ci * sp
        + cl * sd * si * c2p
        + sl * c2d * ci * cp
        - 0.5 * sl * s2d * si * s2p
    )
    return {
        "radiation_p": radiation_p,
        "radiation_sv": radiation_sv,
        "radiation_sh": radiation_sh,
    }


def radiation_predictors(
    *,
    strike_deg: object,
    dip_deg: object,
    rake_deg: object,
    azimuth_deg: object,
    horizontal_distance_km: object,
    source_depth_km: object,
) -> dict[str, np.ndarray]:
    """Build the standard geometry and absolute-radiation predictor bundle."""

    azimuth = np.asarray(azimuth_deg, dtype=float)
    strike = np.asarray(strike_deg, dtype=float)
    relative_azimuth = wrap_degrees(azimuth - strike)
    takeoff = approximate_takeoff_angle_deg(
        horizontal_distance_km,
        source_depth_km,
    )
    signed = double_couple_radiation(
        strike_deg=strike,
        dip_deg=dip_deg,
        rake_deg=rake_deg,
        azimuth_deg=azimuth,
        takeoff_angle_deg=takeoff,
    )
    radiation_s = np.hypot(
        signed["radiation_sv"],
        signed["radiation_sh"],
    )
    return {
        "relative_azimuth_deg": relative_azimuth,
        "takeoff_angle_deg": takeoff,
        "radiation_p_abs": np.abs(signed["radiation_p"]),
        "radiation_sv_abs": np.abs(signed["radiation_sv"]),
        "radiation_sh_abs": np.abs(signed["radiation_sh"]),
        "radiation_s_abs": radiation_s,
    }

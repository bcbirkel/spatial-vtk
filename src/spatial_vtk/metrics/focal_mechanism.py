"""Faulting-style classification from strike, dip, and rake.

The axis-based classification follows Frohlich (1992), *Physics of the Earth
and Planetary Interiors*, 75, 193-198,
https://doi.org/10.1016/0031-9201(92)90130-N.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class FocalMechanismAxes:
    """Principal-axis plunges and the corresponding Frohlich faulting style."""

    p_plunge_deg: float
    b_plunge_deg: float
    t_plunge_deg: float
    style: str


def _finite_float(value: object) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _axis_plunge_deg(axis: tuple[float, float, float]) -> float:
    """Return unsigned plunge from horizontal for an axis in NED coordinates."""

    length = math.sqrt(sum(component * component for component in axis))
    if length <= 0.0:
        raise ValueError("Principal axis has zero length.")
    vertical_fraction = min(1.0, max(0.0, abs(axis[2]) / length))
    return math.degrees(math.asin(vertical_fraction))


def frohlich_style_from_plunges(
    p_plunge_deg: float,
    b_plunge_deg: float,
    t_plunge_deg: float,
) -> str:
    """Classify faulting style using the four Frohlich (1992) regions."""

    if p_plunge_deg >= 60.0:
        return "normal"
    if b_plunge_deg >= 60.0:
        return "strike-slip"
    if t_plunge_deg >= 50.0:
        return "thrust"
    return "oblique/other"


def focal_mechanism_from_sdr(
    strike: object,
    dip: object,
    rake: object,
) -> FocalMechanismAxes | None:
    """Calculate P/B/T plunges and faulting style from strike, dip, and rake.

    Parameters use the Aki-Richards convention in degrees. Strike is clockwise
    from north, dip is between 0 and 90 degrees, and rake is wrapped to
    ``[-180, 180)``. Axes are computed in north-east-down coordinates. Axis
    polarity is immaterial because plunge uses the absolute vertical component.
    """

    strike_value = _finite_float(strike)
    dip_value = _finite_float(dip)
    rake_value = _finite_float(rake)
    if strike_value is None or dip_value is None or rake_value is None:
        return None
    if not 0.0 <= dip_value <= 90.0:
        return None

    strike_rad = math.radians(strike_value % 360.0)
    dip_rad = math.radians(dip_value)
    wrapped_rake = ((rake_value + 180.0) % 360.0) - 180.0
    rake_rad = math.radians(wrapped_rake)

    sin_strike = math.sin(strike_rad)
    cos_strike = math.cos(strike_rad)
    sin_dip = math.sin(dip_rad)
    cos_dip = math.cos(dip_rad)
    sin_rake = math.sin(rake_rad)
    cos_rake = math.cos(rake_rad)

    # Unit fault-normal and slip vectors in north-east-down coordinates.
    normal = (
        -sin_dip * sin_strike,
        sin_dip * cos_strike,
        -cos_dip,
    )
    slip = (
        cos_rake * cos_strike + cos_dip * sin_rake * sin_strike,
        cos_rake * sin_strike - cos_dip * sin_rake * cos_strike,
        -sin_rake * sin_dip,
    )

    inverse_sqrt_two = 1.0 / math.sqrt(2.0)
    p_axis = tuple(
        (slip_component - normal_component) * inverse_sqrt_two
        for slip_component, normal_component in zip(slip, normal)
    )
    t_axis = tuple(
        (slip_component + normal_component) * inverse_sqrt_two
        for slip_component, normal_component in zip(slip, normal)
    )
    b_axis = (
        normal[1] * slip[2] - normal[2] * slip[1],
        normal[2] * slip[0] - normal[0] * slip[2],
        normal[0] * slip[1] - normal[1] * slip[0],
    )

    p_plunge = _axis_plunge_deg(p_axis)
    b_plunge = _axis_plunge_deg(b_axis)
    t_plunge = _axis_plunge_deg(t_axis)
    return FocalMechanismAxes(
        p_plunge_deg=p_plunge,
        b_plunge_deg=b_plunge,
        t_plunge_deg=t_plunge,
        style=frohlich_style_from_plunges(
            p_plunge,
            b_plunge,
            t_plunge,
        ),
    )


def rake_only_style(rake: object) -> str | None:
    """Return the legacy three-class style used for comparison."""

    value = _finite_float(rake)
    if value is None:
        return None
    wrapped = ((value + 180.0) % 360.0) - 180.0
    if -45.0 <= wrapped <= 45.0 or wrapped >= 135.0 or wrapped <= -135.0:
        return "strike-slip"
    if 45.0 < wrapped < 135.0:
        return "thrust"
    return "normal"

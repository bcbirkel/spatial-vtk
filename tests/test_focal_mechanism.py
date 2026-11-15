from __future__ import annotations

import math

import pytest

from spatial_vtk.metrics.focal_mechanism import (
    focal_mechanism_from_sdr,
    frohlich_style_from_plunges,
    rake_only_style,
)


@pytest.mark.parametrize(
    ("strike", "dip", "rake", "style", "vertical_axis"),
    [
        (0.0, 45.0, -90.0, "normal", "p"),
        (0.0, 45.0, 90.0, "thrust", "t"),
        (0.0, 90.0, 0.0, "strike-slip", "b"),
    ],
)
def test_frohlich_classifies_canonical_double_couples(
    strike: float,
    dip: float,
    rake: float,
    style: str,
    vertical_axis: str,
) -> None:
    mechanism = focal_mechanism_from_sdr(strike, dip, rake)
    assert mechanism is not None
    assert mechanism.style == style
    assert getattr(mechanism, f"{vertical_axis}_plunge_deg") == pytest.approx(90.0)


def test_frohlich_preserves_oblique_other_region() -> None:
    mechanism = focal_mechanism_from_sdr(0.0, 90.0, 45.0)
    assert mechanism is not None
    assert mechanism.style == "oblique/other"
    assert mechanism.p_plunge_deg == pytest.approx(30.0)
    assert mechanism.b_plunge_deg == pytest.approx(45.0)
    assert mechanism.t_plunge_deg == pytest.approx(30.0)


def test_axis_plunges_are_invariant_to_strike_azimuth() -> None:
    first = focal_mechanism_from_sdr(0.0, 55.0, -110.0)
    rotated = focal_mechanism_from_sdr(237.0, 55.0, -110.0)
    assert first is not None
    assert rotated is not None
    assert first.style == rotated.style
    assert first.p_plunge_deg == pytest.approx(rotated.p_plunge_deg)
    assert first.b_plunge_deg == pytest.approx(rotated.b_plunge_deg)
    assert first.t_plunge_deg == pytest.approx(rotated.t_plunge_deg)


@pytest.mark.parametrize(
    ("p_plunge", "b_plunge", "t_plunge", "expected"),
    [
        (60.0, 0.0, 30.0, "normal"),
        (0.0, 60.0, 30.0, "strike-slip"),
        (40.0, 20.0, 50.0, "thrust"),
        (59.9, 59.9, 49.9, "oblique/other"),
    ],
)
def test_frohlich_thresholds(
    p_plunge: float,
    b_plunge: float,
    t_plunge: float,
    expected: str,
) -> None:
    assert (
        frohlich_style_from_plunges(p_plunge, b_plunge, t_plunge) == expected
    )


@pytest.mark.parametrize(
    ("strike", "dip", "rake"),
    [
        (None, 45.0, 90.0),
        (0.0, math.nan, 90.0),
        (0.0, -1.0, 90.0),
        (0.0, 91.0, 90.0),
        (0.0, 45.0, "not-a-number"),
    ],
)
def test_frohlich_rejects_invalid_input(
    strike: object,
    dip: object,
    rake: object,
) -> None:
    assert focal_mechanism_from_sdr(strike, dip, rake) is None


def test_legacy_rake_classifier_is_retained_for_comparison() -> None:
    assert rake_only_style(0.0) == "strike-slip"
    assert rake_only_style(90.0) == "thrust"
    assert rake_only_style(-90.0) == "normal"
    assert rake_only_style(None) is None

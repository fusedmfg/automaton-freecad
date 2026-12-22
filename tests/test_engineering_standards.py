"""Unit tests for pure-Python ISO/ANSI thread and gear standards engines."""

from __future__ import annotations

import pytest

from automaton_freecad.engineering import (
    calculate_gear,
    generate_helical_cut_profile_mm,
    generate_involute_profile_mm,
    list_standard_threads,
    resolve_thread,
)


def test_iso_metric_coarse_and_fine_threads() -> None:
    m12 = resolve_thread("M12")
    assert m12.designation == "M12x1.75"
    assert m12.standard == "iso_metric"
    assert m12.series == "ISO Coarse"
    assert m12.major_diameter_mm == pytest.approx(12.0, abs=1e-4)
    assert m12.pitch_mm == pytest.approx(1.75, abs=1e-4)
    assert m12.pitch_diameter_mm == pytest.approx(10.8633, abs=1e-3)
    assert m12.internal_minor_diameter_mm == pytest.approx(10.1056, abs=1e-3)
    assert m12.external_minor_diameter_mm == pytest.approx(9.853, abs=1e-3)
    assert m12.recommended_tap_drill_mm == pytest.approx(10.25, abs=1e-2)
    assert m12.threads_per_inch is None

    m10_fine = resolve_thread("m10x1.25")
    assert m10_fine.series == "ISO Fine"
    assert m10_fine.pitch_mm == pytest.approx(1.25, abs=1e-4)
    assert m10_fine.recommended_tap_drill_mm == pytest.approx(8.75, abs=1e-2)


def test_ansi_unified_threads() -> None:
    q20 = resolve_thread("1/4-20 UNC")
    assert q20.standard == "ansi_unified"
    assert q20.series == "UNC"
    assert q20.major_diameter_mm == pytest.approx(6.35, abs=1e-4)
    assert q20.pitch_mm == pytest.approx(1.27, abs=1e-4)
    assert q20.threads_per_inch == pytest.approx(20.0, abs=1e-4)

    num10 = resolve_thread("#10-32 UNF")
    assert num10.major_diameter_mm == pytest.approx(0.190 * 25.4, abs=1e-3)
    assert num10.series == "UNF"

    mixed = resolve_thread("1-1/4-7")
    assert mixed.series == "UNC"
    assert mixed.major_diameter_mm == pytest.approx(1.25 * 25.4, abs=1e-3)


def test_list_standard_threads_filters() -> None:
    all_threads = list_standard_threads("all")
    iso_only = list_standard_threads("iso_metric")
    ansi_only = list_standard_threads("ansi_unified")
    assert len(all_threads) == len(iso_only) + len(ansi_only)
    assert "M12x1.75" in iso_only
    assert "1/4-20 UNC" in ansi_only


@pytest.mark.parametrize(
    "bad",
    ["", "M0", "M99", "M3x10", "1/0-20", "invalid", "#99-10", "1/4-20 UNF"],
)
def test_invalid_threads_rejected(bad: str) -> None:
    with pytest.raises(ValueError):
        resolve_thread(bad)


@pytest.mark.parametrize("internal", [False, True])
def test_helical_cut_profile_no_self_intersection(internal: bool) -> None:
    spec = resolve_thread("M12x1.75")
    profile = generate_helical_cut_profile_mm(spec, internal=internal, axial_start_mm=0.0)
    assert len(profile) == 4
    zs = [z for _r, z in profile]
    rs = [r for r, _z in profile]
    assert (max(zs) - min(zs)) < spec.pitch_mm
    assert min(rs) > 0.0


def test_iso_68_1_thread_flat_widths() -> None:
    import math

    spec = resolve_thread("M12x1.75")
    p = spec.pitch_mm
    tan30 = 1.0 / math.sqrt(3.0)

    ext = generate_helical_cut_profile_mm(spec, internal=False)
    r_root, z0 = ext[0]
    _r_root2, z3 = ext[3]
    ext_root_flat = z3 - z0
    ext_crest_flat = p - (ext_root_flat + 2.0 * (spec.major_diameter_mm / 2.0 - r_root) * tan30)
    assert ext_root_flat == pytest.approx(p / 6.0, abs=1e-4)
    assert ext_crest_flat == pytest.approx(p / 8.0, abs=1e-3)

    intr = generate_helical_cut_profile_mm(spec, internal=True)
    r_major, zi1 = intr[1]
    _r_major2, zi2 = intr[2]
    int_root_flat = zi2 - zi1
    int_crest_flat = p - (
        int_root_flat + 2.0 * (r_major - spec.internal_minor_diameter_mm / 2.0) * tan30
    )
    assert int_root_flat == pytest.approx(p / 8.0, abs=1e-4)
    assert int_crest_flat == pytest.approx(p / 4.0, abs=1e-3)


def test_helical_profile_shift_tooth_thickness_and_negative_helix_sign() -> None:
    spec = calculate_gear(
        teeth=20,
        module_or_dp=2.0,
        helix_angle_deg=30.0,
        profile_shift=0.5,
    )
    # ISO 53: s_t = mt * (pi/2 + 2 * x * tan(alpha_n))
    assert spec.tooth_thickness_at_pitch_mm == pytest.approx(4.4682, abs=1e-3)
    assert spec.left_hand_helix is False

    neg = calculate_gear(teeth=18, module_or_dp=2.0, helix_angle_deg=-15.0)
    assert neg.helix_angle_deg == pytest.approx(15.0, abs=1e-4)
    assert neg.left_hand_helix is True

    # Pointed gear tooth must not emit duplicate tip vertices
    pointed = calculate_gear(teeth=8, module_or_dp=2.0, profile_shift=1.2)
    perim = generate_involute_profile_mm(pointed, points_per_flank=6)
    for i in range(len(perim)):
        x0, y0 = perim[i]
        x1, y1 = perim[(i + 1) % len(perim)]
        seg_len = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
        assert seg_len > 1e-6


def test_iso_spur_gear_and_din6885_keyway() -> None:
    spec = calculate_gear(
        teeth=24,
        module_or_dp=2.0,
        face_width_mm=12.0,
        standard="ISO",
        bore_diameter_mm=14.0,
        include_keyway=True,
        mating_teeth=48,
    )
    assert spec.standard == "iso_metric_module"
    assert spec.pitch_diameter_mm == pytest.approx(48.0, abs=1e-4)
    assert spec.tip_diameter_mm == pytest.approx(52.0, abs=1e-4)
    assert spec.root_diameter_mm == pytest.approx(43.0, abs=1e-4)
    assert spec.keyway_width_mm == pytest.approx(5.0, abs=1e-4)
    assert spec.keyway_depth_mm == pytest.approx(2.3, abs=1e-4)
    assert spec.mating_center_distance_mm == pytest.approx(72.0, abs=1e-4)
    assert spec.helical_lead_mm is None

    perim = generate_involute_profile_mm(spec, points_per_flank=6)
    assert len(perim) > 24 * 12


def test_ansi_helical_pinion() -> None:
    spec = calculate_gear(
        teeth=18,
        module_or_dp=12.0,
        face_width_mm=12.0,
        standard="ANSI",
        helix_angle_deg=15.0,
    )
    assert spec.standard == "ansi_agma_dp"
    assert spec.normal_module_mm == pytest.approx(25.4 / 12.0, abs=1e-3)
    assert spec.transverse_module_mm > spec.normal_module_mm
    assert spec.helical_lead_mm is not None
    assert spec.helical_lead_mm == pytest.approx(462.46, rel=1e-2)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"teeth": 5, "module_or_dp": 2.0},
        {"teeth": 20, "module_or_dp": 0.0},
        {"teeth": 20, "module_or_dp": 2.0, "backlash_mm": -0.1},
        {"teeth": 20, "module_or_dp": 2.0, "profile_shift": float("nan")},
        {"teeth": 20, "module_or_dp": 2.0, "backlash_mm": float("inf")},
        {"teeth": 20, "module_or_dp": 2.0, "pressure_angle_deg": 40.0},
        {"teeth": 20, "module_or_dp": 2.0, "helix_angle_deg": 50.0},
        {"teeth": 20, "module_or_dp": 2.0, "bore_diameter_mm": 38.0},
        {"teeth": 20, "module_or_dp": 2.0, "bore_diameter_mm": 1.0, "include_keyway": True},
        {"teeth": 20, "module_or_dp": 2.0, "standard": "UNKNOWN"},
    ],
)
def test_invalid_gear_params_rejected(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        calculate_gear(**kwargs)  # type: ignore[arg-type]


def test_involute_points_per_flank_bounds_enforced() -> None:
    spec = calculate_gear(teeth=20, module_or_dp=2.0)
    with pytest.raises(ValueError):
        generate_involute_profile_mm(spec, points_per_flank=2)
    with pytest.raises(ValueError):
        generate_involute_profile_mm(spec, points_per_flank=30)

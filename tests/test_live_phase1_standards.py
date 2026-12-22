"""Live headless FreeCAD tests for ISO/ANSI 3D threads and involute gears."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from automaton_freecad.bridge import FreeCADBridge
from automaton_freecad.discovery import discover_freecad_cmd
from automaton_freecad.engineering import (
    calculate_gear,
    generate_helical_cut_profile_mm,
    generate_involute_profile_mm,
    resolve_thread,
)
from automaton_freecad.protocol import (
    BoundingBoxResult,
    DocumentSummary,
    ExportModelResult,
    FeatureOperationResult,
    GeometryCheckResult,
    ViewportCaptureResult,
)


def _require_freecad() -> None:
    inst = discover_freecad_cmd()
    live_required = os.environ.get("AUTOMATON_FREECAD_LIVE_TESTS") == "1"
    if inst is None:
        if live_required:
            pytest.fail("AUTOMATON_FREECAD_LIVE_TESTS=1 is set, but FreeCADCmd could not be found.")
        pytest.skip("FreeCADCmd not installed (set AUTOMATON_FREECAD_LIVE_TESTS=1 to require).")


@pytest.mark.live_freecad
def test_live_external_iso_m12_thread() -> None:
    _require_freecad()
    spec = resolve_thread("M12x1.75")
    profile = generate_helical_cut_profile_mm(spec, internal=False, axial_start_mm=0.0)
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "ExtThreadDoc"}))
        shaft = FeatureOperationResult.model_validate(
            bridge.call(
                "extrude_cylinder",
                {
                    "radius_mm": spec.major_diameter_mm / 2.0,
                    "height_mm": 20.0,
                    "body_name": "BoltShaft",
                    "document_name": doc.name,
                },
            )
        )
        v_blank = shaft.verification.volume_mm3
        threaded = bridge.call(
            "create_thread",
            {
                "designation": spec.designation,
                "profile_rz_mm": [[r, z] for r, z in profile],
                "pitch_mm": spec.pitch_mm,
                "thread_length_mm": 14.0,
                "internal": False,
                "left_handed": False,
                "body_name": shaft.body_name,
                "document_name": doc.name,
            },
        )
        assert threaded["verification"]["valid"] is True
        assert threaded["verification"]["volume_mm3"] < v_blank
        chk = GeometryCheckResult.model_validate(
            bridge.call(
                "check_geometry",
                {"body_name": shaft.body_name, "document_name": doc.name, "run_bop_check": True},
            )
        )
        assert chk.valid is True
        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_live_internal_ansi_quarter20_thread() -> None:
    _require_freecad()
    spec = resolve_thread("1/4-20 UNC")
    profile = generate_helical_cut_profile_mm(spec, internal=True, axial_start_mm=0.0)
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "IntThreadDoc"}))
        blank_sk = bridge.call(
            "create_sketch",
            {
                "body_name": "HexNut",
                "sketch_name": "NutProfile",
                "document_name": doc.name,
                "shapes": [
                    {"kind": "polygon", "sides": 6, "radius_mm": 6.4},
                    {"kind": "circle", "radius_mm": spec.internal_minor_diameter_mm / 2.0},
                ],
            },
        )
        nut = FeatureOperationResult.model_validate(
            bridge.call(
                "extrude_from_sketch",
                {
                    "sketch_name": blank_sk["sketch_name"],
                    "length_mm": 8.0,
                    "body_name": "HexNut",
                    "document_name": doc.name,
                },
            )
        )
        v_blank = nut.verification.volume_mm3
        threaded = bridge.call(
            "create_thread",
            {
                "designation": spec.designation,
                "profile_rz_mm": [[r, z] for r, z in profile],
                "pitch_mm": spec.pitch_mm,
                "thread_length_mm": 6.0,
                "internal": True,
                "left_handed": False,
                "body_name": "HexNut",
                "document_name": doc.name,
            },
        )
        assert threaded["verification"]["valid"] is True
        assert threaded["verification"]["volume_mm3"] < v_blank
        chk = GeometryCheckResult.model_validate(
            bridge.call(
                "check_geometry",
                {"body_name": "HexNut", "document_name": doc.name, "run_bop_check": True},
            )
        )
        assert chk.valid is True
        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_live_iso_spur_gear_and_ansi_helical_pinion(tmp_path: Path) -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "GearDoc"}))

        # 1. ISO 53 Spur Gear Z=24, m=2.0, fw=12 + Ø14 bore + DIN 6885 keyway
        spur_spec = calculate_gear(
            teeth=24,
            module_or_dp=2.0,
            face_width_mm=12.0,
            standard="ISO",
            bore_diameter_mm=14.0,
            include_keyway=True,
        )
        spur_perim = generate_involute_profile_mm(spur_spec, points_per_flank=6)
        spur = bridge.call(
            "create_gear",
            {
                "perimeter_xy_mm": [[x, y] for x, y in spur_perim],
                "face_width_mm": spur_spec.face_width_mm,
                "helical_lead_mm": spur_spec.helical_lead_mm,
                "left_hand_helix": spur_spec.left_hand_helix,
                "bore_diameter_mm": spur_spec.bore_diameter_mm,
                "keyway_width_mm": spur_spec.keyway_width_mm,
                "keyway_depth_mm": spur_spec.keyway_depth_mm,
                "body_name": "SpurGear",
                "document_name": doc.name,
            },
        )
        assert spur["verification"]["valid"] is True
        spur_chk = GeometryCheckResult.model_validate(
            bridge.call(
                "check_geometry",
                {"body_name": "SpurGear", "document_name": doc.name, "run_bop_check": True},
            )
        )
        assert spur_chk.valid is True
        bbox = BoundingBoxResult.model_validate(
            bridge.call("get_bounding_box", {"body_name": "SpurGear", "document_name": doc.name})
        )
        assert bbox.size_mm[0] == pytest.approx(spur_spec.tip_diameter_mm, abs=0.5)
        assert bbox.size_mm[2] == pytest.approx(12.0, abs=1e-3)

        step_path = tmp_path / "spur_gear.step"
        exported = ExportModelResult.model_validate(
            bridge.call(
                "export_model",
                {
                    "output_path": str(step_path),
                    "document_name": doc.name,
                    "object_name": "SpurGear",
                },
            )
        )
        assert exported.size_bytes > 1000

        # 2. ANSI/AGMA Helical Pinion Z=18, DP=12, beta=15 deg, fw=12
        hel_spec = calculate_gear(
            teeth=18,
            module_or_dp=12.0,
            face_width_mm=12.0,
            standard="ANSI",
            helix_angle_deg=15.0,
        )
        hel_perim = generate_involute_profile_mm(hel_spec, points_per_flank=5)
        hel = bridge.call(
            "create_gear",
            {
                "perimeter_xy_mm": [[x, y] for x, y in hel_perim],
                "face_width_mm": hel_spec.face_width_mm,
                "helical_lead_mm": hel_spec.helical_lead_mm,
                "left_hand_helix": hel_spec.left_hand_helix,
                "body_name": "HelicalPinion",
                "document_name": doc.name,
            },
        )
        assert hel["verification"]["valid"] is True
        hel_chk = GeometryCheckResult.model_validate(
            bridge.call(
                "check_geometry",
                {"body_name": "HelicalPinion", "document_name": doc.name, "run_bop_check": True},
            )
        )
        assert hel_chk.valid is True
        hel_bbox = BoundingBoxResult.model_validate(
            bridge.call(
                "get_bounding_box", {"body_name": "HelicalPinion", "document_name": doc.name}
            )
        )
        assert hel_bbox.size_mm[2] == pytest.approx(12.0, abs=1e-3)

        png_path = tmp_path / "helical_pinion.png"
        shot = ViewportCaptureResult.model_validate(
            bridge.call(
                "capture_viewport",
                {
                    "output_path": str(png_path),
                    "view": "isometric",
                    "width": 320,
                    "height": 240,
                    "body_name": "HelicalPinion",
                    "document_name": doc.name,
                },
            )
        )
        assert shot.size_bytes > 500
        from test_live_phase1_solids import _assert_png_has_shaded_geometry

        _assert_png_has_shaded_geometry(png_path)
        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()

"""Live headless FreeCAD tests for Phase 5 Sheet Metal II (Issue #24)."""

from __future__ import annotations

import math
import os
from pathlib import Path

import pytest

from automaton_freecad.bridge import FreeCADBridge
from automaton_freecad.discovery import discover_freecad_cmd
from automaton_freecad.protocol import (
    BridgeError,
    DocumentSummary,
    FlatPatternDxfResult,
    GeometryCheckResult,
    SheetMetalCapabilitiesResult,
    SheetMetalResult,
)


def _require_freecad() -> None:
    inst = discover_freecad_cmd()
    live_required = os.environ.get("AUTOMATON_FREECAD_LIVE_TESTS") == "1"
    if inst is None:
        if live_required:
            pytest.fail("AUTOMATON_FREECAD_LIVE_TESTS=1 is set, but FreeCADCmd could not be found.")
        pytest.skip("FreeCADCmd not installed (set AUTOMATON_FREECAD_LIVE_TESTS=1 to require).")


@pytest.mark.live_freecad
def test_live_sheet_metal_capabilities_and_cutouts_on_all_walls(tmp_path: Path) -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        caps = SheetMetalCapabilitiesResult.model_validate(
            bridge.call("sheet_metal_capabilities", {})
        )
        assert caps.default_backend == "native"
        assert "cutout" in caps.native_operations
        assert "jog" in caps.native_operations
        assert "bend_relief" in caps.native_operations
        assert "multi_flange" in caps.native_operations

        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "SmCutDoc"}))
        base = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_base_wall",
                {
                    "length_mm": 120.0,
                    "width_mm": 80.0,
                    "thickness_mm": 2.0,
                    "bend_radius_mm": 2.0,
                    "k_factor": 0.40,
                    "body_name": "Enclosure",
                    "document_name": doc.name,
                },
            )
        )
        assert base.verification.valid is True
        assert base.backend_used == "native"

        # Add flange on +X and 180-deg hem on +Y
        SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_flange",
                {
                    "edge_side": "+X",
                    "flange_length_mm": 30.0,
                    "bend_angle_deg": 90.0,
                    "body_name": "Enclosure",
                    "document_name": doc.name,
                },
            )
        )
        hem = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_hem",
                {
                    "edge_side": "+Y",
                    "hem_length_mm": 18.0,
                    "body_name": "Enclosure",
                    "document_name": doc.name,
                },
            )
        )
        vol_before_cuts = hem.verification.volume_mm3

        # 1. Circle cutout on base
        c1 = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_cutout",
                {
                    "shape": "circle",
                    "target_wall": "base",
                    "center_u_mm": 30.0,
                    "center_v_mm": 40.0,
                    "diameter_mm": 12.0,
                    "body_name": "Enclosure",
                    "document_name": doc.name,
                },
            )
        )
        assert c1.verification.valid is True
        assert c1.cutout_count == 1
        expected_c1_vol = math.pi * 6.0**2 * 2.0
        assert (vol_before_cuts - c1.verification.volume_mm3) == pytest.approx(
            expected_c1_vol, rel=1e-2
        )

        # 2. Rounded rectangle cutout on base (rotated 15 deg)
        c2 = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_cutout",
                {
                    "shape": "rectangle",
                    "target_wall": "base",
                    "center_u_mm": 70.0,
                    "center_v_mm": 35.0,
                    "width_mm": 20.0,
                    "height_mm": 12.0,
                    "corner_radius_mm": 2.0,
                    "angle_deg": 15.0,
                    "body_name": "Enclosure",
                    "document_name": doc.name,
                },
            )
        )
        assert c2.verification.valid is True
        assert c2.cutout_count == 2

        # 3. Slot cutout on +X flange
        c3 = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_cutout",
                {
                    "shape": "slot",
                    "target_wall": "+X",
                    "center_u_mm": 15.0,
                    "center_v_mm": 40.0,
                    "slot_length_mm": 18.0,
                    "slot_width_mm": 6.0,
                    "angle_deg": 90.0,
                    "body_name": "Enclosure",
                    "document_name": doc.name,
                },
            )
        )
        assert c3.verification.valid is True
        assert c3.cutout_count == 3

        # 4. Circle cutout on 180° hem (+Y): must cut ONLY the hem wall, NOT the base plate!
        c4 = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_cutout",
                {
                    "shape": "circle",
                    "target_wall": "+Y",
                    "center_u_mm": 9.0,
                    "center_v_mm": 60.0,
                    "diameter_mm": 8.0,
                    "body_name": "Enclosure",
                    "document_name": doc.name,
                },
            )
        )
        assert c4.verification.valid is True
        assert c4.cutout_count == 4
        # Removed volume must equal ONE thickness (2 mm), NOT two (4 mm)!
        expected_hem_cut_vol = math.pi * 4.0**2 * 2.0
        assert (c3.verification.volume_mm3 - c4.verification.volume_mm3) == pytest.approx(
            expected_hem_cut_vol, rel=1e-2
        )

        # Reject cutout intruding into bend zone (u < 0)
        with pytest.raises(BridgeError, match="outside wall bounds"):
            bridge.call(
                "sheet_metal_cutout",
                {
                    "shape": "circle",
                    "target_wall": "+X",
                    "center_u_mm": 2.0,
                    "center_v_mm": 40.0,
                    "diameter_mm": 8.0,
                    "body_name": "Enclosure",
                    "document_name": doc.name,
                },
            )

        chk = GeometryCheckResult.model_validate(
            bridge.call(
                "check_geometry",
                {"body_name": "Enclosure", "document_name": doc.name, "run_bop_check": True},
            )
        )
        assert chk.valid is True

        dxf_path = tmp_path / "enclosure_cutouts.dxf"
        dxf = FlatPatternDxfResult.model_validate(
            bridge.call(
                "export_flat_pattern_dxf",
                {
                    "output_path": str(dxf_path),
                    "body_name": "Enclosure",
                    "document_name": doc.name,
                },
            )
        )
        assert dxf.cutout_count == 4
        content = dxf_path.read_text(encoding="ascii")
        assert "LAYER\n70\n3\n" in content
        assert "\nCUTOUTS\n" in content
        assert "\nCIRCLE\n8\nCUTOUTS\n" in content
        # Slot semicircle bulge 42 = 1.000000
        assert "\n42\n1.000000\n" in content
        # Rounded rectangle quarter-arc bulge 42 = 0.414214
        assert "\n42\n0.414214\n" in content

        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_live_sheet_metal_jog_and_cutout_on_jog_tab(tmp_path: Path) -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "SmJogDoc"}))
        t = 2.0
        r = 2.0
        k = 0.40
        bridge.call(
            "sheet_metal_base_wall",
            {
                "length_mm": 80.0,
                "width_mm": 50.0,
                "thickness_mm": t,
                "bend_radius_mm": r,
                "k_factor": k,
                "body_name": "JogPart",
                "document_name": doc.name,
            },
        )

        # Reject H < H_min = (2*R + t)*(1 - cos(90)) = 6.0 mm
        with pytest.raises(BridgeError, match=r"H_min=6\.0000"):
            bridge.call(
                "sheet_metal_jog",
                {
                    "edge_side": "+X",
                    "jog_height_mm": 5.0,
                    "jog_length_mm": 20.0,
                    "bend_angle_deg": 90.0,
                    "body_name": "JogPart",
                    "document_name": doc.name,
                },
            )

        # Valid 90-deg jog in +Z with H=12 mm -> L_web = 6.0 mm
        j1 = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_jog",
                {
                    "edge_side": "+X",
                    "jog_height_mm": 12.0,
                    "jog_length_mm": 20.0,
                    "bend_angle_deg": 90.0,
                    "direction": "+Z",
                    "body_name": "JogPart",
                    "document_name": doc.name,
                },
            )
        )
        assert j1.verification.valid is True
        assert j1.operation == "jog"
        assert j1.verification.bounding_box_mm is not None
        assert j1.verification.bounding_box_mm.z_max == pytest.approx(14.0, abs=0.05)

        # Exact H_min boundary (L_web == 0) 45-deg jog in -Z
        h_min_45 = (2.0 * r + t) * (1.0 - math.cos(math.radians(45.0)))
        j2 = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_jog",
                {
                    "edge_side": "-X",
                    "jog_height_mm": h_min_45,
                    "jog_length_mm": 15.0,
                    "bend_angle_deg": 45.0,
                    "direction": "-Z",
                    "body_name": "JogPart",
                    "document_name": doc.name,
                },
            )
        )
        assert j2.verification.valid is True

        # Cutout on jog tab "jog:+X" (+Z) and "jog:-X" (-Z)
        c_jog = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_cutout",
                {
                    "shape": "circle",
                    "target_wall": "jog:+X",
                    "center_u_mm": 10.0,
                    "center_v_mm": 25.0,
                    "diameter_mm": 6.0,
                    "body_name": "JogPart",
                    "document_name": doc.name,
                },
            )
        )
        assert c_jog.verification.valid is True
        assert c_jog.cutout_count == 1

        c_jog_neg = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_cutout",
                {
                    "shape": "circle",
                    "target_wall": "jog:-X",
                    "center_u_mm": 7.5,
                    "center_v_mm": 25.0,
                    "diameter_mm": 5.0,
                    "body_name": "JogPart",
                    "document_name": doc.name,
                },
            )
        )
        assert c_jog_neg.verification.valid is True
        assert c_jog_neg.cutout_count == 2
        assert (c_jog.verification.volume_mm3 - c_jog_neg.verification.volume_mm3) == pytest.approx(
            math.pi * 2.5**2 * t, rel=1e-2
        )

        # Degenerate slot (length == width + 1e-8) must be rejected
        with pytest.raises(BridgeError, match="slot_length_mm"):
            bridge.call(
                "sheet_metal_cutout",
                {
                    "shape": "slot",
                    "target_wall": "base",
                    "center_u_mm": 40.0,
                    "center_v_mm": 25.0,
                    "slot_length_mm": 6.0 + 1e-8,
                    "slot_width_mm": 6.0,
                    "body_name": "JogPart",
                    "document_name": doc.name,
                },
            )

        chk = GeometryCheckResult.model_validate(
            bridge.call(
                "check_geometry",
                {"body_name": "JogPart", "document_name": doc.name, "run_bop_check": True},
            )
        )
        assert chk.valid is True

        dxf_path = tmp_path / "jog_flat.dxf"
        dxf = FlatPatternDxfResult.model_validate(
            bridge.call(
                "export_flat_pattern_dxf",
                {
                    "output_path": str(dxf_path),
                    "body_name": "JogPart",
                    "document_name": doc.name,
                },
            )
        )
        ba90 = math.radians(90.0) * (r + k * t)
        ba45 = math.radians(45.0) * (r + k * t)
        assert dxf.bend_count == 4
        assert dxf.cutout_count == 2
        assert dxf.flat_length_mm == pytest.approx(
            80.0 + (2.0 * ba90 + 6.0 + 20.0) + (2.0 * ba45 + 0.0 + 15.0), rel=1e-4
        )

        pos_x_lines = [bl for bl in dxf.bend_lines if bl.edge_side == "+X"]
        neg_x_lines = [bl for bl in dxf.bend_lines if bl.edge_side == "-X"]
        assert [bl.bend_direction for bl in pos_x_lines] == ["UP", "DOWN"]
        assert [bl.bend_direction for bl in neg_x_lines] == ["DOWN", "UP"]

        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_live_sheet_metal_multi_flange_and_reliefs(tmp_path: Path) -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "SmMultiDoc"}))
        bridge.call(
            "sheet_metal_base_wall",
            {
                "length_mm": 100.0,
                "width_mm": 80.0,
                "thickness_mm": 2.0,
                "bend_radius_mm": 2.0,
                "k_factor": 0.40,
                "body_name": "Tray",
                "document_name": doc.name,
            },
        )

        # Reject duplicate edges
        with pytest.raises(BridgeError, match="unique sides"):
            bridge.call(
                "sheet_metal_multi_flange",
                {
                    "edge_sides": ["+X", "+X"],
                    "flange_length_mm": 20.0,
                    "body_name": "Tray",
                    "document_name": doc.name,
                },
            )

        # 4-sided tray with round shared-corner reliefs
        mf = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_multi_flange",
                {
                    "edge_sides": ["+X", "-X", "+Y", "-Y"],
                    "flange_length_mm": 20.0,
                    "bend_angle_deg": 90.0,
                    "corner_gap_mm": 1.0,
                    "relief_type": "round",
                    "body_name": "Tray",
                    "document_name": doc.name,
                },
            )
        )
        assert mf.verification.valid is True
        assert mf.bend_count == 4
        assert mf.relief_count == 4

        chk = GeometryCheckResult.model_validate(
            bridge.call(
                "check_geometry",
                {"body_name": "Tray", "document_name": doc.name, "run_bop_check": True},
            )
        )
        assert chk.valid is True

        dxf_path = tmp_path / "tray_round.dxf"
        dxf = FlatPatternDxfResult.model_validate(
            bridge.call(
                "export_flat_pattern_dxf",
                {
                    "output_path": str(dxf_path),
                    "body_name": "Tray",
                    "document_name": doc.name,
                },
            )
        )
        assert dxf.relief_count == 4
        content = dxf_path.read_text(encoding="ascii")
        # Concave quarter-arc bulge at shared round corners
        assert "\n42\n-0.414214\n" in content

        # Reject cutout overlapping a corner relief zone (corner (0, 0) has relief radius 4 mm)
        with pytest.raises(BridgeError, match="overlaps"):
            bridge.call(
                "sheet_metal_cutout",
                {
                    "shape": "circle",
                    "target_wall": "base",
                    "center_u_mm": 4.0,
                    "center_v_mm": 4.0,
                    "diameter_mm": 6.0,
                    "body_name": "Tray",
                    "document_name": doc.name,
                },
            )

        # Partial flange + retroactive rectangular relief + overbend > 90° adjacent clearance
        bridge.call(
            "sheet_metal_base_wall",
            {
                "length_mm": 100.0,
                "width_mm": 60.0,
                "thickness_mm": 2.0,
                "bend_radius_mm": 2.0,
                "k_factor": 0.40,
                "body_name": "Bracket",
                "document_name": doc.name,
            },
        )
        p_fl = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_flange",
                {
                    "edge_side": "+X",
                    "flange_length_mm": 25.0,
                    "bend_angle_deg": 135.0,
                    "start_inset_mm": 8.0,
                    "end_inset_mm": 8.0,
                    "body_name": "Bracket",
                    "document_name": doc.name,
                },
            )
        )
        assert p_fl.verification.valid is True

        rel = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_bend_relief",
                {
                    "relief_type": "rectangular",
                    "edge_side": "+X",
                    "corners": "both",
                    "relief_width_mm": 3.0,
                    "relief_depth_mm": 4.0,
                    "body_name": "Bracket",
                    "document_name": doc.name,
                },
            )
        )
        assert rel.verification.valid is True
        assert rel.relief_count == 2
        assert rel.verification.volume_mm3 < p_fl.verification.volume_mm3

        # Adjacent overbend flange on +Y must auto-clear without colliding
        adj = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_flange",
                {
                    "edge_side": "+Y",
                    "flange_length_mm": 20.0,
                    "bend_angle_deg": 120.0,
                    "body_name": "Bracket",
                    "document_name": doc.name,
                },
            )
        )
        assert adj.verification.valid is True
        chk2 = GeometryCheckResult.model_validate(
            bridge.call(
                "check_geometry",
                {"body_name": "Bracket", "document_name": doc.name, "run_bop_check": True},
            )
        )
        assert chk2.valid is True

        # Reject missing addon when explicitly requested
        with pytest.raises(BridgeError):
            bridge.call(
                "sheet_metal_flange",
                {
                    "edge_side": "-Y",
                    "flange_length_mm": 15.0,
                    "backend": "sheetmetal_addon",
                    "body_name": "Bracket",
                    "document_name": doc.name,
                },
            )

        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_live_sheet_metal_audit_regressions_reliefs_and_rotated_cutouts(
    tmp_path: Path,
) -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "SmAuditDoc"}))
        t = 2.0
        bridge.call(
            "sheet_metal_base_wall",
            {
                "length_mm": 100.0,
                "width_mm": 60.0,
                "thickness_mm": t,
                "bend_radius_mm": 2.0,
                "k_factor": 0.40,
                "body_name": "ReliefPart",
                "document_name": doc.name,
            },
        )

        # Partial flange with start_inset=8, end_inset=8
        p_fl = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_flange",
                {
                    "edge_side": "+X",
                    "flange_length_mm": 20.0,
                    "bend_angle_deg": 90.0,
                    "start_inset_mm": 8.0,
                    "end_inset_mm": 8.0,
                    "body_name": "ReliefPart",
                    "document_name": doc.name,
                },
            )
        )
        assert p_fl.verification.valid is True

        # Reject explicit relief_width_mm exceeding non-zero start_inset_mm
        with pytest.raises(BridgeError, match="exceeds start_inset_mm"):
            bridge.call(
                "sheet_metal_bend_relief",
                {
                    "relief_type": "rectangular",
                    "edge_side": "+X",
                    "corners": "start",
                    "relief_width_mm": 10.0,
                    "relief_depth_mm": 4.0,
                    "body_name": "ReliefPart",
                    "document_name": doc.name,
                },
            )

        # Retroactive rectangular relief: exact removed volume = 2 * (w * d * t)
        w_rel, d_rel = 4.0, 5.0
        r_rect = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_bend_relief",
                {
                    "relief_type": "rectangular",
                    "edge_side": "+X",
                    "corners": "both",
                    "relief_width_mm": w_rel,
                    "relief_depth_mm": d_rel,
                    "body_name": "ReliefPart",
                    "document_name": doc.name,
                },
            )
        )
        assert r_rect.verification.valid is True
        assert (p_fl.verification.volume_mm3 - r_rect.verification.volume_mm3) == pytest.approx(
            2.0 * w_rel * d_rel * t, rel=1e-3
        )

        # Cutout overlapping single-flange relief notch ([95, 100] x [4, 8]) must be rejected
        with pytest.raises(BridgeError, match="overlaps"):
            bridge.call(
                "sheet_metal_cutout",
                {
                    "shape": "circle",
                    "target_wall": "base",
                    "center_u_mm": 94.0,
                    "center_v_mm": 6.0,
                    "diameter_mm": 6.0,
                    "body_name": "ReliefPart",
                    "document_name": doc.name,
                },
            )

        # Switching rectangular -> round (semicircular cap, 0.5*w <= d_r) increases volume & works!
        r_round = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_bend_relief",
                {
                    "relief_type": "round",
                    "edge_side": "+X",
                    "corners": "both",
                    "relief_width_mm": w_rel,
                    "relief_depth_mm": d_rel,
                    "body_name": "ReliefPart",
                    "document_name": doc.name,
                },
            )
        )
        assert r_round.verification.valid is True
        assert r_round.verification.volume_mm3 > r_rect.verification.volume_mm3
        dxf_semi = tmp_path / "relief_semi.dxf"
        FlatPatternDxfResult.model_validate(
            bridge.call(
                "export_flat_pattern_dxf",
                {
                    "output_path": str(dxf_semi),
                    "body_name": "ReliefPart",
                    "document_name": doc.name,
                },
            )
        )
        # Semicircular end cap bulge = -1.000000 matching 3D geometry
        assert "\n42\n-1.000000\n" in dxf_semi.read_text(encoding="ascii")

        # Switching round -> obround with 0.5*w > d_r emits quarter-arc fillets (-0.414214)
        r_ob = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_bend_relief",
                {
                    "relief_type": "obround",
                    "edge_side": "+X",
                    "corners": "both",
                    "relief_width_mm": 6.0,
                    "relief_depth_mm": 2.0,
                    "body_name": "ReliefPart",
                    "document_name": doc.name,
                },
            )
        )
        assert r_ob.verification.valid is True
        dxf_ob = tmp_path / "relief_ob.dxf"
        FlatPatternDxfResult.model_validate(
            bridge.call(
                "export_flat_pattern_dxf",
                {
                    "output_path": str(dxf_ob),
                    "body_name": "ReliefPart",
                    "document_name": doc.name,
                },
            )
        )
        assert "\n42\n-0.414214\n" in dxf_ob.read_text(encoding="ascii")

        # Switching obround -> tear relief succeeds even though volume increases
        r_tear = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_bend_relief",
                {
                    "relief_type": "tear",
                    "edge_side": "+X",
                    "corners": "both",
                    "relief_depth_mm": 3.0,
                    "body_name": "ReliefPart",
                    "document_name": doc.name,
                },
            )
        )
        assert r_tear.verification.valid is True
        assert r_tear.verification.volume_mm3 > r_ob.verification.volume_mm3

        # Rotated rectangle cutout removed volume + rotated AABB rejection
        vol_before_rot = r_tear.verification.volume_mm3
        rot_cut = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_cutout",
                {
                    "shape": "rectangle",
                    "target_wall": "base",
                    "center_u_mm": 50.0,
                    "center_v_mm": 30.0,
                    "width_mm": 20.0,
                    "height_mm": 10.0,
                    "angle_deg": 45.0,
                    "body_name": "ReliefPart",
                    "document_name": doc.name,
                },
            )
        )
        assert rot_cut.verification.valid is True
        assert (vol_before_rot - rot_cut.verification.volume_mm3) == pytest.approx(
            20.0 * 10.0 * t, rel=1e-3
        )
        # Unrotated fits (half-height=5 < 8), but 45° rotated AABB exceeds v=0 edge!
        with pytest.raises(BridgeError, match="outside wall bounds"):
            bridge.call(
                "sheet_metal_cutout",
                {
                    "shape": "rectangle",
                    "target_wall": "base",
                    "center_u_mm": 50.0,
                    "center_v_mm": 8.0,
                    "width_mm": 20.0,
                    "height_mm": 10.0,
                    "angle_deg": 45.0,
                    "body_name": "ReliefPart",
                    "document_name": doc.name,
                },
            )

        chk = GeometryCheckResult.model_validate(
            bridge.call(
                "check_geometry",
                {"body_name": "ReliefPart", "document_name": doc.name, "run_bop_check": True},
            )
        )
        assert chk.valid is True

        # Conflicting shared-corner explicit reliefs must be rejected cleanly
        bridge.call(
            "sheet_metal_base_wall",
            {
                "length_mm": 80.0,
                "width_mm": 60.0,
                "thickness_mm": 2.0,
                "bend_radius_mm": 2.0,
                "k_factor": 0.40,
                "body_name": "ConflictPart",
                "document_name": doc.name,
            },
        )
        bridge.call(
            "sheet_metal_multi_flange",
            {
                "edge_sides": ["+X", "+Y"],
                "flange_length_mm": 15.0,
                "body_name": "ConflictPart",
                "document_name": doc.name,
            },
        )
        bridge.call(
            "sheet_metal_bend_relief",
            {
                "relief_type": "rectangular",
                "edge_side": "+X",
                "corners": "end",
                "body_name": "ConflictPart",
                "document_name": doc.name,
            },
        )
        with pytest.raises(BridgeError, match="Conflicting explicit relief_type"):
            bridge.call(
                "sheet_metal_bend_relief",
                {
                    "relief_type": "round",
                    "edge_side": "+Y",
                    "corners": "start",
                    "body_name": "ConflictPart",
                    "document_name": doc.name,
                },
            )

        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()

"""Live headless FreeCAD tests for Phase 2 Batch 1: Assembly & Sheet Metal."""

from __future__ import annotations

import math
import os
from pathlib import Path

import pytest

from automaton_freecad.bridge import FreeCADBridge
from automaton_freecad.discovery import discover_freecad_cmd
from automaton_freecad.protocol import (
    AddComponentResult,
    AssemblyResult,
    BomResult,
    ComponentSummary,
    DocumentSummary,
    ExportModelResult,
    FaceInfo,
    FlatPatternDxfResult,
    GeometryCheckResult,
    GroundResult,
    InterferenceCheckResult,
    JointResult,
    SheetMetalResult,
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
def test_live_assembly_ground_joint_interference_and_bom() -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "AsmDoc"}))
        bridge.call(
            "extrude_box",
            {
                "length_mm": 40.0,
                "width_mm": 40.0,
                "height_mm": 10.0,
                "body_name": "BaseBlock",
                "document_name": doc.name,
            },
        )
        bridge.call(
            "extrude_box",
            {
                "length_mm": 20.0,
                "width_mm": 20.0,
                "height_mm": 10.0,
                "body_name": "TopBlock",
                "document_name": doc.name,
            },
        )

        asm = AssemblyResult.model_validate(
            bridge.call("new_assembly", {"name": "GearboxAsm", "document_name": doc.name})
        )
        c_base = AddComponentResult.model_validate(
            bridge.call(
                "add_component",
                {
                    "source_object": "BaseBlock",
                    "assembly_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        c_top = AddComponentResult.model_validate(
            bridge.call(
                "add_component",
                {
                    "source_object": "TopBlock",
                    "position_mm": [100.0, 100.0, 100.0],
                    "assembly_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        ground = GroundResult.model_validate(
            bridge.call(
                "ground_component",
                {
                    "component_name": c_base.component_name,
                    "assembly_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        assert ground.grounded is True

        base_top_face = FaceInfo.model_validate(
            bridge.call(
                "query_faces",
                {
                    "body_name": "BaseBlock",
                    "document_name": doc.name,
                    "normal_axis": "+Z",
                },
            )[0]
        )
        top_bot_face = FaceInfo.model_validate(
            bridge.call(
                "query_faces",
                {
                    "body_name": "TopBlock",
                    "document_name": doc.name,
                    "normal_axis": "-Z",
                },
            )[0]
        )

        joint = JointResult.model_validate(
            bridge.call(
                "add_joint",
                {
                    "component1": c_base.component_name,
                    "component2": c_top.component_name,
                    "element1": base_top_face.name,
                    "element2": top_bot_face.name,
                    "joint_type": "Fixed",
                    "flip": True,
                    "assembly_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        assert joint.solve_status == 0
        # TopBlock (20x20x10) must sit flush centered on BaseBlock (40x40x10) -> [10, 10, 10]
        assert joint.component2_position_mm == pytest.approx([10.0, 10.0, 10.0], abs=0.1)

        # Touching faces must NOT report volumetric interference
        touch_check = InterferenceCheckResult.model_validate(
            bridge.call(
                "check_interference",
                {"assembly_name": asm.assembly_name, "document_name": doc.name},
            )
        )
        assert touch_check.has_interference is False

        # Move an unconstrained TopBlock link to (10, 10, 5) -> 20x20x5 = 2000 mm^3 overlap
        c_overlap = AddComponentResult.model_validate(
            bridge.call(
                "add_component",
                {
                    "source_object": "TopBlock",
                    "use_link": True,
                    "position_mm": [80.0, 0.0, 0.0],
                    "assembly_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        moved = ComponentSummary.model_validate(
            bridge.call(
                "set_component_transform",
                {
                    "component_name": c_overlap.component_name,
                    "position_mm": [10.0, 10.0, 5.0],
                    "assembly_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        assert moved.position_mm == pytest.approx([10.0, 10.0, 5.0], abs=1e-3)

        overlap_check = InterferenceCheckResult.model_validate(
            bridge.call(
                "check_interference",
                {"assembly_name": asm.assembly_name, "document_name": doc.name},
            )
        )
        assert overlap_check.has_interference is True
        base_overlap = next(
            p
            for p in overlap_check.interferences
            if {p.component1, p.component2} == {c_base.component_name, c_overlap.component_name}
        )
        assert base_overlap.overlap_volume_mm3 == pytest.approx(2000.0, rel=1e-3)

        # Verify grouped BOM (1 BaseBlock + 2 TopBlock instances)
        bom = BomResult.model_validate(
            bridge.call(
                "extract_bom",
                {
                    "density_g_cm3": 7.85,
                    "assembly_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        assert bom.total_components == 3
        assert bom.unique_parts == 2
        top_item = next(i for i in bom.items if i.part_name == "TopBlock")
        assert top_item.quantity == 2
        assert top_item.unit_mass_grams == pytest.approx(4000.0 * 7.85 / 1000.0, rel=1e-3)

        # Partial transform must preserve existing rotation (H3)
        bridge.call(
            "extrude_box",
            {
                "length_mm": 20.0,
                "width_mm": 10.0,
                "height_mm": 5.0,
                "body_name": "RectBar",
                "document_name": doc.name,
            },
        )
        c_bar = AddComponentResult.model_validate(
            bridge.call(
                "add_component",
                {
                    "source_object": "RectBar",
                    "rotation_deg": [0.0, 0.0, 90.0],
                    "assembly_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        moved_bar = ComponentSummary.model_validate(
            bridge.call(
                "set_component_transform",
                {
                    "component_name": c_bar.component_name,
                    "position_mm": [50.0, 60.0, 0.0],
                    "assembly_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        assert moved_bar.position_mm == pytest.approx([50.0, 60.0, 0.0], abs=1e-3)
        bb = moved_bar.bounding_box_mm
        assert (bb.x_max - bb.x_min) == pytest.approx(10.0, abs=0.1)
        assert (bb.y_max - bb.y_min) == pytest.approx(20.0, abs=0.1)

        # Jointing an App::Link whose source body is moved must invert source placement (H1)
        bridge.call(
            "extrude_box",
            {
                "length_mm": 10.0,
                "width_mm": 10.0,
                "height_mm": 10.0,
                "origin_mm": [50.0, 30.0, 20.0],
                "body_name": "MovedCube",
                "document_name": doc.name,
            },
        )
        c_moved_link = AddComponentResult.model_validate(
            bridge.call(
                "add_component",
                {
                    "source_object": "MovedCube",
                    "use_link": True,
                    "position_mm": [0.0, 0.0, 100.0],
                    "assembly_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        moved_bot = FaceInfo.model_validate(
            bridge.call(
                "query_faces",
                {"body_name": "MovedCube", "document_name": doc.name, "normal_axis": "-Z"},
            )[0]
        )
        link_joint = JointResult.model_validate(
            bridge.call(
                "add_joint",
                {
                    "component1": c_base.component_name,
                    "component2": c_moved_link.component_name,
                    "element1": base_top_face.name,
                    "element2": moved_bot.name,
                    "joint_type": "Fixed",
                    "flip": True,
                    "assembly_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        assert link_joint.solve_status == 0
        # World center of MovedCube top/bottom sits at base center (20, 20, 10)
        link_comp = next(
            c
            for c in bridge.call(
                "list_components", {"assembly_name": asm.assembly_name, "document_name": doc.name}
            )
            if c["name"] == c_moved_link.component_name
        )
        lbb = link_comp["bounding_box_mm"]
        assert lbb["z_min"] == pytest.approx(10.0, abs=0.1)
        assert 0.5 * (lbb["x_min"] + lbb["x_max"]) == pytest.approx(20.0, abs=0.1)
        assert 0.5 * (lbb["y_min"] + lbb["y_max"]) == pytest.approx(20.0, abs=0.1)

        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_live_sheet_metal_flanges_hem_and_flat_pattern_dxf(tmp_path: Path) -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "SheetDoc"}))
        base = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_base_wall",
                {
                    "length_mm": 100.0,
                    "width_mm": 60.0,
                    "thickness_mm": 2.0,
                    "bend_radius_mm": 2.0,
                    "k_factor": 0.40,
                    "body_name": "Chassis",
                    "document_name": doc.name,
                },
            )
        )
        assert base.verification.valid is True
        assert base.verification.volume_mm3 == pytest.approx(12000.0, rel=1e-4)

        f1 = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_flange",
                {
                    "edge_side": "+X",
                    "flange_length_mm": 25.0,
                    "bend_angle_deg": 90.0,
                    "body_name": "Chassis",
                    "document_name": doc.name,
                },
            )
        )
        assert f1.verification.valid is True
        assert f1.verification.volume_mm3 > base.verification.volume_mm3

        f2 = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_flange",
                {
                    "edge_side": "-X",
                    "flange_length_mm": 25.0,
                    "bend_angle_deg": 90.0,
                    "body_name": "Chassis",
                    "document_name": doc.name,
                },
            )
        )
        assert f2.verification.valid is True
        assert f2.verification.volume_mm3 > f1.verification.volume_mm3

        hem = SheetMetalResult.model_validate(
            bridge.call(
                "sheet_metal_hem",
                {
                    "edge_side": "+Y",
                    "hem_length_mm": 10.0,
                    "body_name": "Chassis",
                    "document_name": doc.name,
                },
            )
        )
        assert hem.verification.valid is True
        assert hem.bend_count == 3
        assert hem.verification.volume_mm3 > f2.verification.volume_mm3

        chk = GeometryCheckResult.model_validate(
            bridge.call(
                "check_geometry",
                {"body_name": "Chassis", "document_name": doc.name, "run_bop_check": True},
            )
        )
        assert chk.valid is True

        dxf_path = tmp_path / "chassis_flat.dxf"
        dxf = FlatPatternDxfResult.model_validate(
            bridge.call(
                "export_flat_pattern_dxf",
                {
                    "output_path": str(dxf_path),
                    "body_name": "Chassis",
                    "document_name": doc.name,
                },
            )
        )
        expected_ba90 = (math.pi / 2.0) * (2.0 + 0.40 * 2.0)
        expected_ba180 = math.pi * (1.0 + 0.40 * 2.0)
        assert dxf.bend_count == 3
        assert dxf.flat_length_mm == pytest.approx(100.0 + 2.0 * (25.0 + expected_ba90), rel=1e-4)
        assert dxf.flat_width_mm == pytest.approx(60.0 + 10.0 + expected_ba180, rel=1e-4)
        content = dxf_path.read_text(encoding="ascii")
        assert "AC1009" in content
        assert "LTYPE" in content
        assert "POLYLINE" in content
        assert "VERTEX" in content
        assert "SEQEND" in content
        assert "OUTER" in content
        assert "BEND_LINES" in content
        assert "EOF" in content
        # T-contour corner reliefs at (0, 60) and (100, 60) must be preserved
        assert "0.0000\n20\n60.0000" in content
        assert "100.0000\n20\n60.0000" in content

        png_path = tmp_path / "chassis_iso.png"
        shot = ViewportCaptureResult.model_validate(
            bridge.call(
                "capture_viewport",
                {
                    "output_path": str(png_path),
                    "view": "isometric",
                    "width": 400,
                    "height": 300,
                    "body_name": "Chassis",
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


@pytest.mark.live_freecad
def test_live_assembly_viewport_and_exports_with_link(tmp_path: Path) -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "AsmExpDoc"}))
        bridge.call(
            "extrude_box",
            {
                "length_mm": 40.0,
                "width_mm": 30.0,
                "height_mm": 10.0,
                "body_name": "BasePlate",
                "document_name": doc.name,
            },
        )
        bridge.call(
            "extrude_cylinder",
            {
                "radius_mm": 5.0,
                "height_mm": 12.0,
                "body_name": "Post",
                "document_name": doc.name,
            },
        )
        asm = AssemblyResult.model_validate(
            bridge.call("new_assembly", {"name": "ExportAsm", "document_name": doc.name})
        )
        c_base = AddComponentResult.model_validate(
            bridge.call(
                "add_component",
                {
                    "source_object": "BasePlate",
                    "assembly_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        c_post1 = AddComponentResult.model_validate(
            bridge.call(
                "add_component",
                {
                    "source_object": "Post",
                    "use_link": True,
                    "position_mm": [10.0, 15.0, 10.0],
                    "assembly_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        c_post2 = AddComponentResult.model_validate(
            bridge.call(
                "add_component",
                {
                    "source_object": "Post",
                    "use_link": True,
                    "position_mm": [30.0, 15.0, 10.0],
                    "assembly_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        assert c_post1.component_name != c_post2.component_name
        expected_names = {c_base.component_name, c_post1.component_name, c_post2.component_name}

        # Viewport render targeting Assembly::AssemblyObject directly
        png_path = tmp_path / "asm_iso.png"
        shot = ViewportCaptureResult.model_validate(
            bridge.call(
                "capture_viewport",
                {
                    "output_path": str(png_path),
                    "view": "isometric",
                    "width": 400,
                    "height": 300,
                    "body_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        assert shot.body_name == asm.assembly_name
        assert shot.size_bytes > 500
        assert shot.triangle_count >= 24
        from test_live_phase1_solids import _assert_png_has_shaded_geometry

        _assert_png_has_shaded_geometry(png_path)

        # Verify STEP, BREP, STL, 3MF exports targeting the assembly
        step_path = tmp_path / "asm.step"
        exp_step = ExportModelResult.model_validate(
            bridge.call(
                "export_model",
                {
                    "output_path": str(step_path),
                    "object_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        assert set(exp_step.object_names) == expected_names
        assert exp_step.size_bytes > 500
        step_txt = step_path.read_text(encoding="utf-8", errors="ignore")
        assert "ISO-10303-21" in step_txt
        assert "END-ISO-10303-21" in step_txt

        brep_path = tmp_path / "asm.brep"
        exp_brep = ExportModelResult.model_validate(
            bridge.call(
                "export_model",
                {
                    "output_path": str(brep_path),
                    "object_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        assert set(exp_brep.object_names) == expected_names
        assert exp_brep.size_bytes > 200
        assert "DBRep_DrawableShape" in brep_path.read_text(encoding="utf-8", errors="ignore")

        stl_path = tmp_path / "asm.stl"
        exp_stl = ExportModelResult.model_validate(
            bridge.call(
                "export_model",
                {
                    "output_path": str(stl_path),
                    "object_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        assert set(exp_stl.object_names) == expected_names
        assert exp_stl.size_bytes > 200

        mf_path = tmp_path / "asm.3mf"
        exp_3mf = ExportModelResult.model_validate(
            bridge.call(
                "export_model",
                {
                    "output_path": str(mf_path),
                    "object_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        assert set(exp_3mf.object_names) == expected_names
        assert exp_3mf.size_bytes > 500
        assert mf_path.read_bytes()[:4] == b"PK\x03\x04"

        # Verify no temporary export objects leaked into the live document
        doc_before_count = doc_after_count = len(
            bridge.call("list_features", {"document_name": doc.name})
        )
        assert doc_before_count > 0
        # Also verify default export (omitted object_name) resolves the assembly and App::Links
        auto_step = tmp_path / "asm_auto.step"
        exp_auto = ExportModelResult.model_validate(
            bridge.call(
                "export_model",
                {"output_path": str(auto_step), "document_name": doc.name},
            )
        )
        assert set(exp_auto.object_names) == expected_names
        assert auto_step.stat().st_size > 500
        feats = bridge.call("list_features", {"document_name": doc.name})
        assert len(feats) == doc_after_count
        assert not any("_AutomatonExportTmp" in f["name"] for f in feats)
        open_docs = [d["name"] for d in bridge.call("list_documents")]
        assert "_AutomatonExportTmp" not in open_docs

        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()

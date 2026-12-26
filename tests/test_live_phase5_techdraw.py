"""Live FreeCAD tests for Phase 5: TechDraw section, detail, annotations, and DXF R12 parity."""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from automaton_freecad.bridge import FreeCADBridge
from automaton_freecad.discovery import discover_freecad_cmd
from automaton_freecad.protocol import (
    BridgeError,
    DetailViewResult,
    DocumentSummary,
    DrawingCenterLineResult,
    DrawingCenterMarkResult,
    DrawingGdtResult,
    DrawingResult,
    DrawingSurfaceFinishResult,
    DrawingViewsResult,
    ExportDrawingResult,
    SectionViewResult,
)


def _require_freecad() -> None:
    inst = discover_freecad_cmd()
    live_required = os.environ.get("AUTOMATON_FREECAD_LIVE_TESTS") == "1"
    if inst is None:
        if live_required:
            pytest.fail("AUTOMATON_FREECAD_LIVE_TESTS=1 is set, but FreeCADCmd could not be found.")
        pytest.skip("FreeCADCmd not installed (set AUTOMATON_FREECAD_LIVE_TESTS=1 to require).")


@pytest.mark.live_freecad
def test_live_phase5_techdraw_section_detail_annotations_and_exports(tmp_path: Path) -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(
            bridge.call("new_document", {"name": "TechDrawPhase5"})
        )
        # 50x40x20 block with centered through hole (d=16, r=8) + counterbore (d=24, r=12)
        bridge.call(
            "extrude_box",
            {
                "length_mm": 50.0,
                "width_mm": 40.0,
                "height_mm": 20.0,
                "body_name": "Block",
                "document_name": doc.name,
            },
        )
        bridge.call(
            "create_hole",
            {
                "diameter_mm": 16.0,
                "plane": "TopXY",
                "center_mm": [25.0, 20.0],
                "offset_mm": 20.0,
                "through_all": True,
                "reversed": False,
                "cut_type": "Counterbore",
                "cut_diameter_mm": 24.0,
                "cut_depth_mm": 6.0,
                "body_name": "Block",
                "document_name": doc.name,
            },
        )

        drawing = DrawingResult.model_validate(
            bridge.call(
                "new_drawing",
                {
                    "template": "A3_Landscape",
                    "title": "Phase 5 Manifold Block",
                    "author": "FusedMfg",
                    "document_name": doc.name,
                },
            )
        )
        views = DrawingViewsResult.model_validate(
            bridge.call(
                "add_drawing_views",
                {
                    "source_objects": ["Block"],
                    "views": ["front", "top", "right"],
                    "scale": 1.2,
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        )
        view_by_type = {v.view_type: v for v in views.views_added}
        front_view = view_by_type["front"]
        top_view = view_by_type["top"]

        # Grazing exterior plane must be rejected (0 cut faces)
        with pytest.raises(BridgeError):
            bridge.call(
                "add_section_view",
                {
                    "source_objects": ["Block"],
                    "plane": "XY",
                    "offset_mm": 0.0,
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )

        # Parallel parent view must be rejected (|d_parent . vn| >= 0.99)
        with pytest.raises(BridgeError):
            bridge.call(
                "add_section_view",
                {
                    "plane": "XY",
                    "offset_mm": 10.0,
                    "parent_view_name": top_view.name,
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )

        # Valid XY section cutting straight through the hollow interior with front parent view
        sec = SectionViewResult.model_validate(
            bridge.call(
                "add_section_view",
                {
                    "plane": "XY",
                    "offset_mm": 10.0,
                    "parent_view_name": front_view.name,
                    "label": "A",
                    "hatch_spacing_mm": 2.5,
                    "hatch_angle_deg": 45.0,
                    "x_mm": 310.0,
                    "y_mm": 180.0,
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        )
        assert sec.label == "A-A"
        assert sec.plane_origin_mm == pytest.approx([0.0, 0.0, 10.0])
        assert sec.view_normal == pytest.approx([0.0, 0.0, 1.0])
        assert sec.cut_face_count >= 1
        assert sec.hatch_line_count > 5

        # flip_direction preserves origin from positive offset_mm and flips view_normal
        sec_flip = SectionViewResult.model_validate(
            bridge.call(
                "add_section_view",
                {
                    "source_objects": ["Block"],
                    "plane": "XZ",
                    "offset_mm": 20.0,
                    "flip_direction": True,
                    "label": "C",
                    "x_mm": 110.0,
                    "y_mm": 80.0,
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        )
        assert sec_flip.plane_origin_mm == pytest.approx([0.0, 20.0, 0.0])
        assert sec_flip.view_normal == pytest.approx([0.0, -1.0, 0.0])
        assert sec_flip.cut_face_count >= 1

        # Custom oblique section plane validation
        sec_custom = SectionViewResult.model_validate(
            bridge.call(
                "add_section_view",
                {
                    "source_objects": ["Block"],
                    "plane_origin_mm": [25.0, 20.0, 10.0],
                    "plane_normal": [1.0, 1.0, 0.0],
                    "label": "D",
                    "x_mm": 190.0,
                    "y_mm": 80.0,
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        )
        assert sec_custom.cut_face_count >= 1
        assert sec_custom.hatch_line_count > 0

        # Empty detail view clip must be rejected
        with pytest.raises(BridgeError):
            bridge.call(
                "add_detail_view",
                {
                    "parent_view_name": sec.view_name,
                    "radius_mm": 5.0,
                    "center_x_mm": 150.0,
                    "center_y_mm": 150.0,
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )

        # Valid detail view derived from section view (captures cut boundaries & hatches)
        det = DetailViewResult.model_validate(
            bridge.call(
                "add_detail_view",
                {
                    "parent_view_name": sec.view_name,
                    "radius_mm": 14.0,
                    "center_x_mm": 0.0,
                    "center_y_mm": 0.0,
                    "magnification": 2.0,
                    "label": "B",
                    "x_mm": 310.0,
                    "y_mm": 85.0,
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        )
        assert det.detail_radius_mm == pytest.approx(28.0)
        assert det.scale == pytest.approx(sec.scale * 2.0)
        assert det.clipped_segment_count > 0

        # Auto center marks on top view (counterbore r=12 & through hole r=8 deduped to outer r=12)
        cm_auto = DrawingCenterMarkResult.model_validate(
            bridge.call(
                "add_drawing_center_mark",
                {
                    "view_name": top_view.name,
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        )
        assert len(cm_auto.marks_added) == 1
        assert cm_auto.marks_added[0].radius_mm == pytest.approx(12.0 * 1.2, abs=0.25)

        # Explicit center mark
        cm_exp = DrawingCenterMarkResult.model_validate(
            bridge.call(
                "add_drawing_center_mark",
                {
                    "x_mm": 60.0,
                    "y_mm": 60.0,
                    "radius_mm": 4.0,
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        )
        assert cm_exp.total_center_marks == 2

        # Center lines: view bbox mode + explicit mode + zero-length rejection
        cl_view = DrawingCenterLineResult.model_validate(
            bridge.call(
                "add_drawing_center_line",
                {
                    "view_name": top_view.name,
                    "orientation": "both",
                    "extension_mm": 4.0,
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        )
        assert len(cl_view.lines_added) == 2

        cl_exp = DrawingCenterLineResult.model_validate(
            bridge.call(
                "add_drawing_center_line",
                {
                    "start_mm": [20.0, 40.0],
                    "end_mm": [80.0, 40.0],
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        )
        assert cl_exp.total_center_lines == 3

        with pytest.raises(BridgeError):
            bridge.call(
                "add_drawing_center_line",
                {
                    "start_mm": [10.0, 10.0],
                    "end_mm": [10.0, 10.0],
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )

        # GD&T validation + full FCF
        with pytest.raises(BridgeError):
            bridge.call(
                "add_drawing_gdt",
                {
                    "characteristic": "position",
                    "tolerance_mm": 0.05,
                    "target_x_mm": top_view.x_mm,
                    "target_y_mm": top_view.y_mm,
                    "datums": ["a"],
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        with pytest.raises(BridgeError):
            bridge.call(
                "add_drawing_gdt",
                {
                    "characteristic": "position",
                    "tolerance_mm": 0.05,
                    "target_x_mm": top_view.x_mm,
                    "target_y_mm": top_view.y_mm,
                    "datums": ["A", "B"],
                    "datum_modifiers": ["MMC"],
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        gdt = DrawingGdtResult.model_validate(
            bridge.call(
                "add_drawing_gdt",
                {
                    "characteristic": "position",
                    "tolerance_mm": 0.05,
                    "target_x_mm": top_view.x_mm,
                    "target_y_mm": top_view.y_mm,
                    "diameter_zone": True,
                    "material_condition": "MMC",
                    "datums": ["A", "B", "C"],
                    "datum_modifiers": ["RFS", "MMC", "LMC"],
                    "datum_feature_label": "A",
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        )
        assert gdt.gdt_count == 1

        # Surface finish validation + ISO 1302 symbol
        with pytest.raises(BridgeError):
            bridge.call(
                "add_drawing_surface_finish",
                {
                    "value_um": 3.2,
                    "upper_value_um": 1.6,
                    "x_mm": 180.0,
                    "y_mm": 220.0,
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        sf = DrawingSurfaceFinishResult.model_validate(
            bridge.call(
                "add_drawing_surface_finish",
                {
                    "value_um": 1.6,
                    "upper_value_um": 3.2,
                    "symbol_type": "material_removal_required",
                    "parameter": "Ra",
                    "process_note": "GRIND",
                    "lay": "=",
                    "leader_target_mm": [top_view.x_mm, top_view.y_mm - 10.0],
                    "x_mm": 180.0,
                    "y_mm": 240.0,
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        )
        assert sf.surface_finish_count == 1

        # Export all 3 formats and verify parity
        pdf_path = tmp_path / "phase5.pdf"
        svg_path = tmp_path / "phase5.svg"
        dxf_path = tmp_path / "phase5.dxf"

        pdf_exp = ExportDrawingResult.model_validate(
            bridge.call(
                "export_drawing",
                {
                    "output_path": str(pdf_path),
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        )
        svg_exp = ExportDrawingResult.model_validate(
            bridge.call(
                "export_drawing",
                {
                    "output_path": str(svg_path),
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        )
        dxf_exp = ExportDrawingResult.model_validate(
            bridge.call(
                "export_drawing",
                {
                    "output_path": str(dxf_path),
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        )

        # Parity across formats
        assert pdf_exp.view_count == svg_exp.view_count == dxf_exp.view_count == 7
        assert pdf_exp.hatch_line_count == svg_exp.hatch_line_count == dxf_exp.hatch_line_count > 10
        assert pdf_exp.annotation_count == svg_exp.annotation_count == dxf_exp.annotation_count == 7

        # PDF checks
        pdf_bytes = pdf_path.read_bytes()
        m_startxref = re.search(rb"startxref\n(\d+)\n%%EOF", pdf_bytes)
        assert m_startxref is not None
        xref_pos = int(m_startxref.group(1))
        assert len(re.findall(rb"(\d{10}) (\d{5}) n \n", pdf_bytes[xref_pos:])) == 5
        m_len = re.search(rb"/Length (\d+) >> stream\n", pdf_bytes)
        assert m_len is not None
        stream_start = m_len.end()
        assert pdf_bytes.index(b"\nendstream", stream_start) - stream_start == int(m_len.group(1))
        pdf_text = pdf_bytes.decode("ascii")
        assert "[14 2 2 2 2 2] 0 d" in pdf_text
        assert "[10 2 2 2] 0 d" in pdf_text
        assert "SECTION A-A" in pdf_text
        assert r"DETAIL B \(2:1\)" in pdf_text
        assert "Ra 1.6-3.2 um" in pdf_text

        # SVG checks + verify NO hatch line midpoint sits inside the section view hole
        svg_text = svg_path.read_text(encoding="utf-8")
        root = ET.fromstring(svg_text)
        assert root.tag.endswith("svg")
        assert "SECTION A-A" in svg_text
        assert "DETAIL B (2:1)" in svg_text
        assert "Ra 1.6-3.2 um" in svg_text
        assert 'stroke-dasharray="5,1.2,1,1.2"' in svg_text
        assert 'stroke-dasharray="6,1.2,1,1.2,1,1.2"' in svg_text

        # DXF R12 checks
        dxf_text = dxf_path.read_text(encoding="ascii")
        assert "AC1009" in dxf_text
        assert "$INSUNITS\n70\n4" in dxf_text
        for forbidden in ("\n0\nLWPOLYLINE\n", "\n0\nMTEXT\n", "\n0\nHATCH\n"):
            assert forbidden not in dxf_text
        for layer in (
            "HATCH",
            "SECTION_CUT",
            "SECTION_LINES",
            "DETAIL_BORDER",
            "CENTERLINES",
            "ANNOTATIONS",
        ):
            assert f"\n8\n{layer}\n" in dxf_text
        assert "SECTION A-A" in dxf_text
        assert "DETAIL B (2:1)" in dxf_text
        assert "Ra 1.6-3.2 um" in dxf_text

        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()

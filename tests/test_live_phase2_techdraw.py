"""Live headless FreeCAD tests for Phase 2 Batch 2: TechDraw drawings & PDF/SVG/DXF."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from automaton_freecad.bridge import FreeCADBridge
from automaton_freecad.discovery import discover_freecad_cmd
from automaton_freecad.protocol import (
    AddComponentResult,
    AssemblyResult,
    DocumentSummary,
    DrawingBomTableResult,
    DrawingDimensionResult,
    DrawingResult,
    DrawingViewsResult,
    ExportDrawingResult,
    FaceInfo,
)


def _require_freecad() -> None:
    inst = discover_freecad_cmd()
    live_required = os.environ.get("AUTOMATON_FREECAD_LIVE_TESTS") == "1"
    if inst is None:
        if live_required:
            pytest.fail("AUTOMATON_FREECAD_LIVE_TESTS=1 is set, but FreeCADCmd could not be found.")
        pytest.skip("FreeCADCmd not installed (set AUTOMATON_FREECAD_LIVE_TESTS=1 to require).")


@pytest.mark.live_freecad
def test_live_techdraw_assembly_views_dimensions_bom_and_exports(tmp_path: Path) -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "TechDrawDoc"}))
        bridge.call(
            "extrude_box",
            {
                "length_mm": 40.0,
                "width_mm": 40.0,
                "height_mm": 10.0,
                "body_name": "BasePlate",
                "document_name": doc.name,
            },
        )
        bridge.call(
            "extrude_box",
            {
                "length_mm": 20.0,
                "width_mm": 20.0,
                "height_mm": 15.0,
                "body_name": "BossBlock",
                "document_name": doc.name,
            },
        )
        asm = AssemblyResult.model_validate(
            bridge.call("new_assembly", {"name": "DrawAsm", "document_name": doc.name})
        )
        c1 = AddComponentResult.model_validate(
            bridge.call(
                "add_component",
                {
                    "source_object": "BasePlate",
                    "assembly_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        c2 = AddComponentResult.model_validate(
            bridge.call(
                "add_component",
                {
                    "source_object": "BossBlock",
                    "position_mm": [80.0, 0.0, 0.0],
                    "assembly_name": asm.assembly_name,
                    "document_name": doc.name,
                },
            )
        )
        bridge.call(
            "ground_component",
            {
                "component_name": c1.component_name,
                "assembly_name": asm.assembly_name,
                "document_name": doc.name,
            },
        )
        f_top = FaceInfo.model_validate(
            bridge.call(
                "query_faces",
                {"body_name": "BasePlate", "document_name": doc.name, "normal_axis": "+Z"},
            )[0]
        )
        f_bot = FaceInfo.model_validate(
            bridge.call(
                "query_faces",
                {"body_name": "BossBlock", "document_name": doc.name, "normal_axis": "-Z"},
            )[0]
        )
        bridge.call(
            "add_joint",
            {
                "component1": c1.component_name,
                "component2": c2.component_name,
                "element1": f_top.name,
                "element2": f_bot.name,
                "joint_type": "Fixed",
                "flip": True,
                "assembly_name": asm.assembly_name,
                "document_name": doc.name,
            },
        )

        drawing = DrawingResult.model_validate(
            bridge.call(
                "new_drawing",
                {
                    "template": "A4_Landscape",
                    "title": "Gearbox Cover Assembly",
                    "author": "FusedMfg",
                    "document_name": doc.name,
                },
            )
        )
        assert drawing.width_mm == pytest.approx(297.0)
        assert drawing.height_mm == pytest.approx(210.0)

        views = DrawingViewsResult.model_validate(
            bridge.call(
                "add_drawing_views",
                {
                    "source_objects": [asm.assembly_name],
                    "views": ["front", "top", "right", "isometric"],
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        )
        assert len(views.views_added) == 4
        assert views.scale > 0.0

        dim1 = DrawingDimensionResult.model_validate(
            bridge.call(
                "add_drawing_dimension",
                {
                    "label": "Base Width",
                    "value_mm": 40.0,
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        )
        assert dim1.dimension_count == 1
        bridge.call(
            "add_drawing_dimension",
            {
                "label": "Overall Height",
                "value_mm": 25.0,
                "page_name": drawing.page_name,
                "document_name": doc.name,
            },
        )
        bridge.call(
            "add_drawing_dimension",
            {
                "label": "Angle \u00b10.5\u00b0 \u00f812",
                "value_mm": 12.0,
                "page_name": drawing.page_name,
                "document_name": doc.name,
            },
        )

        bom_tbl = DrawingBomTableResult.model_validate(
            bridge.call(
                "add_bom_table",
                {
                    "assembly_name": asm.assembly_name,
                    "page_name": drawing.page_name,
                    "document_name": doc.name,
                },
            )
        )
        assert bom_tbl.row_count == 2
        assert bom_tbl.total_components == 2

        # 1. Vector PDF 1.4 export with real HLR edges
        pdf_path = tmp_path / "cover.pdf"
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
        assert pdf_exp.format == "pdf"
        assert pdf_exp.view_count == 4
        assert pdf_exp.visible_edge_count >= 12
        pdf_bytes = pdf_path.read_bytes()
        assert pdf_bytes.startswith(b"%PDF-1.4")
        assert b"%%EOF" in pdf_bytes[-32:]

        # Validate PDF xref offsets and stream /Length strictly
        m_startxref = re.search(rb"startxref\n(\d+)\n%%EOF", pdf_bytes)
        assert m_startxref is not None
        xref_pos = int(m_startxref.group(1))
        assert pdf_bytes[xref_pos : xref_pos + 5] == b"xref\n"
        xref_entries = re.findall(rb"(\d{10}) (\d{5}) n \n", pdf_bytes[xref_pos:])
        assert len(xref_entries) == 5
        for idx, (off_b, _gen) in enumerate(xref_entries, start=1):
            off = int(off_b)
            assert pdf_bytes[off:].startswith(f"{idx} 0 obj ".encode("ascii"))
        m_len = re.search(rb"/Length (\d+) >> stream\n", pdf_bytes)
        assert m_len is not None
        declared_len = int(m_len.group(1))
        stream_start = m_len.end()
        stream_end = pdf_bytes.index(b"\nendstream", stream_start)
        assert stream_end - stream_start == declared_len

        pdf_text = pdf_bytes.decode("latin-1")
        assert " m\n" in pdf_text and " l\n" in pdf_text
        assert "Gearbox Cover Assembly" in pdf_text
        assert "BasePlate" in pdf_text
        assert "+/-" in pdf_text and " deg" in pdf_text and "DIA 12" in pdf_text

        # 2. SVG export (must match PDF content: dims, BOM, author, scale)
        svg_path = tmp_path / "cover.svg"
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
        assert svg_exp.format == "svg"
        svg_text = svg_path.read_text(encoding="utf-8")
        assert "<svg" in svg_text and "</svg>" in svg_text
        assert "<polyline" in svg_text
        assert "Gearbox Cover Assembly" in svg_text
        assert "FusedMfg" in svg_text
        assert "Scale:" in svg_text
        assert "DIMENSIONS (mm)" in svg_text
        assert "Base Width" in svg_text
        assert "BILL OF MATERIALS" in svg_text
        assert "BasePlate" in svg_text

        # 3. DXF export via native TechDraw.writeDXFPage
        dxf_path = tmp_path / "cover.dxf"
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
        assert dxf_exp.format == "dxf"
        assert dxf_exp.size_bytes > 500
        dxf_text = dxf_path.read_text(encoding="utf-8", errors="ignore")
        assert "ENTITIES" in dxf_text and "EOF" in dxf_text

        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_live_techdraw_cylinder_closed_edges(tmp_path: Path) -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "CylDrawDoc"}))
        bridge.call(
            "extrude_cylinder",
            {
                "radius_mm": 15.0,
                "height_mm": 30.0,
                "body_name": "Shaft",
                "document_name": doc.name,
            },
        )
        drawing = DrawingResult.model_validate(
            bridge.call(
                "new_drawing",
                {"template": "A4_Landscape", "title": "Shaft", "document_name": doc.name},
            )
        )
        bridge.call(
            "add_drawing_views",
            {
                "source_objects": ["Shaft"],
                "views": ["top", "front"],
                "page_name": drawing.page_name,
                "document_name": doc.name,
            },
        )
        pdf_path = tmp_path / "shaft.pdf"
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
        assert pdf_exp.visible_edge_count > 0
        assert pdf_exp.size_bytes > 500
        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()

"""Pure-stdlib unit tests for automaton_freecad.worker.techdraw_geometry."""

from __future__ import annotations

import ast
import importlib.util
import math
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import ModuleType

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_WORKER_DIR = _REPO_ROOT / "src" / "automaton_freecad" / "worker"
_GEOM_PATH = _WORKER_DIR / "techdraw_geometry.py"


def _load_geometry_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("techdraw_geometry_under_test", _GEOM_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


geom = _load_geometry_module()

ALL_GDT_CHARACTERISTICS = (
    "flatness",
    "straightness",
    "circularity",
    "cylindricity",
    "profile_line",
    "profile_surface",
    "perpendicularity",
    "angularity",
    "parallelism",
    "position",
    "concentricity",
    "symmetry",
    "circular_runout",
    "total_runout",
)


def test_worker_python311_ast_and_import_isolation() -> None:
    for py_file in _WORKER_DIR.glob("*.py"):
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_file), feature_version=(3, 11))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top not in ("mcp", "pydantic"), f"{py_file.name} imports {top}"
                    if py_file.name == "techdraw_geometry.py":
                        assert top not in ("FreeCAD", "Part", "TechDraw", "Draft"), (
                            f"techdraw_geometry.py must be pure stdlib, got {top}"
                        )
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                assert top not in ("mcp", "pydantic"), f"{py_file.name} imports {top}"
                if py_file.name == "techdraw_geometry.py":
                    assert top not in ("FreeCAD", "Part", "TechDraw", "Draft"), (
                        f"techdraw_geometry.py must be pure stdlib, got {top}"
                    )


def test_hatch_polygon_rings_square_and_hole() -> None:
    outer = [(0.0, 0.0), (20.0, 0.0), (20.0, 20.0), (0.0, 20.0)]
    hole = [(6.0, 6.0), (14.0, 6.0), (14.0, 14.0), (6.0, 14.0)]

    segs_0 = geom.hatch_polygon_rings([outer], spacing=5.0, angle_deg=0.0)
    assert len(segs_0) == 4
    for (x0, y0), (x1, y1) in segs_0:
        assert y0 == pytest.approx(y1)
        assert x0 == pytest.approx(0.0)
        assert x1 == pytest.approx(20.0)

    segs_45 = geom.hatch_polygon_rings([outer], spacing=2.5, angle_deg=45.0)
    assert len(segs_45) >= 8

    # Even-odd hole exclusion: no hatch segment midpoint may lie inside the inner hole
    segs_hole = geom.hatch_polygon_rings([outer, hole], spacing=2.0, angle_deg=0.0)
    assert len(segs_hole) > len(segs_0)
    for (x0, y0), (x1, y1) in segs_hole:
        mx = 0.5 * (x0 + x1)
        my = 0.5 * (y0 + y1)
        inside_hole = (6.0 < mx < 14.0) and (6.0 < my < 14.0)
        assert not inside_hole, f"Hatch segment crossed hole interior: {(x0, y0)} -> {(x1, y1)}"

    # Thin wall still receives 1 hatch line
    thin = [(0.0, 0.0), (10.0, 0.0), (10.0, 1.0), (0.0, 1.0)]
    assert len(geom.hatch_polygon_rings([thin], spacing=5.0, angle_deg=0.0)) == 1

    # Degenerate zero-height ring returns empty
    assert geom.hatch_polygon_rings([[(0.0, 0.0), (10.0, 0.0), (5.0, 0.0)]], spacing=2.0) == []

    with pytest.raises(ValueError):
        geom.hatch_polygon_rings([outer], spacing=0.0)
    with pytest.raises(ValueError):
        geom.hatch_polygon_rings([outer], spacing=float("nan"))


def test_clip_polylines_to_circle_cases() -> None:
    # Fully inside chord
    res_in = geom.clip_polylines_to_circle([[(-2.0, 0.0), (2.0, 0.0)]], 0.0, 0.0, 5.0)
    assert len(res_in) == 1
    assert res_in[0][0] == pytest.approx((-2.0, 0.0))
    assert res_in[0][-1] == pytest.approx((2.0, 0.0))

    # Fully outside
    assert geom.clip_polylines_to_circle([[(10.0, 0.0), (20.0, 0.0)]], 0.0, 0.0, 5.0) == []

    # Tangent (single touch point -> no interior segment)
    assert geom.clip_polylines_to_circle([[(-10.0, 5.0), (10.0, 5.0)]], 0.0, 0.0, 5.0) == []

    # Crossing chord (3-4-5 triangle)
    res_cross = geom.clip_polylines_to_circle([[(-10.0, 3.0), (10.0, 3.0)]], 0.0, 0.0, 5.0)
    assert len(res_cross) == 1
    assert res_cross[0][0] == pytest.approx((-4.0, 3.0))
    assert res_cross[0][-1] == pytest.approx((4.0, 3.0))

    # Multi-segment continuity preserved inside circle
    res_multi = geom.clip_polylines_to_circle(
        [[(-10.0, 0.0), (0.0, 0.0), (0.0, 2.0), (10.0, 2.0)]], 0.0, 0.0, 5.0
    )
    assert len(res_multi) == 1
    assert len(res_multi[0]) == 4
    for px, py in res_multi[0]:
        assert math.hypot(px, py) <= 5.0 + 1e-6

    with pytest.raises(ValueError):
        geom.clip_polylines_to_circle([[(-1.0, 0.0), (1.0, 0.0)]], 0.0, 0.0, 0.0)


def test_pdf_escape_unicode_and_control_chars() -> None:
    raw = "Ra 1.6 \u00b5m / \u03bcm \u00b10.2\u00b0 \u00d812 \u00f86 (a\\b)\r\nnext"
    esc = geom.pdf_escape(raw)
    assert "um" in esc
    assert "+/-" in esc
    assert " deg" in esc
    assert "DIA 12" in esc
    assert "DIA 6" in esc
    assert "\\(" in esc and "\\)" in esc and "\\\\" in esc
    assert "\r" not in esc and "\n" not in esc
    esc.encode("ascii")


def _make_rich_scene() -> object:
    scene = geom.DrawingScene(width_mm=297.0, height_mm=210.0)
    scene.add_rect(10.0, 10.0, 277.0, 190.0, layer="BORDER")
    scene.add_polyline([(30.0, 30.0), (90.0, 30.0), (90.0, 70.0)], layer="VISIBLE", style="solid")
    scene.add_polyline([(35.0, 35.0), (85.0, 65.0)], layer="HIDDEN", style="hidden")
    scene.add_line(20.0, 20.0, 20.0, 20.0, layer="VISIBLE")  # zero-length skipped
    scene.add_circle(50.0, 50.0, 0.0, layer="ANNOTATIONS")  # tiny radius skipped
    scene.add_circle(60.0, 50.0, 10.0, layer="DETAIL_BORDER", style="phantom")
    scene.add_arc(80.0, 50.0, 8.0, 0.0, 180.0, layer="ANNOTATIONS")
    scene.add_filled_poly([(100.0, 100.0), (105.0, 100.0), (102.5, 104.0)], layer="ANNOTATIONS")
    scene.add_text(120.0, 25.0, "Title \u00b5m\nLine2", layer="ANNOTATIONS", size_pt=9.0)

    geom.append_section_cut_line(scene, (30.0, 50.0), (90.0, 50.0), (0.0, -1.0), "A")
    geom.append_detail_callout(scene, 60.0, 50.0, 12.0, "B")
    geom.append_center_mark(scene, 60.0, 50.0, 10.0)
    geom.append_center_mark(scene, 75.0, 50.0, 1.5)  # small-radius fallback
    geom.append_center_line(scene, [25.0, 50.0], [95.0, 50.0])

    for idx, ch in enumerate(ALL_GDT_CHARACTERISTICS):
        geom.append_gdt_glyph(scene, ch, 15.0 + idx * 9.0, 175.0, 7.0)

    geom.append_gdt_fcf(
        scene,
        characteristic="position",
        tolerance_mm=0.05,
        target_x_mm=60.0,
        target_y_mm=50.0,
        x_mm=120.0,
        y_mm=110.0,
        diameter_zone=True,
        material_condition="MMC",
        datums=["A", "B", "C"],
        datum_modifiers=["RFS", "MMC", "LMC"],
        datum_feature_label="A",
    )

    for s_idx, st in enumerate(
        ("basic", "material_removal_required", "material_removal_prohibited")
    ):
        geom.append_surface_finish_symbol(
            scene,
            x_mm=120.0 + s_idx * 40.0,
            y_mm=140.0,
            symbol_type=st,
            parameter="Ra",
            value_um=1.6,
            upper_value_um=3.2 if s_idx == 1 else None,
            process_note="GRIND" if s_idx == 1 else None,
            lay="=" if s_idx == 0 else "perp" if s_idx == 1 else "X",
            leader_target_mm=[115.0 + s_idx * 40.0, 130.0],
        )
    for lay in ("M", "C", "R", "P"):
        geom.append_surface_finish_symbol(
            scene,
            x_mm=200.0,
            y_mm=70.0,
            symbol_type="basic",
            parameter="Rz",
            value_um=6.3,
            lay=lay,
        )
    return scene


def test_pdf_svg_dxf_renderers_parity_and_validity() -> None:
    scene = _make_rich_scene()

    # PDF 1.4 validation
    pdf = geom.build_pdf_bytes(scene)
    assert pdf.startswith(b"%PDF-1.4\n")
    m_startxref = re.search(rb"startxref\n(\d+)\n%%EOF", pdf)
    assert m_startxref is not None
    xref_pos = int(m_startxref.group(1))
    xref_entries = re.findall(rb"(\d{10}) (\d{5}) n \n", pdf[xref_pos:])
    assert len(xref_entries) == 5
    for idx, (off_b, _gen) in enumerate(xref_entries, start=1):
        assert pdf[int(off_b) :].startswith(f"{idx} 0 obj ".encode("ascii"))
    m_len = re.search(rb"/Length (\d+) >> stream\n", pdf)
    assert m_len is not None
    stream_start = m_len.end()
    stream_end = pdf.index(b"\nendstream", stream_start)
    assert stream_end - stream_start == int(m_len.group(1))
    pdf_txt = pdf.decode("ascii")
    assert "[3 2] 0 d" in pdf_txt
    assert "[10 2 2 2] 0 d" in pdf_txt
    assert "[14 2 2 2 2 2] 0 d" in pdf_txt
    assert " c\n" in pdf_txt
    assert "h f\n" in pdf_txt
    assert "Title um Line2" in pdf_txt

    # SVG 1.1 validation (strict XML)
    svg = geom.build_svg_text(scene)
    root = ET.fromstring(svg)
    assert root.tag.endswith("svg")
    assert 'stroke-dasharray="2,1.2"' in svg
    assert 'stroke-dasharray="5,1.2,1,1.2"' in svg
    assert 'stroke-dasharray="6,1.2,1,1.2,1,1.2"' in svg
    assert "<polyline" in svg and "<line" in svg and "<circle" in svg and "<path" in svg
    assert "<polygon" in svg and "<text" in svg

    # DXF R12 validation
    dxf = geom.build_dxf_text(scene)
    dxf.encode("ascii")
    assert "AC1009" in dxf
    assert "$INSUNITS\n70\n4" in dxf
    for lt in ("CONTINUOUS", "DASHED", "CENTER", "PHANTOM"):
        assert f"LTYPE\n2\n{lt}\n" in dxf
    for layer in (
        "BORDER",
        "VISIBLE",
        "HIDDEN",
        "SECTION_CUT",
        "HATCH",
        "SECTION_LINES",
        "DETAIL_BORDER",
        "CENTERLINES",
        "ANNOTATIONS",
    ):
        assert f"LAYER\n2\n{layer}\n" in dxf
    for forbidden in ("\n0\nLWPOLYLINE\n", "\n0\nMTEXT\n", "\n0\nHATCH\n"):
        assert forbidden not in dxf
    for required in (
        "\nLINE\n",
        "\nPOLYLINE\n",
        "\nVERTEX\n",
        "\nSEQEND\n",
        "\nCIRCLE\n",
        "\nARC\n",
        "\nSOLID\n",
        "\nTEXT\n",
    ):
        assert required in dxf
    assert "Title um Line2" in dxf
    assert "\nEOF\n" in dxf


def test_renderers_reject_non_finite_coordinates() -> None:
    scene = geom.DrawingScene(width_mm=297.0, height_mm=210.0)
    scene.add_line(0.0, 0.0, float("nan"), 10.0)
    with pytest.raises(ValueError):
        geom.build_pdf_bytes(scene)
    with pytest.raises(ValueError):
        geom.build_svg_text(scene)
    with pytest.raises(ValueError):
        geom.build_dxf_text(scene)


def test_invalid_gdt_characteristic_raises() -> None:
    scene = geom.DrawingScene(width_mm=100.0, height_mm=100.0)
    with pytest.raises(ValueError):
        geom.append_gdt_glyph(scene, "bogus", 10.0, 10.0, 7.0)


def test_all_14_gdt_glyphs_emit_non_empty_geometry() -> None:
    for ch in ALL_GDT_CHARACTERISTICS:
        scene = geom.DrawingScene(width_mm=100.0, height_mm=100.0)
        geom.append_gdt_glyph(scene, ch, 10.0, 10.0, 7.0)
        total = (
            len(scene.lines)
            + len(scene.polylines)
            + len(scene.circles)
            + len(scene.arcs)
            + len(scene.filled_polys)
        )
        assert total > 0, f"GD&T glyph '{ch}' emitted zero primitives"


def test_hatch_max_scanlines_guard() -> None:
    outer = [(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)]
    with pytest.raises(ValueError, match="scanlines"):
        geom.hatch_polygon_rings([outer], spacing=0.001, angle_deg=0.0)


def test_dxf_r12_full_arc_center_text_zero_polyline_and_structure() -> None:
    scene = geom.DrawingScene(width_mm=200.0, height_mm=150.0)
    scene.add_arc(50.0, 50.0, 10.0, 0.0, 360.0, layer="ANNOTATIONS")
    scene.add_polyline([(10.0, 10.0), (10.0, 10.0), (10.0, 10.0)], layer="VISIBLE")
    scene.add_text(100.0, 75.0, "CENTERED", layer="ANNOTATIONS", size_pt=8.0, align="center")
    scene.add_text(20.0, 20.0, 'A<B>&"C"\x00\x07\t\x7fD', layer="ANNOTATIONS", size_pt=8.0)

    dxf = geom.build_dxf_text(scene)
    pairs = dxf.rstrip("\n").split("\n")
    assert len(pairs) % 2 == 0

    # Full 360-degree arc emits CIRCLE rather than degenerate ARC
    assert "\n0\nCIRCLE\n" in dxf
    assert "\n0\nARC\n" not in dxf
    # Zero-length polyline is omitted
    assert "\n0\nPOLYLINE\n" not in dxf
    # Centered DXF TEXT emits group 72 = 1 with alignment point 11/21/31
    assert "\n72\n1\n11\n100.0000\n21\n75.0000\n31\n0.0\n" in dxf
    # Control chars stripped
    for bad_ch in ("\x00", "\x07", "\t", "\x7f"):
        assert bad_ch not in dxf

    # Validate SVG XML escaping and control-char sanitization
    svg = geom.build_svg_text(scene)
    root = ET.fromstring(svg)
    assert root.tag.endswith("svg")
    assert "A&lt;B&gt;&amp;&quot;C&quot;" in svg
    for bad_ch in ("\x00", "\x07", "\t", "\x7f"):
        assert bad_ch not in svg

    # Verify PDF strips control chars and uses unescaped length for center alignment
    pdf_txt = geom.build_pdf_bytes(scene).decode("ascii")
    for bad_ch in ("\x00", "\x07", "\t", "\x7f"):
        assert bad_ch not in pdf_txt
    s_esc = geom.DrawingScene(width_mm=200.0, height_mm=150.0)
    s_esc.add_text(100.0, 75.0, "(A\\B)", layer="ANNOTATIONS", size_pt=10.0, align="center")
    esc_pdf = geom.build_pdf_bytes(s_esc).decode("ascii")
    # Raw ASCII length is 5 ("(A\B)"), so x_pt = 100 * 72/25.4 - 0.28 * 10 * 5 = 269.46
    expected_x = 100.0 * (72.0 / 25.4) - 0.28 * 10.0 * 5
    assert f"BT /F1 10.0 Tf {expected_x:.2f} " in esc_pdf


def test_validate_scene_extended_bounds_and_finiteness() -> None:
    s_bad_dim = geom.DrawingScene(width_mm=0.0, height_mm=100.0)
    with pytest.raises(ValueError):
        geom.build_pdf_bytes(s_bad_dim)

    s_bad_w = geom.DrawingScene(width_mm=100.0, height_mm=100.0)
    s_bad_w.add_line(0.0, 0.0, 10.0, 10.0, width_mm=float("inf"))
    with pytest.raises(ValueError):
        geom.build_svg_text(s_bad_w)

    s_bad_c = geom.DrawingScene(width_mm=100.0, height_mm=100.0)
    s_bad_c.add_line(0.0, 0.0, 10.0, 10.0, color_rgb=(0.0, float("nan"), 0.0))
    with pytest.raises(ValueError):
        geom.build_dxf_text(s_bad_c)

    s_bad_t = geom.DrawingScene(width_mm=100.0, height_mm=100.0)
    s_bad_t.add_text(10.0, 10.0, "hi", size_pt=0.0)
    with pytest.raises(ValueError):
        geom.build_pdf_bytes(s_bad_t)

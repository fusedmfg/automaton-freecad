"""TechDraw 2D engineering drawings, SVG/DXF, and pure-stdlib vector PDF 1.4 export.

Pure stdlib + native FreeCAD TechDraw/Part APIs (works headless on Windows & Linux CI
with zero Qt/GUI/ReportLab dependencies).
"""

from __future__ import annotations

import glob
import html
import json
import os
from pathlib import Path
from typing import Any

import FreeCAD
import Part
import TechDraw
from assembly import _assembly_components, _component_world_shape, handle_extract_bom
from common import (
    abort_transaction_safely,
    collect_state_errors,
    ensure_undo_enabled,
    require_positive,
    resolve_document,
)

SPEC_PROP = "AutomatonDrawingSpec"
_MM_TO_PT = 72.0 / 25.4

SHEET_SIZES_MM: dict[str, tuple[float, float]] = {
    "A4_Landscape": (297.0, 210.0),
    "A3_Landscape": (420.0, 297.0),
    "ANSI_A_Landscape": (279.4, 215.9),
    "ANSI_B_Landscape": (431.8, 279.4),
}

VIEW_DIRS: dict[str, tuple[float, float, float]] = {
    "front": (0.0, -1.0, 0.0),
    "back": (0.0, 1.0, 0.0),
    "top": (0.0, 0.0, 1.0),
    "bottom": (0.0, 0.0, -1.0),
    "right": (1.0, 0.0, 0.0),
    "left": (-1.0, 0.0, 0.0),
    "isometric": (1.0, -1.0, 1.0),
}

_FORMAT_EXTENSIONS = {
    ".pdf": "pdf",
    ".svg": "svg",
    ".dxf": "dxf",
}


def _find_svg_template(template_name: str) -> str:
    tpl_dir = os.path.join(FreeCAD.getResourceDir(), "Mod", "TechDraw", "Templates")
    all_tpls = sorted(glob.glob(os.path.join(tpl_dir, "**", "*.svg"), recursive=True))
    if not all_tpls:
        raise RuntimeError(f"No TechDraw SVG templates found under: {tpl_dir}")

    preferred = {
        "A4_Landscape": ("Default_Template_A4_Landscape.svg", "A4_Landscape"),
        "A3_Landscape": ("A3_Landscape_blank.svg", "A3_Landscape"),
        "ANSI_A_Landscape": ("ANSIA_Landscape_blank.svg", "ANSIA_Landscape"),
        "ANSI_B_Landscape": ("ANSIB_Landscape_blank.svg", "ANSIB_Landscape"),
    }.get(template_name, ())

    for token in preferred:
        for path in all_tpls:
            if token.lower() in os.path.basename(path).lower():
                return path
    return all_tpls[0]


def _load_spec(page: Any) -> dict[str, Any]:
    if not hasattr(page, SPEC_PROP):
        raise ValueError(
            f"Page '{page.Name}' is missing {SPEC_PROP}; create pages via cad_new_drawing."
        )
    return dict(json.loads(str(getattr(page, SPEC_PROP))))


def _save_spec(page: Any, spec: dict[str, Any]) -> None:
    if not hasattr(page, SPEC_PROP):
        page.addProperty(
            "App::PropertyString",
            SPEC_PROP,
            "Automaton",
            "Drawing metadata manifest (JSON)",
        )
    setattr(page, SPEC_PROP, json.dumps(spec))


def _resolve_page(doc: Any, page_name: str | None = None) -> Any:
    if page_name:
        obj = doc.getObject(str(page_name))
        if obj is None or getattr(obj, "TypeId", "") != "TechDraw::DrawPage":
            raise ValueError(f"TechDraw page '{page_name}' not found in document '{doc.Name}'.")
        return obj
    pages = [o for o in doc.Objects if getattr(o, "TypeId", "") == "TechDraw::DrawPage"]
    if len(pages) == 1:
        return pages[0]
    if len(pages) > 1:
        names = ", ".join(str(p.Name) for p in pages)
        raise ValueError(
            f"Document '{doc.Name}' has multiple drawing pages ({names}); "
            "specify page_name explicitly."
        )
    raise ValueError(f"Document '{doc.Name}' has no TechDraw::DrawPage.")


def _expand_source_objects(doc: Any, names: list[str]) -> list[Any]:
    out: list[Any] = []
    seen: set[str] = set()
    for name in names:
        obj = doc.getObject(str(name))
        if obj is None:
            raise ValueError(f"Source object '{name}' not found in document '{doc.Name}'.")
        if getattr(obj, "TypeId", "") == "Assembly::AssemblyObject":
            for comp in _assembly_components(obj):
                if comp.Name not in seen:
                    out.append(comp)
                    seen.add(comp.Name)
        else:
            if obj.Name not in seen:
                out.append(obj)
                seen.add(obj.Name)
    if not out:
        raise ValueError("No solid source objects found for drawing view.")
    return out


def _shapes_compound(objects: list[Any]) -> Any:
    shapes = []
    for obj in objects:
        sh = _component_world_shape(obj)
        if sh is not None:
            shapes.append(sh)
    if not shapes:
        raise RuntimeError("Drawing view sources have no valid solid shapes.")
    return shapes[0] if len(shapes) == 1 else Part.makeCompound(shapes)


def _edge_to_polyline(edge: Any) -> list[tuple[float, float]]:
    pts: list[Any] = []
    try:
        pts = list(edge.discretize(Deflection=0.2))
    except Exception:
        pts = []
    if len(pts) < 2:
        try:
            t0 = float(edge.FirstParameter)
            t1 = float(edge.LastParameter)
            n_seg = 32
            if t1 > t0:
                pts = [edge.valueAt(t0 + (t1 - t0) * i / n_seg) for i in range(n_seg + 1)]
        except Exception:
            pts = []
    if len(pts) < 2:
        pts = [v.Point for v in edge.Vertexes]
    if len(pts) < 2:
        return []
    return [(float(p.x), float(p.y)) for p in pts]


def _project_view_polylines(
    compound: Any,
    direction: tuple[float, float, float],
) -> tuple[list[list[tuple[float, float]]], list[list[tuple[float, float]]]]:
    proj = TechDraw.projectEx(compound, FreeCAD.Vector(*direction))
    visible: list[list[tuple[float, float]]] = []
    hidden: list[list[tuple[float, float]]] = []
    for idx, shape in enumerate(proj):
        if shape is None or shape.isNull():
            continue
        target = visible if idx < 5 else hidden
        for edge in shape.Edges:
            poly = _edge_to_polyline(edge)
            if len(poly) >= 2:
                target.append(poly)
    return visible, hidden


def _polyline_bounds(
    polylines: list[list[tuple[float, float]]],
) -> tuple[float, float, float, float]:
    xs = [p[0] for poly in polylines for p in poly]
    ys = [p[1] for poly in polylines for p in poly]
    if not xs or not ys:
        return (0.0, 0.0, 1.0, 1.0)
    return (min(xs), min(ys), max(xs), max(ys))


def _pdf_escape(text: str) -> str:
    normalized = (
        text.replace("\u00b0", " deg")
        .replace("\u00b1", "+/-")
        .replace("\u00f8", "DIA ")
        .replace("\u00d8", "DIA ")
    )
    ascii_text = normalized.encode("ascii", errors="replace").decode("ascii")
    return ascii_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _build_pdf_bytes(
    width_mm: float,
    height_mm: float,
    spec: dict[str, Any],
    rendered_views: list[dict[str, Any]],
) -> bytes:
    w_pt = width_mm * _MM_TO_PT
    h_pt = height_mm * _MM_TO_PT
    ops: list[str] = []

    def rect_mm(x: float, y: float, w: float, h: float) -> str:
        return (
            f"{x * _MM_TO_PT:.2f} {y * _MM_TO_PT:.2f} {w * _MM_TO_PT:.2f} {h * _MM_TO_PT:.2f} re S"
        )

    def text_mm(x: float, y: float, text: str, size_pt: float = 8.0) -> str:
        esc = _pdf_escape(text)
        return f"BT /F1 {size_pt:.1f} Tf {x * _MM_TO_PT:.2f} {y * _MM_TO_PT:.2f} Td ({esc}) Tj ET"

    # Outer border and title block (bottom-left origin in PDF)
    ops.append("0.15 0.18 0.22 RG 0.8 w")
    ops.append(rect_mm(10.0, 10.0, width_mm - 20.0, height_mm - 20.0))
    tb_w, tb_h = 95.0, 26.0
    tb_x = width_mm - 10.0 - tb_w
    tb_y = 10.0
    ops.append(rect_mm(tb_x, tb_y, tb_w, tb_h))
    ops.append("0.10 0.12 0.15 rg")
    ops.append(text_mm(tb_x + 4.0, tb_y + 18.0, str(spec.get("title") or "Drawing"), 11.0))
    ops.append(
        text_mm(
            tb_x + 4.0,
            tb_y + 11.0,
            f"Sheet: {spec.get('template')}  Scale: {spec.get('scale', 1.0):.3f}",
            7.5,
        )
    )
    author = str(spec.get("author") or "Automaton-FreeCAD")
    ops.append(text_mm(tb_x + 4.0, tb_y + 4.5, f"Author: {author}", 7.5))

    # Draw each projected view with HLR visible (solid) and hidden (dashed) edges
    for rv in rendered_views:
        cx_mm = float(rv["x_mm"])
        cy_mm = float(rv["y_mm"])
        scale = float(rv["scale"])
        ox, oy = float(rv["center_x"]), float(rv["center_y"])

        if rv["hidden"]:
            ops.append("0.55 0.58 0.62 RG 0.35 w [3 2] 0 d")
            for poly in rv["hidden"]:
                x0 = (cx_mm + (poly[0][0] - ox) * scale) * _MM_TO_PT
                y0 = (cy_mm + (poly[0][1] - oy) * scale) * _MM_TO_PT
                ops.append(f"{x0:.2f} {y0:.2f} m")
                for px, py in poly[1:]:
                    ops.append(
                        f"{(cx_mm + (px - ox) * scale) * _MM_TO_PT:.2f} "
                        f"{(cy_mm + (py - oy) * scale) * _MM_TO_PT:.2f} l"
                    )
                ops.append("S")

        if rv["visible"]:
            ops.append("0.05 0.08 0.12 RG 0.65 w [] 0 d")
            for poly in rv["visible"]:
                x0 = (cx_mm + (poly[0][0] - ox) * scale) * _MM_TO_PT
                y0 = (cy_mm + (poly[0][1] - oy) * scale) * _MM_TO_PT
                ops.append(f"{x0:.2f} {y0:.2f} m")
                for px, py in poly[1:]:
                    ops.append(
                        f"{(cx_mm + (px - ox) * scale) * _MM_TO_PT:.2f} "
                        f"{(cy_mm + (py - oy) * scale) * _MM_TO_PT:.2f} l"
                    )
                ops.append("S")

        ops.append("[] 0 d 0.10 0.12 0.15 rg")
        label_y = cy_mm - float(rv["half_h_mm"]) - 6.0
        ops.append(text_mm(cx_mm - 12.0, max(14.0, label_y), str(rv["view_type"]).upper(), 8.0))

    # Dimensions block (bottom-left)
    dims = spec.get("dimensions") or []
    if dims:
        dy = 14.0 + len(dims) * 4.5
        ops.append(text_mm(14.0, dy + 4.0, "DIMENSIONS (mm)", 8.0))
        for d in dims:
            ops.append(text_mm(14.0, dy, f"{d['label']}: {float(d['value_mm']):.3f} mm", 7.0))
            dy -= 4.2

    # BOM table block (top-right above title block)
    bom_rows = spec.get("bom_rows") or []
    if bom_rows:
        by = tb_y + tb_h + 6.0 + len(bom_rows) * 4.5
        ops.append(text_mm(tb_x, by + 4.5, "BILL OF MATERIALS", 8.0))
        for row in bom_rows:
            line = (
                f"{row['part_name']}  x{row['quantity']}  ({float(row['unit_volume_mm3']):.1f} mm3)"
            )
            ops.append(text_mm(tb_x, by, line, 7.0))
            by -= 4.2

    stream = "\n".join(ops).encode("ascii", errors="replace")
    objects: list[bytes] = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        (
            f"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 {w_pt:.2f} {h_pt:.2f}] "
            "/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n"
        ).encode("ascii"),
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"5 0 obj << /Length {len(stream)} >> stream\n".encode("ascii")
        + stream
        + b"\nendstream endobj\n",
    ]

    buf = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)

    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(buf)


def _build_svg_text(
    width_mm: float,
    height_mm: float,
    spec: dict[str, Any],
    rendered_views: list[dict[str, Any]],
) -> str:
    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width_mm}mm" height="{height_mm}mm" '
        f'viewBox="0 0 {width_mm:.2f} {height_mm:.2f}">',
        f'<rect x="0" y="0" width="{width_mm:.2f}" height="{height_mm:.2f}" fill="#ffffff"/>',
        f'<rect x="10" y="10" width="{width_mm - 20:.2f}" height="{height_mm - 20:.2f}" '
        'fill="none" stroke="#222" stroke-width="0.6"/>',
    ]

    def flip_y(y_bottom_mm: float) -> float:
        return height_mm - y_bottom_mm

    for rv in rendered_views:
        cx = float(rv["x_mm"])
        cy = float(rv["y_mm"])
        scale = float(rv["scale"])
        ox, oy = float(rv["center_x"]), float(rv["center_y"])

        for poly in rv["hidden"]:
            pts = " ".join(
                f"{cx + (px - ox) * scale:.2f},{flip_y(cy + (py - oy) * scale):.2f}"
                for px, py in poly
            )
            parts.append(
                f'<polyline points="{pts}" fill="none" stroke="#888" stroke-width="0.25" '
                'stroke-dasharray="2,1.2"/>'
            )
        for poly in rv["visible"]:
            pts = " ".join(
                f"{cx + (px - ox) * scale:.2f},{flip_y(cy + (py - oy) * scale):.2f}"
                for px, py in poly
            )
            parts.append(
                f'<polyline points="{pts}" fill="none" stroke="#111" stroke-width="0.45"/>'
            )
        label_y = flip_y(max(14.0, cy - float(rv["half_h_mm"]) - 6.0))
        parts.append(
            f'<text x="{cx:.2f}" y="{label_y:.2f}" font-family="Helvetica,Arial,sans-serif" '
            f'font-size="4" text-anchor="middle" fill="#111">'
            f"{html.escape(str(rv['view_type']).upper())}</text>"
        )

    tb_w, tb_h = 95.0, 26.0
    tb_x = width_mm - 10.0 - tb_w
    tb_y_bottom = 10.0
    tb_y_top = flip_y(tb_y_bottom + tb_h)
    title = html.escape(str(spec.get("title") or "Drawing"))
    scale_val = float(spec.get("scale", 1.0))
    meta = html.escape(f"Sheet: {spec.get('template')}  Scale: {scale_val:.3f}")
    author = html.escape(f"Author: {spec.get('author') or 'Automaton-FreeCAD'}")
    parts.append(
        f'<rect x="{tb_x:.2f}" y="{tb_y_top:.2f}" width="{tb_w:.2f}" height="{tb_h:.2f}" '
        'fill="none" stroke="#222" stroke-width="0.5"/>'
    )
    parts.append(
        f'<text x="{tb_x + 4:.2f}" y="{flip_y(tb_y_bottom + 18.0):.2f}" '
        f'font-family="Helvetica,Arial,sans-serif" font-size="4.2" fill="#111">{title}</text>'
    )
    parts.append(
        f'<text x="{tb_x + 4:.2f}" y="{flip_y(tb_y_bottom + 11.0):.2f}" '
        f'font-family="Helvetica,Arial,sans-serif" font-size="2.8" fill="#111">{meta}</text>'
    )
    parts.append(
        f'<text x="{tb_x + 4:.2f}" y="{flip_y(tb_y_bottom + 4.5):.2f}" '
        f'font-family="Helvetica,Arial,sans-serif" font-size="2.8" fill="#111">{author}</text>'
    )

    dims = spec.get("dimensions") or []
    if dims:
        dy = 14.0 + len(dims) * 4.5
        parts.append(
            f'<text x="14.00" y="{flip_y(dy + 4.0):.2f}" '
            'font-family="Helvetica,Arial,sans-serif" font-size="3.0" fill="#111">'
            "DIMENSIONS (mm)</text>"
        )
        for d in dims:
            d_text = html.escape(f"{d['label']}: {float(d['value_mm']):.3f} mm")
            parts.append(
                f'<text x="14.00" y="{flip_y(dy):.2f}" '
                'font-family="Helvetica,Arial,sans-serif" font-size="2.6" fill="#111">'
                f"{d_text}</text>"
            )
            dy -= 4.2

    bom_rows = spec.get("bom_rows") or []
    if bom_rows:
        by = tb_y_bottom + tb_h + 6.0 + len(bom_rows) * 4.5
        parts.append(
            f'<text x="{tb_x:.2f}" y="{flip_y(by + 4.5):.2f}" '
            'font-family="Helvetica,Arial,sans-serif" font-size="3.0" fill="#111">'
            "BILL OF MATERIALS</text>"
        )
        for row in bom_rows:
            r_text = html.escape(
                f"{row['part_name']}  x{row['quantity']}  ({float(row['unit_volume_mm3']):.1f} mm3)"
            )
            parts.append(
                f'<text x="{tb_x:.2f}" y="{flip_y(by):.2f}" '
                'font-family="Helvetica,Arial,sans-serif" font-size="2.6" fill="#111">'
                f"{r_text}</text>"
            )
            by -= 4.2

    parts.append("</svg>\n")
    return "\n".join(parts)


def handle_new_drawing(params: dict[str, Any]) -> dict[str, Any]:
    template = str(params.get("template") or "A4_Landscape")
    if template not in SHEET_SIZES_MM:
        supported = ", ".join(SHEET_SIZES_MM)
        raise ValueError(f"Unsupported template '{template}'. Expected one of: {supported}.")
    title = str(params.get("title") or "Engineering Drawing").strip()
    author = str(params.get("author") or "Automaton-FreeCAD").strip()
    raw_page_name = params.get("page_name")
    if raw_page_name is None:
        page_name = "DrawingPage"
    else:
        page_name = str(raw_page_name).strip()
        if not page_name:
            raise ValueError("page_name must not be empty or whitespace.")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)
    width_mm, height_mm = SHEET_SIZES_MM[template]
    tpl_path = _find_svg_template(template)

    doc.openTransaction("NewDrawing")
    tx_open = True
    try:
        page = doc.addObject("TechDraw::DrawPage", page_name)
        tmpl = doc.addObject("TechDraw::DrawSVGTemplate", f"{page_name}Template")
        tmpl.Template = tpl_path
        page.Template = tmpl
        spec: dict[str, Any] = {
            "template": template,
            "width_mm": width_mm,
            "height_mm": height_mm,
            "title": title,
            "author": author,
            "scale": 1.0,
            "views": [],
            "dimensions": [],
            "bom_rows": [],
        }
        _save_spec(page, spec)
        doc.recompute()
        errors = collect_state_errors(page)
        if errors:
            raise RuntimeError(f"Drawing page creation failed: {'; '.join(errors)}")
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "page_name": str(page.Name),
            "template": template,
            "width_mm": width_mm,
            "height_mm": height_mm,
            "title": title,
        }
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_add_drawing_views(params: dict[str, Any]) -> dict[str, Any]:
    raw_sources = [str(n) for n in (params.get("source_objects") or [])]
    if not raw_sources:
        raise ValueError("source_objects must contain at least one body or assembly name.")
    raw_views = params.get("views")
    if raw_views is None:
        views = ["front", "top", "right", "isometric"]
    else:
        views = [str(v).strip().lower() for v in raw_views]
        if not views:
            raise ValueError("views must not be empty when specified explicitly.")
    for v in views:
        if v not in VIEW_DIRS:
            supported = ", ".join(VIEW_DIRS)
            raise ValueError(f"Unsupported view '{v}'. Expected one of: {supported}.")
    scale_raw = params.get("scale")
    explicit_scale = require_positive(scale_raw, "scale") if scale_raw is not None else None
    page_name = params.get("page_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("AddDrawingViews")
    tx_open = True
    try:
        page = _resolve_page(doc, str(page_name) if page_name else None)
        spec = _load_spec(page)
        sources = _expand_source_objects(doc, raw_sources)
        compound = _shapes_compound(sources)

        existing_views = spec.get("views") or []
        width_mm = float(spec["width_mm"])
        height_mm = float(spec["height_mm"])
        usable_x_min, usable_x_max = 22.0, width_mm - 22.0
        usable_y_min, usable_y_max = 46.0, height_mm - 20.0
        total_slots = len(existing_views) + len(views)
        cols = 2 if total_slots > 1 else 1
        rows = (total_slots + cols - 1) // cols
        cell_w = (usable_x_max - usable_x_min) / cols
        cell_h = (usable_y_max - usable_y_min) / rows

        # Project once to compute auto-fit scale cleanly across all views
        max_extent_ratio = 0.0
        total_edges = 0
        for v in views:
            vis, hid = _project_view_polylines(compound, VIEW_DIRS[v])
            total_edges += len(vis) + len(hid)
            all_p = vis + hid
            bx0, by0, bx1, by1 = _polyline_bounds(all_p)
            bw = max(bx1 - bx0, 1e-6)
            bh = max(by1 - by0, 1e-6)
            max_extent_ratio = max(max_extent_ratio, bw / (cell_w * 0.72), bh / (cell_h * 0.68))

        if total_edges == 0:
            raise RuntimeError("Drawing view projection produced zero visible or hidden edges.")

        scale = (
            explicit_scale if explicit_scale is not None else (1.0 / max(max_extent_ratio, 1e-6))
        )
        spec["scale"] = float(scale)

        views_added: list[dict[str, Any]] = []
        base_idx = len(existing_views)
        for idx, v in enumerate(views):
            slot = base_idx + idx
            col = slot % cols
            row = slot // cols
            cx = usable_x_min + (col + 0.5) * cell_w
            cy = usable_y_max - (row + 0.5) * cell_h

            vp = doc.addObject("TechDraw::DrawViewPart", f"View_{v}")
            vp.Source = sources
            vp.Direction = FreeCAD.Vector(*VIEW_DIRS[v])
            vp.ScaleType = "Custom"
            vp.Scale = float(scale)
            vp.X = cx
            vp.Y = cy
            page.addView(vp)

            entry = {
                "name": str(vp.Name),
                "view_type": v,
                "x_mm": float(cx),
                "y_mm": float(cy),
                "scale": float(scale),
                "source_names": [str(s.Name) for s in sources],
            }
            spec["views"].append(entry)
            views_added.append(
                {"name": str(vp.Name), "view_type": v, "x_mm": float(cx), "y_mm": float(cy)}
            )

        _save_spec(page, spec)
        doc.recompute()
        for entry in views_added:
            vp_obj = doc.getObject(entry["name"])
            errs = collect_state_errors(vp_obj)
            if errs:
                raise RuntimeError(f"Drawing view failed: {'; '.join(errs)}")
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "page_name": str(page.Name),
            "scale": float(scale),
            "views_added": views_added,
        }
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_add_drawing_dimension(params: dict[str, Any]) -> dict[str, Any]:
    label = str(params["label"]).strip()
    if not label:
        raise ValueError("Dimension label must not be empty.")
    value_mm = require_positive(params["value_mm"], "value_mm")
    view_name = str(params.get("view_name") or "").strip()
    page_name = params.get("page_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("AddDrawingDimension")
    tx_open = True
    try:
        page = _resolve_page(doc, str(page_name) if page_name else None)
        spec = _load_spec(page)
        if view_name:
            v_obj = doc.getObject(view_name)
            page_view_names = {str(v.Name) for v in getattr(page, "Views", ())}
            if (
                v_obj is None
                or getattr(v_obj, "TypeId", "") != "TechDraw::DrawViewPart"
                or str(v_obj.Name) not in page_view_names
            ):
                raise ValueError(f"View '{view_name}' not found on drawing page '{page.Name}'.")
        anno = doc.addObject("TechDraw::DrawViewAnnotation", f"Dim_{len(spec['dimensions']) + 1}")
        anno.Text = [f"{label}: {value_mm:.3f} mm"]
        anno.X = 35.0
        anno.Y = 24.0 + len(spec["dimensions"]) * 6.0
        page.addView(anno)
        spec["dimensions"].append(
            {
                "label": label,
                "value_mm": value_mm,
                "unit": "mm",
                "view_name": view_name,
            }
        )
        _save_spec(page, spec)
        doc.recompute()
        errs = collect_state_errors(anno)
        if errs:
            raise RuntimeError(f"Drawing dimension annotation failed: {'; '.join(errs)}")
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "page_name": str(page.Name),
            "annotation_name": str(anno.Name),
            "label": label,
            "value_mm": value_mm,
            "dimension_count": len(spec["dimensions"]),
        }
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_add_bom_table(params: dict[str, Any]) -> dict[str, Any]:
    assembly_name = params.get("assembly_name")
    density_g_cm3 = params.get("density_g_cm3")
    page_name = params.get("page_name")
    document_name = params.get("document_name")

    bom = handle_extract_bom(
        {
            "assembly_name": assembly_name,
            "density_g_cm3": density_g_cm3,
            "document_name": document_name,
        }
    )
    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("AddBomTable")
    tx_open = True
    try:
        page = _resolve_page(doc, str(page_name) if page_name else None)
        spec = _load_spec(page)
        anno = doc.addObject("TechDraw::DrawViewAnnotation", "BomTable")
        anno.Text = [
            f"{item['part_name']} x{item['quantity']} ({float(item['unit_volume_mm3']):.1f} mm3)"
            for item in bom["items"]
        ]
        anno.X = float(spec["width_mm"]) - 57.5
        anno.Y = 46.0 + len(bom["items"]) * 3.0
        page.addView(anno)
        spec["bom_rows"] = bom["items"]
        _save_spec(page, spec)
        doc.recompute()
        errs = collect_state_errors(anno)
        if errs:
            raise RuntimeError(f"Drawing BOM table annotation failed: {'; '.join(errs)}")
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "page_name": str(page.Name),
            "annotation_name": str(anno.Name),
            "row_count": len(bom["items"]),
            "total_components": int(bom["total_components"]),
        }
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_export_drawing(params: dict[str, Any]) -> dict[str, Any]:
    raw_path = str(params["output_path"]).strip()
    if not raw_path:
        raise ValueError("output_path must not be empty.")
    out_path = Path(raw_path).expanduser().resolve()
    ext = out_path.suffix.lower()
    ext_fmt = _FORMAT_EXTENSIONS.get(ext, "")

    fmt_param = params.get("format")
    if fmt_param:
        fmt = str(fmt_param).strip().lower().lstrip(".")
        if ext_fmt and ext_fmt != fmt:
            raise ValueError(
                f"Drawing format '{fmt}' does not match output_path extension '{ext}'."
            )
    else:
        fmt = ext_fmt
    if fmt not in ("pdf", "svg", "dxf"):
        raise ValueError(f"Unsupported drawing format '{fmt_param or ext}'. Use pdf, svg, or dxf.")

    page_name = params.get("page_name")
    document_name = params.get("document_name")
    doc = resolve_document(str(document_name) if document_name else None)
    page = _resolve_page(doc, str(page_name) if page_name else None)
    spec = _load_spec(page)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        out_path.unlink()

    rendered_views: list[dict[str, Any]] = []
    vis_count = 0
    hid_count = 0
    default_scale = float(spec.get("scale", 1.0))
    view_entries = list(spec.get("views") or [])
    for v_entry in view_entries:
        sources = _expand_source_objects(doc, list(v_entry["source_names"]))
        compound = _shapes_compound(sources)
        vis, hid = _project_view_polylines(compound, VIEW_DIRS[str(v_entry["view_type"])])
        bx0, by0, bx1, by1 = _polyline_bounds(vis + hid)
        v_scale = float(v_entry.get("scale", default_scale))
        vis_count += len(vis)
        hid_count += len(hid)
        rendered_views.append(
            {
                "view_type": v_entry["view_type"],
                "x_mm": v_entry["x_mm"],
                "y_mm": v_entry["y_mm"],
                "scale": v_scale,
                "center_x": 0.5 * (bx0 + bx1),
                "center_y": 0.5 * (by0 + by1),
                "half_h_mm": 0.5 * (by1 - by0) * v_scale,
                "visible": vis,
                "hidden": hid,
            }
        )

    if view_entries and (vis_count + hid_count == 0):
        raise RuntimeError(
            "Drawing export failed: projected views produced zero visible or hidden edges."
        )

    if fmt == "dxf":
        TechDraw.writeDXFPage(page, str(out_path))
    elif fmt == "svg":
        svg = _build_svg_text(
            float(spec["width_mm"]), float(spec["height_mm"]), spec, rendered_views
        )
        out_path.write_text(svg, encoding="utf-8")
    elif fmt == "pdf":
        pdf = _build_pdf_bytes(
            float(spec["width_mm"]), float(spec["height_mm"]), spec, rendered_views
        )
        out_path.write_bytes(pdf)

    if not out_path.is_file() or out_path.stat().st_size <= 0:
        raise RuntimeError(f"Drawing export produced an empty file: {out_path}")

    return {
        "document_name": str(doc.Name),
        "page_name": str(page.Name),
        "format": fmt,
        "output_path": str(out_path),
        "size_bytes": int(out_path.stat().st_size),
        "view_count": len(rendered_views),
        "visible_edge_count": vis_count,
        "hidden_edge_count": hid_count,
    }

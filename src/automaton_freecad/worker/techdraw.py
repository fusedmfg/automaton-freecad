"""TechDraw 2D engineering drawings, section/detail views, annotations, and PDF/SVG/DXF R12 export.

Pure stdlib + native FreeCAD TechDraw/Part APIs (works headless on Windows & Linux CI
with zero Qt/GUI/ReportLab dependencies).
"""

from __future__ import annotations

import glob
import json
import math
import os
import tempfile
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
    require_finite,
    require_positive,
    resolve_document,
)
from techdraw_geometry import (
    DrawingScene,
    append_center_line,
    append_center_mark,
    append_detail_callout,
    append_gdt_fcf,
    append_section_cut_line,
    append_surface_finish_symbol,
    build_dxf_text,
    build_pdf_bytes,
    build_svg_text,
    clip_polylines_to_circle,
    hatch_polygon_rings,
)

SPEC_PROP = "AutomatonDrawingSpec"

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

SECTION_PLANE_NORMALS: dict[str, tuple[float, float, float]] = {
    "XY": (0.0, 0.0, 1.0),
    "TopXY": (0.0, 0.0, 1.0),
    "XZ": (0.0, 1.0, 0.0),
    "FrontXZ": (0.0, 1.0, 0.0),
    "YZ": (1.0, 0.0, 0.0),
    "RightYZ": (1.0, 0.0, 0.0),
}

GDT_CHARACTERISTICS: tuple[str, ...] = (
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

MATERIAL_CONDITIONS: tuple[str, ...] = ("RFS", "MMC", "LMC")
SURFACE_FINISH_TYPES: tuple[str, ...] = (
    "basic",
    "material_removal_required",
    "material_removal_prohibited",
)
SURFACE_PARAMS: tuple[str, ...] = ("Ra", "Rz", "Rmax", "Rt", "Rq")
SURFACE_LAY_SYMBOLS: tuple[str, ...] = ("=", "perp", "X", "M", "C", "R", "P")
CENTER_LINE_ORIENTATIONS: tuple[str, ...] = ("horizontal", "vertical", "both")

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


def _resolve_view_entry(spec: dict[str, Any], view_name: str, page_name: str) -> dict[str, Any]:
    target = str(view_name).strip()
    for entry in spec.get("views") or []:
        if str(entry.get("name")) == target:
            return dict(entry)
    raise ValueError(f"View '{view_name}' not found on drawing page '{page_name}'.")


def _require_vec(raw: Any, length: int, name: str) -> list[float]:
    if not isinstance(raw, (list, tuple)) or len(raw) != length:
        raise ValueError(f"{name} must be a list of exactly {length} numbers.")
    return [require_finite(v, f"{name}[{i}]") for i, v in enumerate(raw)]


def _dot3(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross3(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm3(v: tuple[float, float, float], name: str) -> tuple[float, float, float]:
    mag = math.sqrt(_dot3(v, v))
    if mag <= 1e-12:
        raise ValueError(f"{name} must be a non-zero vector.")
    return (v[0] / mag, v[1] / mag, v[2] / mag)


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


def _edge_to_points_3d(edge: Any) -> list[Any]:
    pts: list[Any] = []
    try:
        pts = list(edge.discretize(Deflection=0.1))
    except Exception:
        pts = []
    if len(pts) < 2:
        try:
            t0 = float(edge.FirstParameter)
            t1 = float(edge.LastParameter)
            n_seg = 24
            if t1 > t0:
                pts = [edge.valueAt(t0 + (t1 - t0) * i / n_seg) for i in range(n_seg + 1)]
        except Exception:
            pts = []
    if len(pts) < 2:
        pts = [v.Point for v in edge.Vertexes]
    return pts


def _wire_to_closed_ring_2d(
    wire: Any,
    u_axis: tuple[float, float, float],
    v_axis: tuple[float, float, float],
) -> list[tuple[float, float]]:
    pts3d: list[Any] = []
    try:
        pts3d = list(wire.discretize(Deflection=0.1))
    except Exception:
        pts3d = []
    if len(pts3d) < 3:
        pts3d = []
        edges = list(getattr(wire, "OrderedEdges", ())) or list(getattr(wire, "Edges", ()))
        for edge in edges:
            epts = _edge_to_points_3d(edge)
            if not epts:
                continue
            if not pts3d:
                pts3d.extend(epts)
            else:
                if (epts[0] - pts3d[-1]).Length <= 1e-4:
                    pts3d.extend(epts[1:])
                elif (epts[-1] - pts3d[-1]).Length <= 1e-4:
                    pts3d.extend(list(reversed(epts))[1:])
                else:
                    pts3d.extend(epts)
    if len(pts3d) < 3:
        return []
    ring = [
        (
            _dot3((float(p.x), float(p.y), float(p.z)), u_axis),
            _dot3((float(p.x), float(p.y), float(p.z)), v_axis),
        )
        for p in pts3d
    ]
    if math.hypot(ring[0][0] - ring[-1][0], ring[0][1] - ring[-1][1]) > 1e-9:
        ring.append(ring[0])
    return ring


def _probe_project_basis(
    direction: tuple[float, float, float],
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Recover exact (u_axis, v_axis) used by TechDraw.projectEx via 3 unit probe edges."""
    dv = FreeCAD.Vector(*direction)
    probes = (
        (FreeCAD.Vector(1.0, 0.0, 0.0), FreeCAD.Vector(2.0, 0.0, 0.0)),
        (FreeCAD.Vector(0.0, 1.0, 0.0), FreeCAD.Vector(0.0, 2.0, 0.0)),
        (FreeCAD.Vector(0.0, 0.0, 1.0), FreeCAD.Vector(0.0, 0.0, 2.0)),
    )
    u_cols: list[float] = []
    v_cols: list[float] = []
    for p0, p1 in probes:
        edge = Part.makeLine(p0, p1)
        res = TechDraw.projectEx(edge, dv)
        edges = [ed for sh in res if sh is not None and not sh.isNull() for ed in sh.Edges]
        if edges:
            vs = [v.Point for v in edges[0].Vertexes]
            if len(vs) >= 2:
                mx = 0.5 * (float(vs[0].x) + float(vs[1].x)) / 1.5
                my = 0.5 * (float(vs[0].y) + float(vs[1].y)) / 1.5
                u_cols.append(mx)
                v_cols.append(my)
                continue
        u_cols.append(0.0)
        v_cols.append(0.0)
    u_axis = _norm3((u_cols[0], u_cols[1], u_cols[2]), "projected u_axis")
    v_axis = _norm3((v_cols[0], v_cols[1], v_cols[2]), "projected v_axis")
    return u_axis, v_axis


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


def _resolve_section_plane(
    params: dict[str, Any],
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    plane = params.get("plane")
    raw_normal = params.get("plane_normal")
    raw_origin = params.get("plane_origin_mm")
    offset_mm = require_finite(params.get("offset_mm", 0.0), "offset_mm")
    flip = bool(params.get("flip_direction", False))

    if plane is not None and raw_normal is not None:
        raise ValueError("Specify either plane or plane_normal, not both.")

    if plane is not None:
        plane_key = str(plane).strip()
        if plane_key not in SECTION_PLANE_NORMALS:
            supported = ", ".join(SECTION_PLANE_NORMALS)
            raise ValueError(f"Unsupported section plane '{plane_key}'. Expected: {supported}.")
        base_n = SECTION_PLANE_NORMALS[plane_key]
        origin = (base_n[0] * offset_mm, base_n[1] * offset_mm, base_n[2] * offset_mm)
        view_n = base_n
    elif raw_normal is not None:
        n_list = _require_vec(raw_normal, 3, "plane_normal")
        base_n = _norm3((n_list[0], n_list[1], n_list[2]), "plane_normal")
        if raw_origin is not None:
            o_list = _require_vec(raw_origin, 3, "plane_origin_mm")
            origin = (
                o_list[0] + base_n[0] * offset_mm,
                o_list[1] + base_n[1] * offset_mm,
                o_list[2] + base_n[2] * offset_mm,
            )
        else:
            origin = (base_n[0] * offset_mm, base_n[1] * offset_mm, base_n[2] * offset_mm)
        view_n = base_n
    else:
        raise ValueError("Section view requires either plane or plane_normal.")

    if flip:
        view_n = (-view_n[0], -view_n[1], -view_n[2])
    return origin, view_n


def _is_planar_on_cut_plane(
    face: Any,
    origin: Any,
    vn: Any,
    expected_sign: float,
    *,
    tol_dist: float = 1e-3,
    tol_dot: float = 0.999,
) -> bool:
    surf = getattr(face, "Surface", None)
    if surf is None:
        return False
    surf_type = str(getattr(surf, "TypeId", ""))
    if "Plane" not in surf_type and not isinstance(surf, Part.Plane):
        return False
    dist = abs((face.CenterOfMass - origin).dot(vn))
    if dist > tol_dist:
        return False
    try:
        u0, u1, v0, v1 = face.ParameterRange
        n_vec = face.normalAt(0.5 * (u0 + u1), 0.5 * (v0 + v1))
        if n_vec.Length <= 1e-9:
            return False
        n_vec.normalize()
    except Exception:
        return False
    return float(n_vec.dot(vn)) * expected_sign >= tol_dot


def _boxes_overlap(bb1: Any, bb2: Any, tol: float = 1e-3) -> bool:
    return not (
        bb1.XMax < bb2.XMin - tol
        or bb2.XMax < bb1.XMin - tol
        or bb1.YMax < bb2.YMin - tol
        or bb2.YMax < bb1.YMin - tol
        or bb1.ZMax < bb2.ZMin - tol
        or bb2.ZMax < bb1.ZMin - tol
    )


def _compute_section_geometry(
    compound: Any,
    origin_tuple: tuple[float, float, float],
    view_normal_tuple: tuple[float, float, float],
    hatch_spacing_mm: float,
    hatch_angle_deg: float,
) -> dict[str, Any]:
    origin = FreeCAD.Vector(*origin_tuple)
    vn = FreeCAD.Vector(*view_normal_tuple)
    vn.normalize()
    rot = FreeCAD.Rotation(FreeCAD.Vector(0.0, 0.0, 1.0), vn)
    u_axis, v_axis = _probe_project_basis(view_normal_tuple)

    solids = list(getattr(compound, "Solids", ()))
    if not solids:
        solids = [compound]

    half_solids: list[Any] = []
    cut_faces: list[Any] = []

    for solid in solids:
        bb = solid.BoundBox
        half_len = (
            max(bb.XLength, bb.YLength, bb.ZLength, 10.0) * 4.0
            + (origin - bb.Center).Length * 2.0
            + 100.0
        )
        hs_neg = Part.makeBox(
            2.0 * half_len,
            2.0 * half_len,
            half_len,
            FreeCAD.Vector(-half_len, -half_len, -half_len),
        )
        hs_neg.Placement = FreeCAD.Placement(origin, rot)
        hs_pos = Part.makeBox(
            2.0 * half_len,
            2.0 * half_len,
            half_len,
            FreeCAD.Vector(-half_len, -half_len, 0.0),
        )
        hs_pos.Placement = FreeCAD.Placement(origin, rot)

        c_neg = solid.common(hs_neg)
        c_pos = solid.common(hs_pos)
        if c_neg is not None and not c_neg.isNull() and getattr(c_neg, "Solids", ()):
            half_solids.append(c_neg)

        hn_faces = [
            f
            for f in getattr(c_neg, "Faces", ())
            if f.Area > 1e-6 and _is_planar_on_cut_plane(f, origin, vn, 1.0)
        ]
        hp_faces = [
            f
            for f in getattr(c_pos, "Faces", ())
            if f.Area > 1e-6 and _is_planar_on_cut_plane(f, origin, vn, -1.0)
        ]
        for fn in hn_faces:
            for fp in hp_faces:
                if not _boxes_overlap(fn.BoundBox, fp.BoundBox):
                    continue
                inter = fn.common(fp)
                if inter is None or inter.isNull():
                    continue
                for cf in getattr(inter, "Faces", ()):
                    if cf.Area > 1e-6:
                        cut_faces.append(cf)

    if not cut_faces:
        raise ValueError(
            "Section plane does not intersect any solid interior (0 cut faces); "
            "adjust offset_mm or plane_origin_mm."
        )

    half_compound = half_solids[0] if len(half_solids) == 1 else Part.makeCompound(half_solids)
    visible, hidden = _project_view_polylines(half_compound, view_normal_tuple)

    cut_boundaries: list[list[tuple[float, float]]] = []
    hatch_lines: list[list[tuple[float, float]]] = []
    for cf in cut_faces:
        rings: list[list[tuple[float, float]]] = []
        for wire in getattr(cf, "Wires", ()):
            ring = _wire_to_closed_ring_2d(wire, u_axis, v_axis)
            if len(ring) >= 4:
                rings.append(ring)
                cut_boundaries.append(ring)
        if rings:
            segs = hatch_polygon_rings(rings, hatch_spacing_mm, hatch_angle_deg)
            for pa, pb in segs:
                hatch_lines.append([pa, pb])

    return {
        "u_axis": u_axis,
        "v_axis": v_axis,
        "half_compound": half_compound,
        "cut_faces": cut_faces,
        "visible": visible,
        "hidden": hidden,
        "cut_boundaries": cut_boundaries,
        "hatch_lines": hatch_lines,
        "cut_face_count": len(cut_faces),
        "hatch_line_count": len(hatch_lines),
    }


def _to_sheet_polylines(
    polylines: list[list[tuple[float, float]]],
    cx_mm: float,
    cy_mm: float,
    ox: float,
    oy: float,
    scale: float,
) -> list[list[tuple[float, float]]]:
    return [
        [(cx_mm + (px - ox) * scale, cy_mm + (py - oy) * scale) for px, py in poly]
        for poly in polylines
        if len(poly) >= 2
    ]


def _render_view_data(
    doc: Any,
    spec: dict[str, Any],
    v_entry: dict[str, Any],
    cache: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    name = str(v_entry["name"])
    if name in cache:
        return cache[name]

    default_scale = float(spec.get("scale", 1.0))
    v_scale = float(v_entry.get("scale", default_scale))
    vx = float(v_entry["x_mm"])
    vy = float(v_entry["y_mm"])
    v_type = str(v_entry.get("view_type") or "front")
    view_kind = str(
        v_entry.get("view_kind")
        or (
            "section" if v_type == "section" else "detail" if v_type == "detail" else "orthographic"
        )
    )

    if view_kind == "orthographic":
        sources = _expand_source_objects(doc, list(v_entry["source_names"]))
        compound = _shapes_compound(sources)
        direction = VIEW_DIRS[v_type]
        u_axis, v_axis = _probe_project_basis(direction)
        vis, hid = _project_view_polylines(compound, direction)
        bx0, by0, bx1, by1 = _polyline_bounds(vis + hid)
        ox = 0.5 * (bx0 + bx1)
        oy = 0.5 * (by0 + by1)
        rv = {
            "name": name,
            "view_kind": view_kind,
            "view_type": v_type,
            "label": str(v_entry.get("label") or v_type.upper()),
            "short_label": str(v_entry.get("short_label") or ""),
            "x_mm": vx,
            "y_mm": vy,
            "scale": v_scale,
            "center_x": ox,
            "center_y": oy,
            "half_w_mm": 0.5 * (bx1 - bx0) * v_scale,
            "half_h_mm": 0.5 * (by1 - by0) * v_scale,
            "sheet_visible": _to_sheet_polylines(vis, vx, vy, ox, oy, v_scale),
            "sheet_hidden": _to_sheet_polylines(hid, vx, vy, ox, oy, v_scale),
            "sheet_cut_boundaries": [],
            "sheet_hatch_lines": [],
            "direction": direction,
            "u_axis": u_axis,
            "v_axis": v_axis,
            "parent_view_name": None,
            "visible_count": len(vis),
            "hidden_count": len(hid),
            "hatch_count": 0,
            "_raw_compound": compound,
        }
    elif view_kind == "section":
        sources = _expand_source_objects(doc, list(v_entry["source_names"]))
        compound = _shapes_compound(sources)
        origin_list = [float(c) for c in v_entry["plane_origin_mm"]]
        vn_list = [float(c) for c in v_entry["view_normal"]]
        origin_t = (origin_list[0], origin_list[1], origin_list[2])
        vn_t = (vn_list[0], vn_list[1], vn_list[2])
        if v_scale <= 0.0:
            raise ValueError(f"Section view '{name}' has non-positive scale ({v_scale}).")
        model_hatch_spacing = float(v_entry.get("hatch_spacing_mm", 2.5)) / v_scale
        sec = _compute_section_geometry(
            compound,
            origin_t,
            vn_t,
            model_hatch_spacing,
            float(v_entry.get("hatch_angle_deg", 45.0)),
        )
        bounds_src = sec["visible"] + sec["hidden"] + sec["cut_boundaries"]
        bx0, by0, bx1, by1 = _polyline_bounds(bounds_src)
        ox = 0.5 * (bx0 + bx1)
        oy = 0.5 * (by0 + by1)
        s_vis = _to_sheet_polylines(sec["visible"], vx, vy, ox, oy, v_scale)
        s_hid = _to_sheet_polylines(sec["hidden"], vx, vy, ox, oy, v_scale)
        s_cut = _to_sheet_polylines(sec["cut_boundaries"], vx, vy, ox, oy, v_scale)
        s_hatch = _to_sheet_polylines(sec["hatch_lines"], vx, vy, ox, oy, v_scale)
        rv = {
            "name": name,
            "view_kind": view_kind,
            "view_type": "section",
            "label": str(v_entry["label"]),
            "short_label": str(v_entry.get("short_label") or str(v_entry["label"]).split("-")[0]),
            "x_mm": vx,
            "y_mm": vy,
            "scale": v_scale,
            "center_x": ox,
            "center_y": oy,
            "half_w_mm": 0.5 * (bx1 - bx0) * v_scale,
            "half_h_mm": 0.5 * (by1 - by0) * v_scale,
            "sheet_visible": s_vis,
            "sheet_hidden": s_hid,
            "sheet_cut_boundaries": s_cut,
            "sheet_hatch_lines": s_hatch,
            "direction": vn_t,
            "u_axis": sec["u_axis"],
            "v_axis": sec["v_axis"],
            "plane_origin_mm": origin_t,
            "view_normal": vn_t,
            "parent_view_name": v_entry.get("parent_view_name"),
            "visible_count": len(s_vis) + len(s_cut),
            "hidden_count": len(s_hid),
            "hatch_count": len(s_hatch),
            "_raw_compound": sec["half_compound"],
            "_cut_faces": sec["cut_faces"],
        }
    elif view_kind == "detail":
        parent_name = str(v_entry["parent_view_name"])
        parent_entry = _resolve_view_entry(spec, parent_name, "")
        parent_rv = _render_view_data(doc, spec, parent_entry, cache)
        callout_cx, callout_cy = (
            float(v_entry["callout_center_sheet_mm"][0]),
            float(v_entry["callout_center_sheet_mm"][1]),
        )
        callout_r = float(v_entry["callout_radius_mm"])
        mag = float(v_entry["magnification"])
        detail_r = callout_r * mag

        def _clip_and_magnify(
            polys: list[list[tuple[float, float]]],
        ) -> list[list[tuple[float, float]]]:
            clipped = clip_polylines_to_circle(polys, callout_cx, callout_cy, callout_r)
            return [
                [(vx + (qx - callout_cx) * mag, vy + (qy - callout_cy) * mag) for qx, qy in poly]
                for poly in clipped
            ]

        s_vis = _clip_and_magnify(parent_rv["sheet_visible"])
        s_hid = _clip_and_magnify(parent_rv["sheet_hidden"])
        s_cut = _clip_and_magnify(parent_rv["sheet_cut_boundaries"])
        s_hatch = _clip_and_magnify(parent_rv["sheet_hatch_lines"])
        seg_count = sum(len(p) - 1 for p in (s_vis + s_hid + s_cut + s_hatch))
        rv = {
            "name": name,
            "view_kind": view_kind,
            "view_type": "detail",
            "label": str(v_entry["label"]),
            "short_label": str(v_entry["label"]),
            "x_mm": vx,
            "y_mm": vy,
            "scale": float(parent_rv["scale"]) * mag,
            "center_x": callout_cx,
            "center_y": callout_cy,
            "half_w_mm": detail_r,
            "half_h_mm": detail_r,
            "sheet_visible": s_vis,
            "sheet_hidden": s_hid,
            "sheet_cut_boundaries": s_cut,
            "sheet_hatch_lines": s_hatch,
            "direction": parent_rv["direction"],
            "u_axis": parent_rv["u_axis"],
            "v_axis": parent_rv["v_axis"],
            "parent_view_name": parent_name,
            "callout_center_sheet_mm": (callout_cx, callout_cy),
            "callout_radius_mm": callout_r,
            "detail_radius_mm": detail_r,
            "magnification": mag,
            "clipped_segment_count": seg_count,
            "visible_count": len(s_vis) + len(s_cut),
            "hidden_count": len(s_hid),
            "hatch_count": len(s_hatch),
        }
    else:
        raise ValueError(f"Unsupported view_kind '{view_kind}' on view '{name}'.")

    cache[name] = rv
    return rv


def _compute_parent_cut_line(
    parent_rv: dict[str, Any],
    origin: tuple[float, float, float],
    view_normal: tuple[float, float, float],
) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]]:
    d_parent = _norm3(parent_rv["direction"], "parent direction")
    vn = _norm3(view_normal, "view_normal")
    u_p: tuple[float, float, float] = parent_rv["u_axis"]
    v_p: tuple[float, float, float] = parent_rv["v_axis"]
    scale = float(parent_rv["scale"])
    ox = float(parent_rv["center_x"])
    oy = float(parent_rv["center_y"])
    px = float(parent_rv["x_mm"])
    py = float(parent_rv["y_mm"])

    # Sheet coordinates of plane origin on parent view
    sx = px + (_dot3(origin, u_p) - ox) * scale
    sy = py + (_dot3(origin, v_p) - oy) * scale

    line_dir_3d = _cross3(d_parent, vn)
    lu = _dot3(line_dir_3d, u_p)
    lv = _dot3(line_dir_3d, v_p)
    l_mag = math.hypot(lu, lv)
    if l_mag <= 1e-9:
        lu, lv = 1.0, 0.0
    else:
        lu, lv = lu / l_mag, lv / l_mag

    # Clip line against parent view expanded bounding box
    margin = 6.0
    bx0 = px - float(parent_rv["half_w_mm"]) - margin
    bx1 = px + float(parent_rv["half_w_mm"]) + margin
    by0 = py - float(parent_rv["half_h_mm"]) - margin
    by1 = py + float(parent_rv["half_h_mm"]) + margin

    t_lo, t_hi = -1e9, 1e9
    for coord, d_val, lo, hi in ((sx, lu, bx0, bx1), (sy, lv, by0, by1)):
        if abs(d_val) <= 1e-12:
            if coord < lo or coord > hi:
                t_lo, t_hi = -20.0, 20.0
                break
        else:
            t1 = (lo - coord) / d_val
            t2 = (hi - coord) / d_val
            if t1 > t2:
                t1, t2 = t2, t1
            t_lo = max(t_lo, t1)
            t_hi = min(t_hi, t2)
    if t_hi <= t_lo + 1.0:
        t_lo, t_hi = -20.0, 20.0

    p0 = (sx + t_lo * lu, sy + t_lo * lv)
    p1 = (sx + t_hi * lu, sy + t_hi * lv)

    # Arrows point along -view_normal projected & orthogonalized to cut line
    neg_vn = (-vn[0], -vn[1], -vn[2])
    au = _dot3(neg_vn, u_p)
    av = _dot3(neg_vn, v_p)
    proj = au * lu + av * lv
    au -= proj * lu
    av -= proj * lv
    a_mag = math.hypot(au, av)
    if a_mag <= 1e-9:
        au, av = -lv, lu
    else:
        au, av = au / a_mag, av / a_mag
    return p0, p1, (au, av)


def _auto_view_position(spec: dict[str, Any]) -> tuple[float, float]:
    width_mm = float(spec["width_mm"])
    height_mm = float(spec["height_mm"])
    idx = len(spec.get("views") or [])
    col = idx % 2
    row = (idx // 2) % 2
    x = 75.0 + col * (width_mm - 150.0)
    y = height_mm - 65.0 - row * 65.0
    x = max(35.0, min(width_mm - 35.0, x))
    y = max(55.0, min(height_mm - 35.0, y))
    return (x, y)


def _build_drawing_scene(
    spec: dict[str, Any],
    rendered_views: list[dict[str, Any]],
) -> DrawingScene:
    width_mm = float(spec["width_mm"])
    height_mm = float(spec["height_mm"])
    scene = DrawingScene(width_mm=width_mm, height_mm=height_mm)

    # Outer border and title block (bottom-left origin in mm)
    scene.add_rect(
        10.0,
        10.0,
        width_mm - 20.0,
        height_mm - 20.0,
        layer="BORDER",
        width_mm=0.28,
        color_rgb=(0.15, 0.18, 0.22),
    )
    tb_w, tb_h = 95.0, 26.0
    tb_x = width_mm - 10.0 - tb_w
    tb_y = 10.0
    scene.add_rect(
        tb_x, tb_y, tb_w, tb_h, layer="BORDER", width_mm=0.28, color_rgb=(0.15, 0.18, 0.22)
    )
    scene.add_text(
        tb_x + 4.0,
        tb_y + 18.0,
        str(spec.get("title") or "Drawing"),
        layer="ANNOTATIONS",
        size_pt=11.0,
        color_rgb=(0.10, 0.12, 0.15),
    )
    scene.add_text(
        tb_x + 4.0,
        tb_y + 11.0,
        f"Sheet: {spec.get('template')}  Scale: {float(spec.get('scale', 1.0)):.3f}",
        layer="ANNOTATIONS",
        size_pt=7.5,
        color_rgb=(0.10, 0.12, 0.15),
    )
    author = str(spec.get("author") or "Automaton-FreeCAD")
    scene.add_text(
        tb_x + 4.0,
        tb_y + 4.5,
        f"Author: {author}",
        layer="ANNOTATIONS",
        size_pt=7.5,
        color_rgb=(0.10, 0.12, 0.15),
    )

    by_name = {str(rv["name"]): rv for rv in rendered_views}

    # Draw each view
    for rv in rendered_views:
        for poly in rv["sheet_hidden"]:
            scene.add_polyline(
                poly,
                layer="HIDDEN",
                style="hidden",
                width_mm=0.14,
                color_rgb=(0.55, 0.58, 0.62),
            )
        for poly in rv["sheet_hatch_lines"]:
            scene.add_polyline(
                poly,
                layer="HATCH",
                style="solid",
                width_mm=0.12,
                color_rgb=(0.45, 0.48, 0.52),
            )
        for poly in rv["sheet_visible"]:
            scene.add_polyline(
                poly,
                layer="VISIBLE",
                style="solid",
                width_mm=0.23,
                color_rgb=(0.05, 0.08, 0.12),
            )
        for poly in rv["sheet_cut_boundaries"]:
            scene.add_polyline(
                poly,
                layer="SECTION_CUT",
                style="solid",
                width_mm=0.35,
                color_rgb=(0.05, 0.08, 0.12),
            )
        if rv["view_kind"] == "detail":
            scene.add_circle(
                float(rv["x_mm"]),
                float(rv["y_mm"]),
                float(rv["detail_radius_mm"]),
                layer="DETAIL_BORDER",
                style="phantom",
                width_mm=0.30,
                color_rgb=(0.10, 0.25, 0.72),
            )

        label_y = max(14.0, float(rv["y_mm"]) - float(rv["half_h_mm"]) - 6.0)
        if rv["view_kind"] == "section":
            caption = f"SECTION {rv['label']}"
        elif rv["view_kind"] == "detail":
            caption = f"DETAIL {rv['label']} ({float(rv['magnification']):g}:1)"
        else:
            caption = str(rv["view_type"]).upper()
        scene.add_text(
            float(rv["x_mm"]),
            label_y,
            caption,
            layer="ANNOTATIONS",
            size_pt=8.0,
            align="center",
            color_rgb=(0.10, 0.12, 0.15),
        )

    # Parent view callout overlays (section cut lines & detail circles)
    for rv in rendered_views:
        parent_name = rv.get("parent_view_name")
        if not parent_name or parent_name not in by_name:
            continue
        parent_rv = by_name[parent_name]
        if rv["view_kind"] == "section":
            p0, p1, arrow_dir = _compute_parent_cut_line(
                parent_rv, rv["plane_origin_mm"], rv["view_normal"]
            )
            append_section_cut_line(scene, p0, p1, arrow_dir, str(rv["short_label"]))
        elif rv["view_kind"] == "detail":
            cc = rv["callout_center_sheet_mm"]
            append_detail_callout(
                scene,
                float(cc[0]),
                float(cc[1]),
                float(rv["callout_radius_mm"]),
                str(rv["label"]),
            )

    # Center marks
    for cm in spec.get("center_marks") or []:
        append_center_mark(
            scene,
            float(cm["x_mm"]),
            float(cm["y_mm"]),
            float(cm["radius_mm"]),
            extension_mm=float(cm.get("extension_mm", 2.0)),
            cross_size_mm=float(cm.get("cross_size_mm", 2.5)),
            gap_mm=float(cm.get("gap_mm", 1.0)),
        )

    # Center lines
    for cl in spec.get("center_lines") or []:
        append_center_line(scene, cl["start_mm"], cl["end_mm"])

    # GD&T Feature Control Frames
    for gdt in spec.get("gdts") or []:
        append_gdt_fcf(
            scene,
            characteristic=str(gdt["characteristic"]),
            tolerance_mm=float(gdt["tolerance_mm"]),
            target_x_mm=float(gdt["target_x_mm"]),
            target_y_mm=float(gdt["target_y_mm"]),
            x_mm=float(gdt["x_mm"]),
            y_mm=float(gdt["y_mm"]),
            diameter_zone=bool(gdt.get("diameter_zone", False)),
            material_condition=str(gdt.get("material_condition", "RFS")),
            datums=list(gdt.get("datums") or []),
            datum_modifiers=list(gdt.get("datum_modifiers") or []),
            datum_feature_label=gdt.get("datum_feature_label"),
        )

    # Surface finish symbols
    for sf in spec.get("surface_finishes") or []:
        append_surface_finish_symbol(
            scene,
            x_mm=float(sf["x_mm"]),
            y_mm=float(sf["y_mm"]),
            symbol_type=str(sf["symbol_type"]),
            parameter=str(sf["parameter"]),
            value_um=float(sf["value_um"]),
            upper_value_um=sf.get("upper_value_um"),
            process_note=sf.get("process_note"),
            lay=sf.get("lay"),
            leader_target_mm=sf.get("leader_target_mm"),
        )

    # Dimensions block (bottom-left)
    dims = spec.get("dimensions") or []
    if dims:
        dy = 14.0 + len(dims) * 4.5
        scene.add_text(14.0, dy + 4.0, "DIMENSIONS (mm)", layer="ANNOTATIONS", size_pt=8.0)
        for d in dims:
            scene.add_text(
                14.0,
                dy,
                f"{d['label']}: {float(d['value_mm']):.3f} mm",
                layer="ANNOTATIONS",
                size_pt=7.0,
            )
            dy -= 4.2

    # BOM table block (top-right above title block)
    bom_rows = spec.get("bom_rows") or []
    if bom_rows:
        by = tb_y + tb_h + 6.0 + len(bom_rows) * 4.5
        scene.add_text(tb_x, by + 4.5, "BILL OF MATERIALS", layer="ANNOTATIONS", size_pt=8.0)
        for row in bom_rows:
            line = (
                f"{row['part_name']}  x{row['quantity']}  ({float(row['unit_volume_mm3']):.1f} mm3)"
            )
            scene.add_text(tb_x, by, line, layer="ANNOTATIONS", size_pt=7.0)
            by -= 4.2

    return scene


def _detect_view_circles_sheet_mm(
    doc: Any,
    spec: dict[str, Any],
    view_entry: dict[str, Any],
    min_radius_mm: float,
    cache: dict[str, dict[str, Any]],
) -> list[tuple[float, float, float]]:
    """Detect circular edges/arcs >= 90 deg in a view and return deduped sheet mm circles."""
    rv = _render_view_data(doc, spec, view_entry, cache)
    view_kind = rv["view_kind"]
    raw: list[tuple[float, float, float]] = []

    if view_kind == "detail":
        parent_entry = _resolve_view_entry(spec, str(rv["parent_view_name"]), "")
        parent_circles = _detect_view_circles_sheet_mm(doc, spec, parent_entry, 0.0, cache)
        cc = rv["callout_center_sheet_mm"]
        cr = float(rv["callout_radius_mm"])
        mag = float(rv["magnification"])
        dx0 = float(rv["x_mm"])
        dy0 = float(rv["y_mm"])
        for cx, cy, r in parent_circles:
            if math.hypot(cx - float(cc[0]), cy - float(cc[1])) <= cr + 1e-6:
                nr = r * mag
                if nr >= min_radius_mm:
                    raw.append(
                        (dx0 + (cx - float(cc[0])) * mag, dy0 + (cy - float(cc[1])) * mag, nr)
                    )
    else:
        compound = rv["_raw_compound"]
        direction = rv["direction"]
        vx = float(rv["x_mm"])
        vy = float(rv["y_mm"])
        ox = float(rv["center_x"])
        oy = float(rv["center_y"])
        v_scale = float(rv["scale"])
        proj = TechDraw.projectEx(compound, FreeCAD.Vector(*direction))
        for idx, shape in enumerate(proj):
            if idx >= 5 or shape is None or shape.isNull():
                continue
            for edge in shape.Edges:
                curve = getattr(edge, "Curve", None)
                if curve is None:
                    continue
                is_circle = "Circle" in str(getattr(curve, "TypeId", "")) or isinstance(
                    curve, Part.Circle
                )
                if not is_circle:
                    continue
                try:
                    sweep_deg = abs(
                        math.degrees(float(edge.LastParameter) - float(edge.FirstParameter))
                    )
                except Exception:
                    sweep_deg = 0.0
                if sweep_deg < 89.9:
                    continue
                r_sheet = float(curve.Radius) * v_scale
                if r_sheet < min_radius_mm:
                    continue
                cp = getattr(curve, "Location", None)
                if cp is None:
                    cp = curve.Center
                sx = vx + (float(cp.x) - ox) * v_scale
                sy = vy + (float(cp.y) - oy) * v_scale
                raw.append((sx, sy, r_sheet))

        if view_kind == "section":
            u_axis = rv["u_axis"]
            v_axis = rv["v_axis"]
            for cf in rv.get("_cut_faces", ()):
                for wire in getattr(cf, "Wires", ()):
                    for edge in getattr(wire, "Edges", ()):
                        curve = getattr(edge, "Curve", None)
                        if curve is None:
                            continue
                        is_circle = "Circle" in str(getattr(curve, "TypeId", "")) or isinstance(
                            curve, Part.Circle
                        )
                        if not is_circle:
                            continue
                        try:
                            sweep_deg = abs(
                                math.degrees(float(edge.LastParameter) - float(edge.FirstParameter))
                            )
                        except Exception:
                            sweep_deg = 0.0
                        if sweep_deg < 89.9:
                            continue
                        r_sheet = float(curve.Radius) * v_scale
                        if r_sheet < min_radius_mm:
                            continue
                        cp = getattr(curve, "Location", None)
                        if cp is None:
                            cp = curve.Center
                        c3 = (float(cp.x), float(cp.y), float(cp.z))
                        sx = vx + (_dot3(c3, u_axis) - ox) * v_scale
                        sy = vy + (_dot3(c3, v_axis) - oy) * v_scale
                        raw.append((sx, sy, r_sheet))

    # Dedupe concentric circles within 0.15 mm keeping largest (outer) radius
    raw.sort(key=lambda item: item[2], reverse=True)
    deduped: list[tuple[float, float, float]] = []
    for cx, cy, r in raw:
        if any(math.hypot(cx - ex, cy - ey) <= 0.15 for ex, ey, _er in deduped):
            continue
        deduped.append((cx, cy, r))
    return deduped


def _add_annotation_marker(
    doc: Any, page: Any, name: str, lines: list[str], x: float, y: float
) -> Any:
    anno = doc.addObject("TechDraw::DrawViewAnnotation", name)
    anno.Text = lines
    anno.X = float(x)
    anno.Y = float(y)
    page.addView(anno)
    return anno


# ---------------------------------------------------------------------------
# RPC Handlers
# ---------------------------------------------------------------------------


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
            "center_marks": [],
            "center_lines": [],
            "gdts": [],
            "surface_finishes": [],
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
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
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

        max_extent_ratio = 0.0
        total_edges = 0
        for v in views:
            vis, hid = _project_view_polylines(compound, VIEW_DIRS[v])
            total_edges += len(vis) + len(hid)
            bx0, by0, bx1, by1 = _polyline_bounds(vis + hid)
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
                "view_kind": "orthographic",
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
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
        raise


def handle_add_section_view(params: dict[str, Any]) -> dict[str, Any]:
    origin_tuple, vn_tuple = _resolve_section_plane(params)
    raw_label = str(params.get("label") or "A").strip().upper()
    if not raw_label:
        raise ValueError("label must not be empty.")
    short_label = raw_label.split("-")[0].strip() or raw_label
    full_label = raw_label if "-" in raw_label else f"{short_label}-{short_label}"

    hatch_spacing_mm = require_positive(params.get("hatch_spacing_mm", 2.5), "hatch_spacing_mm")
    hatch_angle_deg = require_finite(params.get("hatch_angle_deg", 45.0), "hatch_angle_deg")
    scale_raw = params.get("scale")
    explicit_scale = require_positive(scale_raw, "scale") if scale_raw is not None else None
    x_raw = params.get("x_mm")
    y_raw = params.get("y_mm")
    parent_view_name_raw = params.get("parent_view_name")
    parent_view_name = str(parent_view_name_raw).strip() if parent_view_name_raw else None
    page_name = params.get("page_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("AddSectionView")
    tx_open = True
    try:
        page = _resolve_page(doc, str(page_name) if page_name else None)
        spec = _load_spec(page)

        parent_entry: dict[str, Any] | None = None
        if parent_view_name:
            parent_entry = _resolve_view_entry(spec, parent_view_name, str(page.Name))
            parent_type = str(parent_entry.get("view_type") or "")
            if parent_type == "section":
                p_dir = _norm3(
                    (
                        float(parent_entry["view_normal"][0]),
                        float(parent_entry["view_normal"][1]),
                        float(parent_entry["view_normal"][2]),
                    ),
                    "parent view_normal",
                )
            elif parent_type in VIEW_DIRS:
                p_dir = _norm3(VIEW_DIRS[parent_type], "parent view direction")
            else:
                raise ValueError(
                    f"Parent view '{parent_view_name}' must be an orthographic or section view."
                )
            if abs(_dot3(p_dir, vn_tuple)) >= 0.99:
                raise ValueError(
                    "Section cutting plane is parallel to parent view projection plane; "
                    "choose a perpendicular parent view."
                )

        raw_sources = params.get("source_objects")
        if raw_sources:
            source_names_req = [str(n) for n in raw_sources]
        elif parent_entry is not None and parent_entry.get("source_names"):
            source_names_req = [str(n) for n in parent_entry["source_names"]]
        else:
            raise ValueError("source_objects is required when parent_view_name is not specified.")

        sources = _expand_source_objects(doc, source_names_req)
        compound = _shapes_compound(sources)

        if explicit_scale is not None:
            v_scale = explicit_scale
        elif parent_entry is not None:
            v_scale = float(parent_entry.get("scale", spec.get("scale", 1.0)))
        else:
            v_scale = float(spec.get("scale", 1.0))
        if v_scale <= 0.0:
            raise ValueError(f"Section view scale must be positive (got {v_scale}).")

        model_hatch_spacing = hatch_spacing_mm / v_scale
        sec = _compute_section_geometry(
            compound, origin_tuple, vn_tuple, model_hatch_spacing, hatch_angle_deg
        )

        auto_x, auto_y = _auto_view_position(spec)
        vx = require_finite(x_raw, "x_mm") if x_raw is not None else auto_x
        vy = require_finite(y_raw, "y_mm") if y_raw is not None else auto_y

        anno = _add_annotation_marker(
            doc, page, f"Section_{short_label}", [f"SECTION {full_label}"], vx, vy
        )
        entry = {
            "name": str(anno.Name),
            "view_kind": "section",
            "view_type": "section",
            "label": full_label,
            "short_label": short_label,
            "x_mm": vx,
            "y_mm": vy,
            "scale": v_scale,
            "source_names": [str(s.Name) for s in sources],
            "plane_origin_mm": list(origin_tuple),
            "view_normal": list(vn_tuple),
            "parent_view_name": str(parent_entry["name"]) if parent_entry is not None else None,
            "hatch_spacing_mm": hatch_spacing_mm,
            "hatch_angle_deg": hatch_angle_deg,
            "cut_face_count": int(sec["cut_face_count"]),
            "hatch_line_count": int(sec["hatch_line_count"]),
        }
        spec.setdefault("views", []).append(entry)
        _save_spec(page, spec)
        doc.recompute()
        errs = collect_state_errors(anno)
        if errs:
            raise RuntimeError(f"Section view marker failed: {'; '.join(errs)}")
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "page_name": str(page.Name),
            "view_name": str(anno.Name),
            "label": full_label,
            "x_mm": vx,
            "y_mm": vy,
            "scale": v_scale,
            "plane_origin_mm": list(origin_tuple),
            "view_normal": list(vn_tuple),
            "parent_view_name": entry["parent_view_name"],
            "cut_face_count": int(sec["cut_face_count"]),
            "hatch_line_count": int(sec["hatch_line_count"]),
        }
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
        raise


def handle_add_detail_view(params: dict[str, Any]) -> dict[str, Any]:
    parent_view_name = str(params["parent_view_name"]).strip()
    if not parent_view_name:
        raise ValueError("parent_view_name must not be empty.")
    radius_mm = require_positive(params["radius_mm"], "radius_mm")
    center_x_mm = require_finite(params.get("center_x_mm", 0.0), "center_x_mm")
    center_y_mm = require_finite(params.get("center_y_mm", 0.0), "center_y_mm")
    magnification = require_positive(params.get("magnification", 2.0), "magnification")
    label = str(params.get("label") or "B").strip().upper()
    if not label:
        raise ValueError("label must not be empty.")
    x_raw = params.get("x_mm")
    y_raw = params.get("y_mm")
    page_name = params.get("page_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("AddDetailView")
    tx_open = True
    try:
        page = _resolve_page(doc, str(page_name) if page_name else None)
        spec = _load_spec(page)
        parent_entry = _resolve_view_entry(spec, parent_view_name, str(page.Name))

        cache: dict[str, dict[str, Any]] = {}
        parent_rv = _render_view_data(doc, spec, parent_entry, cache)
        callout_cx = float(parent_rv["x_mm"]) + center_x_mm
        callout_cy = float(parent_rv["y_mm"]) + center_y_mm
        detail_r = radius_mm * magnification
        detail_scale = float(parent_rv["scale"]) * magnification

        all_parent_polys = (
            parent_rv["sheet_visible"]
            + parent_rv["sheet_hidden"]
            + parent_rv["sheet_cut_boundaries"]
            + parent_rv["sheet_hatch_lines"]
        )
        clipped = clip_polylines_to_circle(all_parent_polys, callout_cx, callout_cy, radius_mm)
        clipped_seg_count = sum(len(p) - 1 for p in clipped)
        if clipped_seg_count == 0:
            raise ValueError(
                f"Detail callout circle at offset ({center_x_mm}, {center_y_mm}) with radius "
                f"{radius_mm} mm captures zero geometry from view '{parent_view_name}'."
            )

        auto_x, auto_y = _auto_view_position(spec)
        vx = require_finite(x_raw, "x_mm") if x_raw is not None else auto_x
        vy = require_finite(y_raw, "y_mm") if y_raw is not None else auto_y

        anno = _add_annotation_marker(
            doc, page, f"Detail_{label}", [f"DETAIL {label} ({magnification:g}:1)"], vx, vy
        )
        entry = {
            "name": str(anno.Name),
            "view_kind": "detail",
            "view_type": "detail",
            "parent_view_name": str(parent_entry["name"]),
            "label": label,
            "x_mm": vx,
            "y_mm": vy,
            "scale": detail_scale,
            "magnification": magnification,
            "callout_center_sheet_mm": [callout_cx, callout_cy],
            "callout_radius_mm": radius_mm,
            "detail_radius_mm": detail_r,
        }
        spec.setdefault("views", []).append(entry)
        _save_spec(page, spec)
        doc.recompute()
        errs = collect_state_errors(anno)
        if errs:
            raise RuntimeError(f"Detail view marker failed: {'; '.join(errs)}")
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "page_name": str(page.Name),
            "view_name": str(anno.Name),
            "parent_view_name": str(parent_entry["name"]),
            "label": label,
            "x_mm": vx,
            "y_mm": vy,
            "scale": detail_scale,
            "magnification": magnification,
            "callout_center_sheet_mm": [callout_cx, callout_cy],
            "callout_radius_mm": radius_mm,
            "detail_radius_mm": detail_r,
            "clipped_segment_count": int(clipped_seg_count),
        }
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
        raise


def handle_add_drawing_center_mark(params: dict[str, Any]) -> dict[str, Any]:
    view_name_raw = params.get("view_name")
    view_name = str(view_name_raw).strip() if view_name_raw else None
    x_raw = params.get("x_mm")
    y_raw = params.get("y_mm")
    r_raw = params.get("radius_mm")
    extension_mm = require_finite(params.get("extension_mm", 2.0), "extension_mm")
    if extension_mm < 0.0:
        raise ValueError("extension_mm must be non-negative.")
    cross_size_mm = require_positive(params.get("cross_size_mm", 2.5), "cross_size_mm")
    gap_mm = require_finite(params.get("gap_mm", 1.0), "gap_mm")
    if gap_mm < 0.0:
        raise ValueError("gap_mm must be non-negative.")
    min_radius_mm = require_finite(params.get("min_radius_mm", 0.5), "min_radius_mm")
    if min_radius_mm < 0.0:
        raise ValueError("min_radius_mm must be non-negative.")
    page_name = params.get("page_name")
    document_name = params.get("document_name")

    explicit_mode = x_raw is not None or y_raw is not None
    if explicit_mode and view_name is not None:
        raise ValueError("Specify either view_name or explicit x_mm/y_mm, not both.")
    if explicit_mode and (x_raw is None or y_raw is None):
        raise ValueError("Specify both x_mm and y_mm for an explicit center mark.")
    if not explicit_mode and not view_name:
        raise ValueError("Specify either view_name or both x_mm and y_mm.")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("AddDrawingCenterMark")
    tx_open = True
    try:
        page = _resolve_page(doc, str(page_name) if page_name else None)
        spec = _load_spec(page)
        marks_added: list[dict[str, float]] = []

        if explicit_mode:
            mx = require_finite(x_raw, "x_mm")
            my = require_finite(y_raw, "y_mm")
            mr = require_positive(r_raw, "radius_mm") if r_raw is not None else 5.0
            marks_added.append({"x_mm": mx, "y_mm": my, "radius_mm": mr})
        else:
            assert view_name is not None
            v_entry = _resolve_view_entry(spec, view_name, str(page.Name))
            cache: dict[str, dict[str, Any]] = {}
            detected = _detect_view_circles_sheet_mm(doc, spec, v_entry, min_radius_mm, cache)
            if not detected:
                raise ValueError(
                    f"No circular features with sheet radius >= {min_radius_mm} mm found "
                    f"in view '{view_name}'."
                )
            for cx, cy, r in detected:
                marks_added.append({"x_mm": cx, "y_mm": cy, "radius_mm": r})

        existing = spec.setdefault("center_marks", [])
        for m in marks_added:
            existing.append(
                {
                    **m,
                    "view_name": view_name,
                    "extension_mm": extension_mm,
                    "cross_size_mm": cross_size_mm,
                    "gap_mm": gap_mm,
                }
            )
        anno = _add_annotation_marker(
            doc,
            page,
            f"CenterMark_{len(existing)}",
            [f"CENTER MARK x{len(marks_added)}"],
            marks_added[0]["x_mm"],
            marks_added[0]["y_mm"],
        )
        _save_spec(page, spec)
        doc.recompute()
        errs = collect_state_errors(anno)
        if errs:
            raise RuntimeError(f"Center mark annotation failed: {'; '.join(errs)}")
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "page_name": str(page.Name),
            "annotation_name": str(anno.Name),
            "view_name": view_name,
            "marks_added": marks_added,
            "total_center_marks": len(existing),
        }
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
        raise


def handle_add_drawing_center_line(params: dict[str, Any]) -> dict[str, Any]:
    start_raw = params.get("start_mm")
    end_raw = params.get("end_mm")
    view_name_raw = params.get("view_name")
    view_name = str(view_name_raw).strip() if view_name_raw else None
    orientation = str(params.get("orientation") or "both").strip().lower()
    if orientation not in CENTER_LINE_ORIENTATIONS:
        supported = ", ".join(CENTER_LINE_ORIENTATIONS)
        raise ValueError(f"Unsupported orientation '{orientation}'. Expected: {supported}.")
    extension_mm = require_finite(params.get("extension_mm", 4.0), "extension_mm")
    if extension_mm < 0.0:
        raise ValueError("extension_mm must be non-negative.")
    page_name = params.get("page_name")
    document_name = params.get("document_name")

    explicit_mode = start_raw is not None or end_raw is not None
    if explicit_mode and view_name is not None:
        raise ValueError("Specify either view_name or explicit start_mm/end_mm, not both.")
    if explicit_mode and (start_raw is None or end_raw is None):
        raise ValueError("Specify both start_mm and end_mm for an explicit center line.")
    if not explicit_mode and not view_name:
        raise ValueError("Specify either start_mm+end_mm or view_name.")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("AddDrawingCenterLine")
    tx_open = True
    try:
        page = _resolve_page(doc, str(page_name) if page_name else None)
        spec = _load_spec(page)
        lines_added: list[dict[str, list[float]]] = []

        if explicit_mode:
            s_pt = _require_vec(start_raw, 2, "start_mm")
            e_pt = _require_vec(end_raw, 2, "end_mm")
            if math.hypot(e_pt[0] - s_pt[0], e_pt[1] - s_pt[1]) <= 1e-6:
                raise ValueError("Center line length must be positive.")
            lines_added.append({"start_mm": s_pt, "end_mm": e_pt})
        else:
            assert view_name is not None
            v_entry = _resolve_view_entry(spec, view_name, str(page.Name))
            cache: dict[str, dict[str, Any]] = {}
            rv = _render_view_data(doc, spec, v_entry, cache)
            cx = float(rv["x_mm"])
            cy = float(rv["y_mm"])
            hw = float(rv["half_w_mm"])
            hh = float(rv["half_h_mm"])
            if orientation in ("horizontal", "both"):
                lines_added.append(
                    {
                        "start_mm": [cx - hw - extension_mm, cy],
                        "end_mm": [cx + hw + extension_mm, cy],
                    }
                )
            if orientation in ("vertical", "both"):
                lines_added.append(
                    {
                        "start_mm": [cx, cy - hh - extension_mm],
                        "end_mm": [cx, cy + hh + extension_mm],
                    }
                )

        existing = spec.setdefault("center_lines", [])
        for seg in lines_added:
            existing.append({**seg, "view_name": view_name})
        mid_x = 0.5 * (lines_added[0]["start_mm"][0] + lines_added[0]["end_mm"][0])
        mid_y = 0.5 * (lines_added[0]["start_mm"][1] + lines_added[0]["end_mm"][1])
        anno = _add_annotation_marker(
            doc,
            page,
            f"CenterLine_{len(existing)}",
            [f"CENTER LINE x{len(lines_added)}"],
            mid_x,
            mid_y,
        )
        _save_spec(page, spec)
        doc.recompute()
        errs = collect_state_errors(anno)
        if errs:
            raise RuntimeError(f"Center line annotation failed: {'; '.join(errs)}")
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "page_name": str(page.Name),
            "annotation_name": str(anno.Name),
            "view_name": view_name,
            "lines_added": lines_added,
            "total_center_lines": len(existing),
        }
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
        raise


def handle_add_drawing_gdt(params: dict[str, Any]) -> dict[str, Any]:
    characteristic = str(params["characteristic"]).strip().lower()
    if characteristic not in GDT_CHARACTERISTICS:
        supported = ", ".join(GDT_CHARACTERISTICS)
        raise ValueError(
            f"Unsupported GD&T characteristic '{characteristic}'. Expected: {supported}."
        )
    tolerance_mm = require_positive(params["tolerance_mm"], "tolerance_mm")
    target_x_mm = require_finite(params["target_x_mm"], "target_x_mm")
    target_y_mm = require_finite(params["target_y_mm"], "target_y_mm")
    diameter_zone = bool(params.get("diameter_zone", False))
    material_condition = str(params.get("material_condition") or "RFS").strip().upper()
    if material_condition not in MATERIAL_CONDITIONS:
        supported = ", ".join(MATERIAL_CONDITIONS)
        raise ValueError(
            f"Unsupported material_condition '{material_condition}'. Expected: {supported}."
        )

    raw_datums = params.get("datums")
    datums: list[str] = []
    if raw_datums is not None:
        if not isinstance(raw_datums, (list, tuple)):
            raise ValueError("datums must be a list of 1 to 3 single uppercase letters A-Z.")
        if len(raw_datums) == 0:
            raw_datums = None
        else:
            if not (1 <= len(raw_datums) <= 3):
                raise ValueError("datums must contain 1 to 3 single uppercase letters A-Z.")
            seen_datums: set[str] = set()
            for d in raw_datums:
                if not isinstance(d, str) or len(d) != 1 or not ("A" <= d <= "Z"):
                    raise ValueError(
                        f"Invalid datum '{d!r}': must be a single uppercase letter A-Z."
                    )
                if d in seen_datums:
                    raise ValueError(f"Duplicate datum '{d}' is not allowed in datums.")
                seen_datums.add(d)
                datums.append(d)

    raw_mods = params.get("datum_modifiers")
    datum_modifiers: list[str] = []
    if raw_mods is not None:
        if (
            raw_datums is None
            or not isinstance(raw_mods, (list, tuple))
            or len(raw_mods) != len(datums)
        ):
            raise ValueError("datum_modifiers must have the same length as datums.")
        for m in raw_mods:
            ms = str(m).strip().upper()
            if ms not in MATERIAL_CONDITIONS:
                raise ValueError(f"Invalid datum modifier '{m!r}': expected RFS, MMC, or LMC.")
            datum_modifiers.append(ms)

    raw_datum_label = params.get("datum_feature_label")
    datum_feature_label: str | None = None
    if raw_datum_label is not None:
        if (
            not isinstance(raw_datum_label, str)
            or len(raw_datum_label) != 1
            or not ("A" <= raw_datum_label <= "Z")
        ):
            raise ValueError(
                f"Invalid datum_feature_label '{raw_datum_label!r}': "
                "must be a single uppercase letter A-Z."
            )
        datum_feature_label = raw_datum_label

    x_raw = params.get("x_mm")
    y_raw = params.get("y_mm")
    fx = require_finite(x_raw, "x_mm") if x_raw is not None else target_x_mm + 12.0
    fy = require_finite(y_raw, "y_mm") if y_raw is not None else target_y_mm + 12.0
    page_name = params.get("page_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("AddDrawingGdt")
    tx_open = True
    try:
        page = _resolve_page(doc, str(page_name) if page_name else None)
        spec = _load_spec(page)
        gdts = spec.setdefault("gdts", [])
        gdts.append(
            {
                "characteristic": characteristic,
                "tolerance_mm": tolerance_mm,
                "target_x_mm": target_x_mm,
                "target_y_mm": target_y_mm,
                "diameter_zone": diameter_zone,
                "material_condition": material_condition,
                "datums": datums,
                "datum_modifiers": datum_modifiers,
                "datum_feature_label": datum_feature_label,
                "x_mm": fx,
                "y_mm": fy,
            }
        )
        anno = _add_annotation_marker(
            doc,
            page,
            f"GDT_{len(gdts)}",
            [f"{characteristic.upper()} {tolerance_mm:g} {' '.join(datums)}".strip()],
            fx,
            fy,
        )
        _save_spec(page, spec)
        doc.recompute()
        errs = collect_state_errors(anno)
        if errs:
            raise RuntimeError(f"GD&T annotation failed: {'; '.join(errs)}")
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "page_name": str(page.Name),
            "annotation_name": str(anno.Name),
            "characteristic": characteristic,
            "tolerance_mm": tolerance_mm,
            "diameter_zone": diameter_zone,
            "material_condition": material_condition,
            "datums": datums,
            "datum_feature_label": datum_feature_label,
            "x_mm": fx,
            "y_mm": fy,
            "gdt_count": len(gdts),
        }
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
        raise


def handle_add_drawing_surface_finish(params: dict[str, Any]) -> dict[str, Any]:
    value_um = require_positive(params["value_um"], "value_um")
    x_mm = require_finite(params["x_mm"], "x_mm")
    y_mm = require_finite(params["y_mm"], "y_mm")
    symbol_type = str(params.get("symbol_type") or "material_removal_required").strip().lower()
    if symbol_type not in SURFACE_FINISH_TYPES:
        raise ValueError(
            f"Unsupported symbol_type '{symbol_type}'. Expected: {', '.join(SURFACE_FINISH_TYPES)}."
        )
    parameter = str(params.get("parameter") or "Ra").strip()
    if parameter not in SURFACE_PARAMS:
        raise ValueError(
            f"Unsupported parameter '{parameter}'. Expected: {', '.join(SURFACE_PARAMS)}."
        )
    upper_raw = params.get("upper_value_um")
    upper_value_um: float | None = None
    if upper_raw is not None:
        upper_value_um = require_positive(upper_raw, "upper_value_um")
        if upper_value_um <= value_um:
            raise ValueError(
                f"upper_value_um ({upper_value_um}) must be greater than value_um ({value_um})."
            )
    process_note_raw = params.get("process_note")
    process_note = str(process_note_raw).strip() if process_note_raw is not None else None
    if process_note == "":
        process_note = None
    lay_raw = params.get("lay")
    lay: str | None = None
    if lay_raw is not None:
        lay = str(lay_raw).strip()
        if lay not in SURFACE_LAY_SYMBOLS:
            raise ValueError(
                f"Unsupported lay symbol '{lay}'. Expected: {', '.join(SURFACE_LAY_SYMBOLS)}."
            )
    leader_raw = params.get("leader_target_mm")
    leader_target_mm: list[float] | None = (
        _require_vec(leader_raw, 2, "leader_target_mm") if leader_raw is not None else None
    )
    page_name = params.get("page_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("AddDrawingSurfaceFinish")
    tx_open = True
    try:
        page = _resolve_page(doc, str(page_name) if page_name else None)
        spec = _load_spec(page)
        sfs = spec.setdefault("surface_finishes", [])
        sfs.append(
            {
                "symbol_type": symbol_type,
                "parameter": parameter,
                "value_um": value_um,
                "upper_value_um": upper_value_um,
                "process_note": process_note,
                "lay": lay,
                "leader_target_mm": leader_target_mm,
                "x_mm": x_mm,
                "y_mm": y_mm,
            }
        )
        anno = _add_annotation_marker(
            doc, page, f"SurfaceFinish_{len(sfs)}", [f"{parameter} {value_um:g} um"], x_mm, y_mm
        )
        _save_spec(page, spec)
        doc.recompute()
        errs = collect_state_errors(anno)
        if errs:
            raise RuntimeError(f"Surface finish annotation failed: {'; '.join(errs)}")
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "page_name": str(page.Name),
            "annotation_name": str(anno.Name),
            "symbol_type": symbol_type,
            "parameter": parameter,
            "value_um": value_um,
            "upper_value_um": upper_value_um,
            "x_mm": x_mm,
            "y_mm": y_mm,
            "surface_finish_count": len(sfs),
        }
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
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
            spec_view_names = {str(v.get("name")) for v in (spec.get("views") or [])}
            v_obj = doc.getObject(view_name)
            page_view_names = {str(v.Name) for v in getattr(page, "Views", ())}
            in_spec = view_name in spec_view_names
            in_page = (
                v_obj is not None
                and getattr(v_obj, "TypeId", "") == "TechDraw::DrawViewPart"
                and str(v_obj.Name) in page_view_names
            )
            if not (in_spec or in_page):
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
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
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
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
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

    cache: dict[str, dict[str, Any]] = {}
    rendered_views: list[dict[str, Any]] = []
    vis_count = 0
    hid_count = 0
    hatch_count = 0
    view_entries = list(spec.get("views") or [])
    for v_entry in view_entries:
        rv = _render_view_data(doc, spec, v_entry, cache)
        vis_count += int(rv["visible_count"])
        hid_count += int(rv["hidden_count"])
        hatch_count += int(rv["hatch_count"])
        rendered_views.append(rv)

    if view_entries and (vis_count + hid_count == 0):
        raise RuntimeError(
            "Drawing export failed: projected views produced zero visible or hidden edges."
        )

    scene = _build_drawing_scene(spec, rendered_views)

    payload: bytes
    if fmt == "dxf":
        payload = build_dxf_text(scene).encode("ascii")
    elif fmt == "svg":
        payload = build_svg_text(scene).encode("utf-8")
    elif fmt == "pdf":
        payload = build_pdf_bytes(scene)
    else:
        raise ValueError(f"Unsupported drawing format '{fmt}'.")

    if not payload:
        raise RuntimeError(f"Drawing export produced an empty payload for format '{fmt}'.")

    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".automaton_draw_", suffix=ext, dir=out_path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(tmp_fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, out_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise

    if not out_path.is_file() or out_path.stat().st_size <= 0:
        raise RuntimeError(f"Drawing export produced an empty file: {out_path}")

    annotation_count = (
        len(spec.get("dimensions") or [])
        + len(spec.get("center_marks") or [])
        + len(spec.get("center_lines") or [])
        + len(spec.get("gdts") or [])
        + len(spec.get("surface_finishes") or [])
        + (1 if spec.get("bom_rows") else 0)
    )

    return {
        "document_name": str(doc.Name),
        "page_name": str(page.Name),
        "format": fmt,
        "output_path": str(out_path),
        "size_bytes": int(out_path.stat().st_size),
        "view_count": len(rendered_views),
        "visible_edge_count": vis_count,
        "hidden_edge_count": hid_count,
        "hatch_line_count": hatch_count,
        "annotation_count": annotation_count,
    }

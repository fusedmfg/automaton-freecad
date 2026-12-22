"""Sketcher primitive builders and listing RPC handlers."""

from __future__ import annotations

import math
from typing import Any

import FreeCAD
import Part
import Sketcher
from common import (
    abort_transaction_safely,
    attach_to_plane,
    collect_state_errors,
    ensure_undo_enabled,
    require_finite,
    require_positive,
    require_strict_int,
    resolve_body,
    resolve_document,
    resolve_plane_in_body,
)


def _rot2d(x: float, y: float, angle_rad: float, cx: float, cy: float) -> Any:
    cos_a = math.cos(angle_rad)
    sin_a = math.sin(angle_rad)
    return FreeCAD.Vector(cx + x * cos_a - y * sin_a, cy + x * sin_a + y * cos_a, 0.0)


def _add_closed_polygon_segments(sketch: Any, points: list[Any], *, closed: bool) -> None:
    if len(points) < (3 if closed else 2):
        raise ValueError("Not enough points to build line geometry.")
    base_idx = sketch.GeometryCount
    n_pts = len(points)
    n_segs = n_pts if closed else n_pts - 1
    for i in range(n_segs):
        p_start = points[i]
        p_end = points[(i + 1) % n_pts]
        sketch.addGeometry(Part.LineSegment(p_start, p_end), False)
    for i in range(n_segs - 1 if not closed else n_segs):
        next_i = (i + 1) % n_segs
        sketch.addConstraint(
            Sketcher.Constraint("Coincident", base_idx + i, 2, base_idx + next_i, 1)
        )


def _require_center2d(spec: dict[str, Any]) -> tuple[float, float]:
    center = spec.get("center_mm")
    if center is None:
        return (0.0, 0.0)
    if len(center) != 2:
        raise ValueError("center_mm must contain exactly 2 coordinates [x, y].")
    return (require_finite(center[0], "center_mm[0]"), require_finite(center[1], "center_mm[1]"))


def _add_rectangle(sketch: Any, spec: dict[str, Any]) -> None:
    w = require_positive(spec["width_mm"], "width_mm")
    h = require_positive(spec["height_mm"], "height_mm")
    cx, cy = _require_center2d(spec)
    centered = bool(spec.get("centered", True))
    x0 = cx - w / 2.0 if centered else cx
    y0 = cy - h / 2.0 if centered else cy
    pts = [
        FreeCAD.Vector(x0, y0, 0.0),
        FreeCAD.Vector(x0 + w, y0, 0.0),
        FreeCAD.Vector(x0 + w, y0 + h, 0.0),
        FreeCAD.Vector(x0, y0 + h, 0.0),
    ]
    _add_closed_polygon_segments(sketch, pts, closed=True)


def _add_circle(sketch: Any, spec: dict[str, Any]) -> None:
    r = require_positive(spec["radius_mm"], "radius_mm")
    cx, cy = _require_center2d(spec)
    sketch.addGeometry(
        Part.Circle(FreeCAD.Vector(cx, cy, 0.0), FreeCAD.Vector(0.0, 0.0, 1.0), r), False
    )


def _add_ellipse(sketch: Any, spec: dict[str, Any]) -> None:
    major = require_positive(spec["major_radius_mm"], "major_radius_mm")
    minor = require_positive(spec["minor_radius_mm"], "minor_radius_mm")
    angle_deg = require_finite(spec.get("angle_deg", 0.0), "angle_deg")
    if minor > major:
        major, minor = minor, major
        angle_deg += 90.0
    cx, cy = _require_center2d(spec)
    theta = math.radians(angle_deg)
    s1 = FreeCAD.Vector(cx + major * math.cos(theta), cy + major * math.sin(theta), 0.0)
    s2 = FreeCAD.Vector(cx - minor * math.sin(theta), cy + minor * math.cos(theta), 0.0)
    c_vec = FreeCAD.Vector(cx, cy, 0.0)
    sketch.addGeometry(Part.Ellipse(s1, s2, c_vec), False)


def _add_polygon(sketch: Any, spec: dict[str, Any]) -> None:
    sides = require_strict_int(spec["sides"], "sides")
    r = require_positive(spec["radius_mm"], "radius_mm")
    if sides < 3:
        raise ValueError("Polygon sides must be >= 3.")
    cx, cy = _require_center2d(spec)
    rot = math.radians(require_finite(spec.get("rotation_deg", 0.0), "rotation_deg"))
    pts = [
        FreeCAD.Vector(
            cx + r * math.cos(rot + 2.0 * math.pi * i / sides),
            cy + r * math.sin(rot + 2.0 * math.pi * i / sides),
            0.0,
        )
        for i in range(sides)
    ]
    _add_closed_polygon_segments(sketch, pts, closed=True)


def _add_slot(sketch: Any, spec: dict[str, Any]) -> None:
    length = require_positive(spec["length_mm"], "length_mm")
    width = require_positive(spec["width_mm"], "width_mm")
    if length <= width:
        raise ValueError("Slot requires width_mm > 0 and length_mm > width_mm.")
    cx, cy = _require_center2d(spec)
    theta = math.radians(require_finite(spec.get("angle_deg", 0.0), "angle_deg"))
    r = width / 2.0
    h = (length - width) / 2.0

    # Local CCW loop: right arc -> top line -> left arc -> bottom line.
    c_right = _rot2d(h, 0.0, theta, cx, cy)
    c_left = _rot2d(-h, 0.0, theta, cx, cy)
    p_top_right = _rot2d(h, r, theta, cx, cy)
    p_top_left = _rot2d(-h, r, theta, cx, cy)
    p_bot_left = _rot2d(-h, -r, theta, cx, cy)
    p_bot_right = _rot2d(h, -r, theta, cx, cy)

    z_axis = FreeCAD.Vector(0.0, 0.0, 1.0)
    arc_right = Part.ArcOfCircle(
        Part.Circle(c_right, z_axis, r),
        theta - math.pi / 2.0,
        theta + math.pi / 2.0,
    )
    arc_left = Part.ArcOfCircle(
        Part.Circle(c_left, z_axis, r),
        theta + math.pi / 2.0,
        theta + 3.0 * math.pi / 2.0,
    )

    base_idx = sketch.GeometryCount
    sketch.addGeometry(arc_right, False)
    sketch.addGeometry(Part.LineSegment(p_top_right, p_top_left), False)
    sketch.addGeometry(arc_left, False)
    sketch.addGeometry(Part.LineSegment(p_bot_left, p_bot_right), False)
    for i in range(4):
        sketch.addConstraint(
            Sketcher.Constraint("Coincident", base_idx + i, 2, base_idx + ((i + 1) % 4), 1)
        )


def _add_spline(sketch: Any, spec: dict[str, Any]) -> None:
    raw_pts = spec["points_mm"]
    closed = bool(spec.get("closed", True))
    min_pts = 3 if closed else 2
    if len(raw_pts) < min_pts:
        raise ValueError(f"Spline requires at least {min_pts} points when closed={closed}.")
    vecs = [FreeCAD.Vector(float(p[0]), float(p[1]), 0.0) for p in raw_pts]
    bs = Part.BSplineCurve()
    bs.interpolate(vecs, PeriodicFlag=closed)
    sketch.addGeometry(bs, False)


def _add_polyline(sketch: Any, spec: dict[str, Any]) -> None:
    raw_pts = spec["points_mm"]
    closed = bool(spec.get("closed", True))
    vecs = [FreeCAD.Vector(float(p[0]), float(p[1]), 0.0) for p in raw_pts]
    _add_closed_polygon_segments(sketch, vecs, closed=closed)


_SHAPE_BUILDERS = {
    "rectangle": _add_rectangle,
    "circle": _add_circle,
    "ellipse": _add_ellipse,
    "polygon": _add_polygon,
    "slot": _add_slot,
    "spline": _add_spline,
    "polyline": _add_polyline,
}


def handle_create_sketch(params: dict[str, Any]) -> dict[str, Any]:
    shapes = params.get("shapes") or []
    if not shapes:
        raise ValueError("shapes must contain at least one geometry specification.")
    plane = str(params.get("plane") or "TopXY")
    offset_mm = float(params.get("offset_mm", 0.0))
    sketch_name = str(params.get("sketch_name") or "Sketch").strip()
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    if not sketch_name:
        raise ValueError("sketch_name must not be empty.")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("CreateSketch")
    tx_open = True
    try:
        body = resolve_body(
            doc,
            str(body_name) if body_name else None,
            create_if_missing=True,
        )
        plane_obj = resolve_plane_in_body(body, plane)
        sketch = body.newObject("Sketcher::SketchObject", sketch_name)
        attach_to_plane(sketch, plane_obj, offset_mm=offset_mm)

        for spec in shapes:
            kind = str(spec.get("kind", "")).lower()
            builder = _SHAPE_BUILDERS.get(kind)
            if builder is None:
                supported = ", ".join(sorted(_SHAPE_BUILDERS))
                raise ValueError(f"Unsupported shape kind '{kind}'. Expected one of: {supported}.")
            builder(sketch, spec)

        doc.recompute()

        errors = collect_state_errors(sketch)
        if sketch.GeometryCount <= 0:
            errors.append(f"{sketch.Name}: sketch contains no geometry.")
        if errors:
            raise RuntimeError(f"Sketch creation failed and rolled back: {'; '.join(errors)}")

        wires = list(sketch.Shape.Wires) if sketch.Shape and not sketch.Shape.isNull() else []
        closed_count = sum(1 for w in wires if w.isClosed())
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "body_name": str(body.Name),
            "sketch_name": str(sketch.Name),
            "plane": plane,
            "geometry_count": int(sketch.GeometryCount),
            "wire_count": len(wires),
            "closed_wire_count": closed_count,
            "all_wires_closed": len(wires) > 0 and closed_count == len(wires),
            "state": [str(s) for s in getattr(sketch, "State", ())],
        }
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_list_sketches(params: dict[str, Any]) -> list[dict[str, Any]]:
    doc = resolve_document(str(params["document_name"]) if params.get("document_name") else None)
    body_name = params.get("body_name")
    target_objects: list[Any]
    if body_name:
        body = resolve_body(doc, str(body_name), create_if_missing=False)
        target_objects = list(getattr(body, "Group", ()))
    else:
        target_objects = list(doc.Objects)

    summaries: list[dict[str, Any]] = []
    for obj in target_objects:
        if getattr(obj, "TypeId", "") != "Sketcher::SketchObject":
            continue
        wires = (
            list(obj.Shape.Wires) if getattr(obj, "Shape", None) and not obj.Shape.isNull() else []
        )
        parent_body = ""
        for cand in doc.Objects:
            if getattr(cand, "TypeId", "") == "PartDesign::Body" and obj in getattr(
                cand, "Group", ()
            ):
                parent_body = str(cand.Name)
                break
        summaries.append(
            {
                "name": str(obj.Name),
                "label": str(obj.Label),
                "body_name": parent_body,
                "geometry_count": int(obj.GeometryCount),
                "wire_count": len(wires),
                "all_wires_closed": len(wires) > 0 and all(w.isClosed() for w in wires),
                "state": [str(s) for s in getattr(obj, "State", ())],
            }
        )
    return summaries

"""PartDesign solid modeling, dress-up, pattern, mirror, and boolean RPC handlers.

Pure stdlib + FreeCAD APIs only (no third-party dependencies).
"""

from __future__ import annotations

from typing import Any

import FreeCAD
import Part
import Sketcher
from common import (
    abort_transaction_safely,
    attach_to_plane,
    body_shape_metrics,
    ensure_undo_enabled,
    require_finite,
    require_positive,
    require_strict_int,
    resolve_axis_in_body,
    resolve_body,
    resolve_document,
    resolve_plane_in_body,
    verify_feature,
)


def _finalize(
    doc: Any,
    body: Any,
    feature: Any,
    operation: str,
    *,
    require_tip: bool = True,
    expected_delta: str = "any",
    vol_before: float | None = None,
    area_before: float | None = None,
    sketch: Any | None = None,
) -> dict[str, Any]:
    doc.recompute()
    verification = verify_feature(
        doc,
        body,
        feature,
        require_tip=require_tip,
        expected_delta=expected_delta,
        vol_before=vol_before,
        area_before=area_before,
        sketch=sketch,
    )
    if not verification["valid"]:
        errors_joined = "; ".join(verification["recompute_errors"])
        raise RuntimeError(
            f"Kernel verification failed for {operation} and rolled back: {errors_joined}"
        )
    return {
        "document_name": str(doc.Name),
        "body_name": str(body.Name),
        "feature_name": str(feature.Name),
        "operation": operation,
        "verification": verification,
    }


def _resolve_sketch_and_body(
    doc: Any,
    sketch_name: str,
    body_name: str | None = None,
) -> tuple[Any, Any]:
    sketch = doc.getObject(str(sketch_name))
    if sketch is None:
        raise ValueError(f"Sketch '{sketch_name}' not found in document '{doc.Name}'.")
    if getattr(sketch, "TypeId", "") != "Sketcher::SketchObject":
        raise ValueError(f"Object '{sketch_name}' is not a Sketcher::SketchObject.")

    if body_name:
        body = resolve_body(doc, str(body_name), create_if_missing=False)
        if sketch not in getattr(body, "Group", ()):
            raise ValueError(f"Sketch '{sketch_name}' does not belong to body '{body.Name}'.")
        return sketch, body

    for cand in doc.Objects:
        if getattr(cand, "TypeId", "") == "PartDesign::Body" and sketch in getattr(
            cand, "Group", ()
        ):
            return sketch, cand
    raise ValueError(f"Sketch '{sketch_name}' is not owned by any PartDesign::Body.")


def _resolve_originals(body: Any, prev_tip: Any, feature_names: list[str] | None) -> list[Any]:
    if not feature_names:
        if prev_tip is None:
            raise ValueError(f"Body '{body.Name}' has no tip feature to pattern/mirror.")
        return [prev_tip]
    originals: list[Any] = []
    doc = body.Document
    for fname in feature_names:
        obj = doc.getObject(str(fname))
        if obj is None:
            raise ValueError(f"Feature '{fname}' not found in document '{doc.Name}'.")
        if obj not in getattr(body, "Group", ()):
            raise ValueError(f"Feature '{fname}' does not belong to body '{body.Name}'.")
        originals.append(obj)
    return originals


def _require_tip(body: Any) -> Any:
    tip = getattr(body, "Tip", None)
    if tip is None:
        raise ValueError(f"Body '{body.Name}' has no tip solid feature.")
    shape = getattr(tip, "Shape", None)
    if shape is None or shape.isNull():
        raise ValueError(f"Body '{body.Name}' tip feature '{tip.Name}' has no valid shape.")
    return tip


def handle_extrude_box(params: dict[str, Any]) -> dict[str, Any]:
    length_mm = require_positive(params["length_mm"], "length_mm")
    width_mm = require_positive(params["width_mm"], "width_mm")
    height_mm = require_positive(params["height_mm"], "height_mm")
    plane = str(params.get("plane", "TopXY"))
    raw_origin = params.get("origin_mm")
    if raw_origin is None:
        origin = [0.0, 0.0, 0.0]
    else:
        if len(raw_origin) != 3:
            raise ValueError("origin_mm must contain exactly 3 coordinates [x, y, z].")
        origin = [require_finite(c, f"origin_mm[{i}]") for i, c in enumerate(raw_origin)]
    body_name = str(params.get("body_name") or "Body").strip()
    if not body_name:
        raise ValueError("body_name must not be empty.")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    if params.get("body_name") and doc.getObject(body_name) is not None:
        raise ValueError(f"Object '{body_name}' already exists in document '{doc.Name}'.")
    ensure_undo_enabled(doc)

    doc.openTransaction("ExtrudeBox")
    tx_open = True
    try:
        body = doc.addObject("PartDesign::Body", body_name)
        plane_obj = resolve_plane_in_body(body, plane)

        # Transform world origin_mm into the target plane's local (u, v, normal_offset) frame.
        local_origin = plane_obj.Placement.inverse().multVec(
            FreeCAD.Vector(origin[0], origin[1], origin[2])
        )
        ou, ov, ow = float(local_origin.x), float(local_origin.y), float(local_origin.z)

        sketch = body.newObject("Sketcher::SketchObject", "Sketch")
        attach_to_plane(sketch, plane_obj, offset_mm=ow)

        p0 = FreeCAD.Vector(ou, ov, 0.0)
        p1 = FreeCAD.Vector(ou + length_mm, ov, 0.0)
        p2 = FreeCAD.Vector(ou + length_mm, ov + width_mm, 0.0)
        p3 = FreeCAD.Vector(ou, ov + width_mm, 0.0)
        sketch.addGeometry(Part.LineSegment(p0, p1), False)
        sketch.addGeometry(Part.LineSegment(p1, p2), False)
        sketch.addGeometry(Part.LineSegment(p2, p3), False)
        sketch.addGeometry(Part.LineSegment(p3, p0), False)
        sketch.addConstraint(Sketcher.Constraint("Coincident", 0, 2, 1, 1))
        sketch.addConstraint(Sketcher.Constraint("Coincident", 1, 2, 2, 1))
        sketch.addConstraint(Sketcher.Constraint("Coincident", 2, 2, 3, 1))
        sketch.addConstraint(Sketcher.Constraint("Coincident", 3, 2, 0, 1))

        pad = body.newObject("PartDesign::Pad", "Pad")
        pad.Profile = sketch
        pad.Length = height_mm

        doc.recompute()
        verification = verify_feature(doc, body, pad, sketch=sketch)
        if not verification["valid"]:
            errors_joined = "; ".join(verification["recompute_errors"])
            raise RuntimeError(f"Kernel verification failed and rolled back: {errors_joined}")

        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "body_name": str(body.Name),
            "sketch_name": str(sketch.Name),
            "feature_name": str(pad.Name),
            "plane": plane,
            "verification": verification,
        }
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_extrude_cylinder(params: dict[str, Any]) -> dict[str, Any]:
    radius_mm = require_positive(params["radius_mm"], "radius_mm")
    height_mm = require_positive(params["height_mm"], "height_mm")
    plane = str(params.get("plane", "TopXY"))
    raw_center = params.get("center_mm")
    if raw_center is None:
        cx, cy = 0.0, 0.0
    else:
        if len(raw_center) != 2:
            raise ValueError("center_mm must contain exactly 2 coordinates [x, y].")
        cx = require_finite(raw_center[0], "center_mm[0]")
        cy = require_finite(raw_center[1], "center_mm[1]")
    offset_mm = require_finite(params.get("offset_mm", 0.0), "offset_mm")
    cut = bool(params.get("cut", False))
    symmetric = bool(params.get("symmetric", False))
    reversed_dir = bool(params.get("reversed", False))
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("ExtrudeCylinder")
    tx_open = True
    try:
        body = resolve_body(
            doc,
            str(body_name) if body_name else None,
            create_if_missing=not cut,
        )
        vol_before, area_before = body_shape_metrics(body)
        plane_obj = resolve_plane_in_body(body, plane)
        sketch = body.newObject("Sketcher::SketchObject", "CylinderSketch")
        attach_to_plane(sketch, plane_obj, offset_mm=offset_mm)
        sketch.addGeometry(
            Part.Circle(FreeCAD.Vector(cx, cy, 0.0), FreeCAD.Vector(0.0, 0.0, 1.0), radius_mm),
            False,
        )

        feat_type = "PartDesign::Pocket" if cut else "PartDesign::Pad"
        feat_name = "CylinderCut" if cut else "Cylinder"
        feat = body.newObject(feat_type, feat_name)
        feat.Profile = sketch
        feat.Type = "Length"
        feat.Length = height_mm
        feat.Midplane = symmetric
        feat.Reversed = reversed_dir
        op = "extrude_cylinder_cut" if cut else "extrude_cylinder"
        delta = "decrease" if cut else ("increase" if vol_before > 0.0 else "any")
        result = _finalize(
            doc,
            body,
            feat,
            op,
            expected_delta=delta,
            vol_before=vol_before if (cut or vol_before > 0.0) else None,
            area_before=area_before,
            sketch=sketch,
        )
        doc.commitTransaction()
        tx_open = False
        return result
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_extrude_from_sketch(params: dict[str, Any]) -> dict[str, Any]:
    sketch_name = str(params["sketch_name"])
    cut = bool(params.get("cut", False))
    extent_type = str(params.get("extent_type") or "Length")
    length_mm = params.get("length_mm")
    symmetric = bool(params.get("symmetric", False))
    reversed_dir = bool(params.get("reversed", False))
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    if extent_type not in ("Length", "ThroughAll", "UpToFirst", "UpToLast"):
        raise ValueError(f"Unsupported extent_type '{extent_type}'.")
    length_val = require_positive(length_mm, "length_mm") if extent_type == "Length" else None

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("ExtrudeFromSketch")
    tx_open = True
    try:
        sketch, body = _resolve_sketch_and_body(
            doc, sketch_name, str(body_name) if body_name else None
        )
        vol_before, area_before = body_shape_metrics(body)
        feat_type = "PartDesign::Pocket" if cut else "PartDesign::Pad"
        feat_name = "Pocket" if cut else "Pad"
        feat = body.newObject(feat_type, feat_name)
        feat.Profile = sketch

        # FreeCAD 26.3 Pad Type enum uses UpToLast instead of ThroughAll.
        if not cut and extent_type == "ThroughAll":
            feat.Type = "UpToLast"
        else:
            feat.Type = extent_type

        if length_val is not None:
            feat.Length = length_val
        feat.Midplane = symmetric
        feat.Reversed = reversed_dir
        op = "pocket" if cut else "pad"
        delta = "decrease" if cut else ("increase" if vol_before > 0.0 else "any")
        result = _finalize(
            doc,
            body,
            feat,
            op,
            expected_delta=delta,
            vol_before=vol_before if (cut or vol_before > 0.0) else None,
            area_before=area_before,
            sketch=sketch,
        )
        doc.commitTransaction()
        tx_open = False
        return result
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_revolve_profile(params: dict[str, Any]) -> dict[str, Any]:
    sketch_name = str(params["sketch_name"])
    axis = str(params.get("axis") or "Z").strip()
    angle_deg = require_positive(params.get("angle_deg", 360.0), "angle_deg")
    cut = bool(params.get("cut", False))
    symmetric = bool(params.get("symmetric", False))
    reversed_dir = bool(params.get("reversed", False))
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    if angle_deg > 360.0:
        raise ValueError("angle_deg must be in (0, 360].")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("RevolveProfile")
    tx_open = True
    try:
        sketch, body = _resolve_sketch_and_body(
            doc, sketch_name, str(body_name) if body_name else None
        )
        vol_before, area_before = body_shape_metrics(body)
        feat_type = "PartDesign::Groove" if cut else "PartDesign::Revolution"
        feat_name = "Groove" if cut else "Revolution"
        feat = body.newObject(feat_type, feat_name)
        feat.Profile = sketch

        axis_upper = axis.upper()
        if axis_upper == "H_AXIS":
            feat.ReferenceAxis = (sketch, ["H_Axis"])
        elif axis_upper == "V_AXIS":
            feat.ReferenceAxis = (sketch, ["V_Axis"])
        else:
            axis_obj = resolve_axis_in_body(body, axis)
            feat.ReferenceAxis = (axis_obj, [""])

        feat.Angle = angle_deg
        feat.Midplane = symmetric
        feat.Reversed = reversed_dir
        op = "groove" if cut else "revolution"
        delta = "decrease" if cut else ("increase" if vol_before > 0.0 else "any")
        result = _finalize(
            doc,
            body,
            feat,
            op,
            expected_delta=delta,
            vol_before=vol_before if (cut or vol_before > 0.0) else None,
            area_before=area_before,
            sketch=sketch,
        )
        doc.commitTransaction()
        tx_open = False
        return result
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_loft_profiles(params: dict[str, Any]) -> dict[str, Any]:
    sketch_names = [str(n) for n in (params.get("sketch_names") or [])]
    if len(sketch_names) < 2:
        raise ValueError("Loft requires at least 2 sketch names.")
    ruled = bool(params.get("ruled", False))
    closed = bool(params.get("closed", False))
    cut = bool(params.get("cut", False))
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("LoftProfiles")
    tx_open = True
    try:
        first_sketch, body = _resolve_sketch_and_body(
            doc, sketch_names[0], str(body_name) if body_name else None
        )
        sections = []
        for sname in sketch_names[1:]:
            sec, _ = _resolve_sketch_and_body(doc, sname, str(body.Name))
            sections.append(sec)

        vol_before, area_before = body_shape_metrics(body)
        feat_type = "PartDesign::SubtractiveLoft" if cut else "PartDesign::AdditiveLoft"
        feat_name = "SubtractiveLoft" if cut else "AdditiveLoft"
        feat = body.newObject(feat_type, feat_name)
        feat.Profile = first_sketch
        feat.Sections = sections
        feat.Ruled = ruled
        feat.Closed = closed
        op = "subtractive_loft" if cut else "additive_loft"
        delta = "decrease" if cut else ("increase" if vol_before > 0.0 else "any")
        result = _finalize(
            doc,
            body,
            feat,
            op,
            expected_delta=delta,
            vol_before=vol_before if (cut or vol_before > 0.0) else None,
            area_before=area_before,
            sketch=first_sketch,
        )
        doc.commitTransaction()
        tx_open = False
        return result
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_sweep_profile(params: dict[str, Any]) -> dict[str, Any]:
    profile_name = str(params["profile_sketch"])
    path_name = str(params["path_sketch"])
    mode = str(params.get("mode") or "Standard")
    if mode not in ("Standard", "Fixed", "Frenet"):
        raise ValueError(f"Unsupported sweep mode '{mode}'. Use Standard, Fixed, or Frenet.")
    cut = bool(params.get("cut", False))
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("SweepProfile")
    tx_open = True
    try:
        profile_sketch, body = _resolve_sketch_and_body(
            doc, profile_name, str(body_name) if body_name else None
        )
        path_sketch, _ = _resolve_sketch_and_body(doc, path_name, str(body.Name))

        vol_before, area_before = body_shape_metrics(body)
        feat_type = "PartDesign::SubtractivePipe" if cut else "PartDesign::AdditivePipe"
        feat_name = "SubtractivePipe" if cut else "AdditivePipe"
        feat = body.newObject(feat_type, feat_name)
        feat.Profile = profile_sketch
        feat.Spine = (path_sketch, [])
        if hasattr(feat, "Mode"):
            feat.Mode = mode
        op = "subtractive_sweep" if cut else "additive_sweep"
        delta = "decrease" if cut else ("increase" if vol_before > 0.0 else "any")
        result = _finalize(
            doc,
            body,
            feat,
            op,
            expected_delta=delta,
            vol_before=vol_before if (cut or vol_before > 0.0) else None,
            area_before=area_before,
            sketch=profile_sketch,
        )
        doc.commitTransaction()
        tx_open = False
        return result
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_create_hole(params: dict[str, Any]) -> dict[str, Any]:
    diameter_mm = require_positive(params["diameter_mm"], "diameter_mm")
    through_all = bool(params.get("through_all", True))
    depth_val = None if through_all else require_positive(params.get("depth_mm"), "depth_mm")
    cut_type = str(params.get("cut_type") or "None")
    if cut_type not in ("None", "Counterbore", "Countersink", "Counterdrill"):
        raise ValueError(f"Unsupported cut_type '{cut_type}'.")

    cut_diameter_val = None
    cut_depth_val = None
    countersink_angle_deg = require_positive(
        params.get("countersink_angle_deg", 90.0), "countersink_angle_deg"
    )
    if countersink_angle_deg >= 180.0:
        raise ValueError("countersink_angle_deg must be in (0, 180).")
    if cut_type in ("Counterbore", "Countersink", "Counterdrill"):
        cut_diameter_val = require_positive(params.get("cut_diameter_mm"), "cut_diameter_mm")
        if cut_diameter_val <= diameter_mm:
            raise ValueError(f"{cut_type} requires cut_diameter_mm > diameter_mm.")
    if cut_type in ("Counterbore", "Counterdrill"):
        cut_depth_val = require_positive(params.get("cut_depth_mm"), "cut_depth_mm")
        if depth_val is not None and cut_depth_val >= depth_val:
            raise ValueError(f"{cut_type} requires cut_depth_mm < depth_mm for blind holes.")

    reversed_dir = bool(params.get("reversed", False))
    sketch_name = params.get("sketch_name")
    plane = str(params.get("plane") or "TopXY")
    center_mm = params.get("center_mm")
    offset_mm = require_finite(params.get("offset_mm", 0.0), "offset_mm")
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("CreateHole")
    tx_open = True
    try:
        if sketch_name:
            sketch, body = _resolve_sketch_and_body(
                doc, str(sketch_name), str(body_name) if body_name else None
            )
        else:
            body = resolve_body(doc, str(body_name) if body_name else None, create_if_missing=False)
            if center_mm is None:
                cx, cy = 0.0, 0.0
            else:
                if len(center_mm) != 2:
                    raise ValueError("center_mm must contain exactly 2 coordinates [x, y].")
                cx = require_finite(center_mm[0], "center_mm[0]")
                cy = require_finite(center_mm[1], "center_mm[1]")
            plane_obj = resolve_plane_in_body(body, plane)
            sketch = body.newObject("Sketcher::SketchObject", "HoleSketch")
            attach_to_plane(sketch, plane_obj, offset_mm=offset_mm)
            sketch.addGeometry(
                Part.Circle(
                    FreeCAD.Vector(cx, cy, 0.0),
                    FreeCAD.Vector(0.0, 0.0, 1.0),
                    diameter_mm / 2.0,
                ),
                False,
            )

        # FreeCAD 1.0.2 PartDesign::Hole calls getThroughAllLength() when setting
        # DepthType = "ThroughAll", reading sketch.Shape before _finalize recomputes.
        doc.recompute()

        vol_before, area_before = body_shape_metrics(body)
        hole = body.newObject("PartDesign::Hole", "Hole")
        hole.Profile = sketch
        hole.Diameter = diameter_mm
        hole.DepthType = "ThroughAll" if through_all else "Dimension"
        if depth_val is not None:
            hole.Depth = depth_val
        hole.HoleCutType = cut_type
        if cut_diameter_val is not None:
            hole.HoleCutDiameter = cut_diameter_val
        if cut_depth_val is not None:
            hole.HoleCutDepth = cut_depth_val
        if cut_type in ("Countersink", "Counterdrill"):
            hole.HoleCutCountersinkAngle = countersink_angle_deg
        hole.Reversed = reversed_dir
        result = _finalize(
            doc,
            body,
            hole,
            "hole",
            expected_delta="decrease",
            vol_before=vol_before,
            area_before=area_before,
            sketch=sketch,
        )
        doc.commitTransaction()
        tx_open = False
        return result
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_fillet_edges(params: dict[str, Any]) -> dict[str, Any]:
    radius_mm = require_positive(params["radius_mm"], "radius_mm")
    edge_names = [str(n) for n in (params.get("edge_names") or [])]
    all_edges = bool(params.get("all_edges", False))
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("FilletEdges")
    tx_open = True
    try:
        body = resolve_body(doc, str(body_name) if body_name else None, create_if_missing=False)
        tip = _require_tip(body)
        vol_before, area_before = body_shape_metrics(body)
        if all_edges:
            edge_names = [f"Edge{i}" for i in range(1, len(tip.Shape.Edges) + 1)]
        if not edge_names:
            raise ValueError("Provide non-empty edge_names or set all_edges=True.")

        fillet = body.newObject("PartDesign::Fillet", "Fillet")
        fillet.Base = (tip, edge_names)
        fillet.Radius = radius_mm
        result = _finalize(
            doc,
            body,
            fillet,
            "fillet",
            expected_delta="change",
            vol_before=vol_before,
            area_before=area_before,
        )
        doc.commitTransaction()
        tx_open = False
        return result
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_chamfer_edges(params: dict[str, Any]) -> dict[str, Any]:
    size_mm = require_positive(params["size_mm"], "size_mm")
    edge_names = [str(n) for n in (params.get("edge_names") or [])]
    all_edges = bool(params.get("all_edges", False))
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("ChamferEdges")
    tx_open = True
    try:
        body = resolve_body(doc, str(body_name) if body_name else None, create_if_missing=False)
        tip = _require_tip(body)
        vol_before, area_before = body_shape_metrics(body)
        if all_edges:
            edge_names = [f"Edge{i}" for i in range(1, len(tip.Shape.Edges) + 1)]
        if not edge_names:
            raise ValueError("Provide non-empty edge_names or set all_edges=True.")

        chamfer = body.newObject("PartDesign::Chamfer", "Chamfer")
        chamfer.Base = (tip, edge_names)
        chamfer.Size = size_mm
        result = _finalize(
            doc,
            body,
            chamfer,
            "chamfer",
            expected_delta="change",
            vol_before=vol_before,
            area_before=area_before,
        )
        doc.commitTransaction()
        tx_open = False
        return result
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_shell_body(params: dict[str, Any]) -> dict[str, Any]:
    thickness_mm = require_positive(params["thickness_mm"], "thickness_mm")
    face_names = [str(n) for n in (params.get("face_names") or [])]
    inward = bool(params.get("inward", True))
    join_type = str(params.get("join_type") or "Arc")
    if join_type not in ("Arc", "Intersection"):
        raise ValueError(f"Unsupported join_type '{join_type}'. Use Arc or Intersection.")
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    if not face_names:
        raise ValueError("Shell requires at least one open face name in face_names.")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("ShellBody")
    tx_open = True
    try:
        body = resolve_body(doc, str(body_name) if body_name else None, create_if_missing=False)
        tip = _require_tip(body)
        vol_before, area_before = body_shape_metrics(body)
        thickness = body.newObject("PartDesign::Thickness", "Thickness")
        thickness.Base = (tip, face_names)
        thickness.Value = thickness_mm
        thickness.Reversed = inward
        if not hasattr(thickness, "Join"):
            raise RuntimeError("FreeCAD Thickness feature does not expose 'Join' property.")
        thickness.Join = join_type
        delta = "decrease" if inward else "change"
        result = _finalize(
            doc,
            body,
            thickness,
            "shell",
            expected_delta=delta,
            vol_before=vol_before,
            area_before=area_before,
        )
        doc.commitTransaction()
        tx_open = False
        return result
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_add_draft(params: dict[str, Any]) -> dict[str, Any]:
    angle_deg = require_positive(params["angle_deg"], "angle_deg")
    face_names = [str(n) for n in (params.get("face_names") or [])]
    neutral_plane_face = str(params["neutral_plane_face"])
    reversed_dir = bool(params.get("reversed", False))
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    if angle_deg >= 89.0:
        raise ValueError("Draft angle_deg must be in (0, 89).")
    if not face_names:
        raise ValueError("Draft requires at least one face name in face_names.")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("AddDraft")
    tx_open = True
    try:
        body = resolve_body(doc, str(body_name) if body_name else None, create_if_missing=False)
        tip = _require_tip(body)
        vol_before, area_before = body_shape_metrics(body)
        draft = body.newObject("PartDesign::Draft", "Draft")
        draft.Base = (tip, face_names)
        draft.NeutralPlane = (tip, [neutral_plane_face])
        draft.Angle = angle_deg
        draft.Reversed = reversed_dir
        result = _finalize(
            doc,
            body,
            draft,
            "draft",
            expected_delta="change",
            vol_before=vol_before,
            area_before=area_before,
        )
        doc.commitTransaction()
        tx_open = False
        return result
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_circular_pattern(params: dict[str, Any]) -> dict[str, Any]:
    occurrences = require_strict_int(params["occurrences"], "occurrences")
    axis = str(params.get("axis") or "Z")
    angle_deg = require_positive(params.get("angle_deg", 360.0), "angle_deg")
    feature_names = params.get("feature_names")
    reversed_dir = bool(params.get("reversed", False))
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    if occurrences < 2:
        raise ValueError("Circular pattern requires occurrences >= 2.")
    if angle_deg > 360.0:
        raise ValueError("Circular pattern angle_deg must be in (0, 360].")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("CircularPattern")
    tx_open = True
    try:
        body = resolve_body(doc, str(body_name) if body_name else None, create_if_missing=False)
        prev_tip = _require_tip(body)
        vol_before, area_before = body_shape_metrics(body)
        originals = _resolve_originals(body, prev_tip, feature_names)
        axis_obj = resolve_axis_in_body(body, axis)

        pattern = body.newObject("PartDesign::PolarPattern", "PolarPattern")
        pattern.Originals = originals
        pattern.Axis = (axis_obj, [""])
        pattern.Angle = angle_deg
        pattern.Occurrences = occurrences
        pattern.Reversed = reversed_dir
        # FreeCAD 26.3 transform features do not auto-wire BaseFeature or advance Tip.
        pattern.BaseFeature = prev_tip
        body.Tip = pattern
        result = _finalize(
            doc,
            body,
            pattern,
            "circular_pattern",
            expected_delta="change",
            vol_before=vol_before,
            area_before=area_before,
        )
        doc.commitTransaction()
        tx_open = False
        return result
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_linear_pattern(params: dict[str, Any]) -> dict[str, Any]:
    occurrences = require_strict_int(params["occurrences"], "occurrences")
    length_mm = require_positive(params["length_mm"], "length_mm")
    axis = str(params.get("axis") or "X")
    feature_names = params.get("feature_names")
    reversed_dir = bool(params.get("reversed", False))
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    if occurrences < 2:
        raise ValueError("Linear pattern requires occurrences >= 2.")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("LinearPattern")
    tx_open = True
    try:
        body = resolve_body(doc, str(body_name) if body_name else None, create_if_missing=False)
        prev_tip = _require_tip(body)
        vol_before, area_before = body_shape_metrics(body)
        originals = _resolve_originals(body, prev_tip, feature_names)
        axis_obj = resolve_axis_in_body(body, axis)

        pattern = body.newObject("PartDesign::LinearPattern", "LinearPattern")
        pattern.Originals = originals
        pattern.Direction = (axis_obj, [""])
        pattern.Length = length_mm
        pattern.Occurrences = occurrences
        pattern.Reversed = reversed_dir
        # FreeCAD 26.3 transform features do not auto-wire BaseFeature or advance Tip.
        pattern.BaseFeature = prev_tip
        body.Tip = pattern
        result = _finalize(
            doc,
            body,
            pattern,
            "linear_pattern",
            expected_delta="change",
            vol_before=vol_before,
            area_before=area_before,
        )
        doc.commitTransaction()
        tx_open = False
        return result
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_mirror_features(params: dict[str, Any]) -> dict[str, Any]:
    mirror_plane = str(params.get("mirror_plane") or "RightYZ")
    feature_names = params.get("feature_names")
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("MirrorFeatures")
    tx_open = True
    try:
        body = resolve_body(doc, str(body_name) if body_name else None, create_if_missing=False)
        prev_tip = _require_tip(body)
        vol_before, area_before = body_shape_metrics(body)
        originals = _resolve_originals(body, prev_tip, feature_names)
        plane_obj = resolve_plane_in_body(body, mirror_plane)

        mirror = body.newObject("PartDesign::Mirrored", "Mirrored")
        mirror.Originals = originals
        mirror.MirrorPlane = (plane_obj, [""])
        # FreeCAD 26.3 transform features do not auto-wire BaseFeature or advance Tip.
        mirror.BaseFeature = prev_tip
        body.Tip = mirror
        result = _finalize(
            doc,
            body,
            mirror,
            "mirror_features",
            expected_delta="change",
            vol_before=vol_before,
            area_before=area_before,
        )
        doc.commitTransaction()
        tx_open = False
        return result
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_boolean_bodies(params: dict[str, Any]) -> dict[str, Any]:
    base_name = str(params["base_body"])
    tool_names = [str(n) for n in (params.get("tool_bodies") or [])]
    operation = str(params.get("operation") or "Fuse")
    document_name = params.get("document_name")

    if operation not in ("Fuse", "Cut", "Common"):
        raise ValueError(f"Unsupported boolean operation '{operation}'. Use Fuse, Cut, or Common.")
    if not tool_names:
        raise ValueError("Boolean requires at least one tool body in tool_bodies.")
    if len(set(tool_names)) != len(tool_names):
        raise ValueError("Boolean tool_bodies must not contain duplicate body names.")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("BooleanBodies")
    tx_open = True
    try:
        base_body = resolve_body(doc, base_name, create_if_missing=False)
        _require_tip(base_body)
        vol_before, area_before = body_shape_metrics(base_body)
        tool_bodies = []
        for tname in tool_names:
            if tname == base_body.Name:
                raise ValueError("Tool body must be distinct from base_body.")
            tb = resolve_body(doc, tname, create_if_missing=False)
            _require_tip(tb)
            tool_bodies.append(tb)

        bf = base_body.newObject("PartDesign::Boolean", f"Boolean{operation}")
        bf.Type = operation
        bf.setObjects(tool_bodies)
        delta = "decrease" if operation == "Cut" else "change"
        result = _finalize(
            doc,
            base_body,
            bf,
            f"boolean_{operation.lower()}",
            expected_delta=delta,
            vol_before=vol_before,
            area_before=area_before,
        )
        doc.commitTransaction()
        tx_open = False
        return result
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise

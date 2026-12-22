"""PartDesign solid modeling RPC handlers."""

from __future__ import annotations

from typing import Any

import FreeCAD
import Part
import Sketcher
from common import (
    attach_to_plane,
    ensure_undo_enabled,
    resolve_document,
    resolve_plane_in_body,
    verify_feature,
)


def handle_extrude_box(params: dict[str, Any]) -> dict[str, Any]:
    length_mm = float(params["length_mm"])
    width_mm = float(params["width_mm"])
    height_mm = float(params["height_mm"])
    plane = str(params.get("plane", "TopXY"))
    origin = params.get("origin_mm") or [0.0, 0.0, 0.0]
    body_name = params.get("body_name") or "Body"
    document_name = params.get("document_name")

    if length_mm <= 0.0 or width_mm <= 0.0 or height_mm <= 0.0:
        raise ValueError("Box dimensions (length_mm, width_mm, height_mm) must all be positive.")
    if len(origin) != 3:
        raise ValueError("origin_mm must contain exactly 3 coordinates [x, y, z].")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)
    ox, oy, oz = float(origin[0]), float(origin[1]), float(origin[2])

    doc.openTransaction("ExtrudeBox")
    try:
        body = doc.addObject("PartDesign::Body", str(body_name))
        plane_obj = resolve_plane_in_body(body, plane)

        sketch = body.newObject("Sketcher::SketchObject", "Sketch")
        attach_to_plane(sketch, plane_obj, offset_mm=oz)

        p0 = FreeCAD.Vector(ox, oy, 0.0)
        p1 = FreeCAD.Vector(ox + length_mm, oy, 0.0)
        p2 = FreeCAD.Vector(ox + length_mm, oy + width_mm, 0.0)
        p3 = FreeCAD.Vector(ox, oy + width_mm, 0.0)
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
        verification = verify_feature(doc, body, pad)
        if not verification["valid"]:
            doc.abortTransaction()
            doc.recompute()
            errors_joined = "; ".join(verification["recompute_errors"])
            raise RuntimeError(f"Kernel verification failed and rolled back: {errors_joined}")

        doc.commitTransaction()
        return {
            "document_name": str(doc.Name),
            "body_name": str(body.Name),
            "sketch_name": str(sketch.Name),
            "feature_name": str(pad.Name),
            "plane": plane,
            "verification": verification,
        }
    except Exception:
        try:
            doc.abortTransaction()
            doc.recompute()
        except Exception:
            pass
        raise

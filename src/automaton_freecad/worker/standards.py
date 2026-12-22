"""Physical 3D thread (SubtractiveHelix) and involute gear solid builders.

Pure stdlib + FreeCAD APIs only (no third-party dependencies).
"""

from __future__ import annotations

import math
from typing import Any

import FreeCAD
import Part
import Sketcher
from common import (
    abort_transaction_safely,
    attach_to_plane,
    ensure_undo_enabled,
    require_finite,
    require_positive,
    resolve_axis_in_body,
    resolve_body,
    resolve_document,
    resolve_plane_in_body,
    verify_feature,
)


def handle_create_thread(params: dict[str, Any]) -> dict[str, Any]:
    raw_profile = params["profile_rz_mm"]
    pitch_mm = require_positive(params["pitch_mm"], "pitch_mm")
    thread_length_mm = require_positive(params["thread_length_mm"], "thread_length_mm")
    left_handed = bool(params.get("left_handed", False))
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    if len(raw_profile) < 3:
        raise ValueError("Thread cutter profile requires at least 3 (R, Z) points.")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("CreateThread")
    tx_open = True
    try:
        body = resolve_body(doc, str(body_name) if body_name else None, create_if_missing=False)
        tip = getattr(body, "Tip", None)
        tip_shape = getattr(tip, "Shape", None) if tip is not None else None
        if tip_shape is None or tip_shape.isNull():
            raise ValueError(f"Body '{body.Name}' has no valid solid to thread.")
        vol_before = float(body.Shape.Volume)

        xz_plane = resolve_plane_in_body(body, "FrontXZ")
        z_axis = resolve_axis_in_body(body, "Z")

        sketch = body.newObject("Sketcher::SketchObject", "ThreadProfile")
        attach_to_plane(sketch, xz_plane)

        pts = [
            FreeCAD.Vector(
                require_finite(p[0], "profile_r"), require_finite(p[1], "profile_z"), 0.0
            )
            for p in raw_profile
        ]
        n = len(pts)
        for i in range(n):
            sketch.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % n]), False)
        for i in range(n):
            sketch.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % n, 1))

        helix = body.newObject("PartDesign::SubtractiveHelix", "ThreadCut")
        helix.Profile = sketch
        helix.ReferenceAxis = (z_axis, [""])
        helix.Pitch = pitch_mm
        helix.Height = thread_length_mm
        helix.LeftHanded = left_handed

        doc.recompute()
        verification = verify_feature(
            doc,
            body,
            helix,
            expected_delta="decrease",
            vol_before=vol_before,
            sketch=sketch,
        )
        if not verification["valid"]:
            errors_joined = "; ".join(verification["recompute_errors"])
            raise RuntimeError(f"Thread creation failed and rolled back: {errors_joined}")

        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "body_name": str(body.Name),
            "feature_name": str(helix.Name),
            "verification": verification,
        }
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_create_gear(params: dict[str, Any]) -> dict[str, Any]:
    raw_pts = params["perimeter_xy_mm"]
    face_width_mm = require_positive(params["face_width_mm"], "face_width_mm")
    helical_lead_raw = params.get("helical_lead_mm")
    helical_lead_mm = (
        require_finite(helical_lead_raw, "helical_lead_mm")
        if helical_lead_raw is not None
        else None
    )
    left_hand_helix = bool(params.get("left_hand_helix", False))
    bore_raw = params.get("bore_diameter_mm")
    bore_dia_mm = require_positive(bore_raw, "bore_diameter_mm") if bore_raw is not None else None
    keyway_w_raw = params.get("keyway_width_mm")
    keyway_d_raw = params.get("keyway_depth_mm")
    if (keyway_w_raw is None) != (keyway_d_raw is None):
        raise ValueError(
            "keyway_width_mm and keyway_depth_mm must both be provided or both omitted."
        )
    keyway_w_mm = (
        require_positive(keyway_w_raw, "keyway_width_mm") if keyway_w_raw is not None else None
    )
    keyway_d_mm = (
        require_positive(keyway_d_raw, "keyway_depth_mm") if keyway_d_raw is not None else None
    )

    body_name = str(params.get("body_name") or "GearBody").strip()
    if not body_name:
        raise ValueError("body_name must not be empty.")
    document_name = params.get("document_name")

    if len(raw_pts) < 12:
        raise ValueError("Gear involute perimeter requires at least 12 points.")

    doc = resolve_document(str(document_name) if document_name else None)
    if params.get("body_name") and doc.getObject(body_name) is not None:
        raise ValueError(f"Object '{body_name}' already exists in document '{doc.Name}'.")
    ensure_undo_enabled(doc)

    vecs = [
        FreeCAD.Vector(
            require_finite(p[0], "perimeter_x"), require_finite(p[1], "perimeter_y"), 0.0
        )
        for p in raw_pts
    ]
    vecs.append(vecs[0])
    outer_wire = Part.makePolygon(vecs)

    if helical_lead_mm is not None and abs(helical_lead_mm) > 1e-6:
        twist_deg = (360.0 * face_width_mm / helical_lead_mm) * (-1.0 if left_hand_helix else 1.0)
        n_slices = max(4, math.ceil(abs(twist_deg) / 5.0) + 1)
        wires = []
        for idx in range(n_slices):
            frac = idx / (n_slices - 1)
            w_slice = outer_wire.copy()
            w_slice.rotate(
                FreeCAD.Vector(0.0, 0.0, 0.0), FreeCAD.Vector(0.0, 0.0, 1.0), twist_deg * frac
            )
            w_slice.translate(FreeCAD.Vector(0.0, 0.0, face_width_mm * frac))
            wires.append(w_slice)
        gear_solid = Part.makeLoft(wires, True, False)
    else:
        gear_solid = Part.Face(outer_wire).extrude(FreeCAD.Vector(0.0, 0.0, face_width_mm))

    if bore_dia_mm is not None:
        bore_r = bore_dia_mm / 2.0
        cutter = Part.makeCylinder(bore_r, face_width_mm + 2.0, FreeCAD.Vector(0.0, 0.0, -1.0))
        if keyway_w_mm is not None and keyway_d_mm is not None:
            kw_box = Part.makeBox(
                keyway_w_mm,
                bore_r + keyway_d_mm,
                face_width_mm + 2.0,
                FreeCAD.Vector(-keyway_w_mm / 2.0, 0.0, -1.0),
            )
            cutter = cutter.fuse(kw_box)
        gear_solid = gear_solid.cut(cutter)

    doc.openTransaction("CreateGear")
    tx_open = True
    try:
        base_feat = doc.addObject("Part::Feature", f"{body_name}Shape")
        base_feat.Shape = gear_solid
        body = doc.addObject("PartDesign::Body", body_name)
        body.BaseFeature = base_feat
        doc.recompute()

        tip = getattr(body, "Tip", None)
        if tip is None:
            raise RuntimeError(f"Gear body '{body.Name}' did not expose a BaseFeature tip.")
        verification = verify_feature(doc, body, tip)
        if not verification["valid"]:
            errors_joined = "; ".join(verification["recompute_errors"])
            raise RuntimeError(f"Gear creation failed and rolled back: {errors_joined}")

        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "body_name": str(body.Name),
            "feature_name": str(tip.Name),
            "verification": verification,
        }
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise

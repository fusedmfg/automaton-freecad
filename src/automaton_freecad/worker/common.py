"""Shared FreeCAD document, body, plane, transaction, and verification helpers.

Pure stdlib + FreeCAD APIs only (no third-party dependencies).
"""

from __future__ import annotations

from typing import Any

import FreeCAD

PLANE_ROLES = {
    "TopXY": "XY_Plane",
    "FrontXZ": "XZ_Plane",
    "RightYZ": "YZ_Plane",
}

AXIS_ROLES = {
    "X": "X_Axis",
    "Y": "Y_Axis",
    "Z": "Z_Axis",
}

ROTATION_AXES = {
    "X": (1.0, 0.0, 0.0),
    "Y": (0.0, 1.0, 0.0),
    "Z": (0.0, 0.0, 1.0),
}

NORMAL_AXIS_VECTORS = {
    "+X": (1.0, 0.0, 0.0),
    "-X": (-1.0, 0.0, 0.0),
    "+Y": (0.0, 1.0, 0.0),
    "-Y": (0.0, -1.0, 0.0),
    "+Z": (0.0, 0.0, 1.0),
    "-Z": (0.0, 0.0, -1.0),
}


def resolve_document(document_name: str | None) -> Any:
    """Return the named open document, or the active document if omitted."""
    if document_name:
        try:
            doc = FreeCAD.getDocument(document_name)
        except NameError as exc:
            raise ValueError(f"Document '{document_name}' is not open.") from exc
        if doc is None:
            raise ValueError(f"Document '{document_name}' is not open.")
        return doc
    doc = FreeCAD.ActiveDocument
    if doc is None:
        raise ValueError("No active document. Call cad_new_document first.")
    return doc


def ensure_undo_enabled(doc: Any) -> None:
    """Ensure document transactions support rollback via abortTransaction()."""
    if getattr(doc, "UndoMode", 0) != 1:
        doc.UndoMode = 1


def resolve_body(
    doc: Any,
    body_name: str | None = None,
    *,
    create_if_missing: bool = False,
) -> Any:
    """Resolve an existing PartDesign::Body, optionally creating one when requested."""
    if body_name:
        obj = doc.getObject(str(body_name))
        if obj is not None:
            if getattr(obj, "TypeId", "") != "PartDesign::Body":
                raise ValueError(
                    f"Object '{body_name}' in document '{doc.Name}' is a "
                    f"'{getattr(obj, 'TypeId', 'unknown')}', not a PartDesign::Body."
                )
            return obj
        if create_if_missing:
            return doc.addObject("PartDesign::Body", str(body_name))
        raise ValueError(f"Body '{body_name}' not found in document '{doc.Name}'.")

    bodies = [obj for obj in doc.Objects if getattr(obj, "TypeId", "") == "PartDesign::Body"]
    if bodies:
        return bodies[-1]
    if create_if_missing:
        return doc.addObject("PartDesign::Body", "Body")
    raise ValueError(f"Document '{doc.Name}' contains no PartDesign::Body objects.")


def resolve_plane_in_body(body: Any, plane: str) -> Any:
    """Resolve a standard plane name (TopXY/FrontXZ/RightYZ) or existing datum plane."""
    role = PLANE_ROLES.get(plane)
    if role is not None:
        for feat in body.Origin.OriginFeatures:
            if getattr(feat, "Role", None) == role:
                return feat
        raise RuntimeError(f"Origin plane '{role}' not found on body '{body.Name}'.")

    # Look inside the body's Group first, then anywhere in the document.
    for feat in getattr(body, "Group", ()):
        if (
            getattr(feat, "Name", None) == plane or getattr(feat, "Label", None) == plane
        ) and getattr(feat, "TypeId", "") == "PartDesign::Plane":
            return feat
    doc = body.Document
    obj = doc.getObject(plane)
    if obj is not None and getattr(obj, "TypeId", "") == "PartDesign::Plane":
        return obj
    supported = ", ".join(sorted(PLANE_ROLES))
    raise ValueError(
        f"Plane '{plane}' not found. Use one of ({supported}) or an existing PartDesign::Plane."
    )


def resolve_axis_in_body(body: Any, axis: str) -> Any:
    """Resolve an origin axis ('X', 'Y', or 'Z') inside a PartDesign::Body."""
    role = AXIS_ROLES.get(axis.strip().upper())
    if role is None:
        supported = ", ".join(sorted(AXIS_ROLES))
        raise ValueError(f"Unsupported axis '{axis}'. Expected one of: {supported}.")
    for feat in body.Origin.OriginFeatures:
        if getattr(feat, "Role", None) == role:
            return feat
    raise RuntimeError(f"Origin axis '{role}' not found on body '{body.Name}'.")


def attach_to_plane(
    obj: Any,
    plane_obj: Any,
    *,
    offset_mm: float = 0.0,
    angle_deg: float = 0.0,
    rotation_axis: str = "X",
) -> None:
    """Attach a sketch or datum plane to a reference plane with optional offset/rotation."""
    # FreeCAD 1.0+ / 26.x uses AttachmentSupport; older builds used Support.
    if hasattr(obj, "AttachmentSupport"):
        obj.AttachmentSupport = [(plane_obj, "")]
    elif hasattr(obj, "Support"):
        obj.Support = [(plane_obj, "")]
    else:
        raise RuntimeError(
            f"Object '{getattr(obj, 'Name', obj)}' exposes neither AttachmentSupport nor Support."
        )
    obj.MapMode = "FlatFace"

    axis_tuple = ROTATION_AXES.get(rotation_axis.upper())
    if axis_tuple is None:
        supported = ", ".join(sorted(ROTATION_AXES))
        raise ValueError(
            f"Unsupported rotation_axis '{rotation_axis}'. Expected one of: {supported}."
        )
    if offset_mm != 0.0 or angle_deg != 0.0:
        obj.AttachmentOffset = FreeCAD.Placement(
            FreeCAD.Vector(0.0, 0.0, float(offset_mm)),
            FreeCAD.Rotation(FreeCAD.Vector(*axis_tuple), float(angle_deg)),
        )


def collect_state_errors(obj: Any) -> list[str]:
    """Return error descriptions if a FreeCAD object reports Invalid or Error state."""
    state = list(getattr(obj, "State", ()))
    if "Invalid" in state or "Error" in state:
        status = ""
        if hasattr(obj, "getStatusString"):
            try:
                status = str(obj.getStatusString())
            except Exception:
                status = ""
        detail = f"{obj.Name}: {status}" if status else f"{obj.Name}: state={state}"
        return [detail]
    return []


def bbox_to_dict(bb: Any) -> dict[str, float]:
    """Serialize a FreeCAD BoundBox to a dictionary in millimeters."""
    return {
        "x_min": float(bb.XMin),
        "y_min": float(bb.YMin),
        "z_min": float(bb.ZMin),
        "x_max": float(bb.XMax),
        "y_max": float(bb.YMax),
        "z_max": float(bb.ZMax),
    }


def vec_to_list(vec: Any) -> list[float]:
    """Serialize a FreeCAD Vector to a 3-element float list."""
    return [float(vec.x), float(vec.y), float(vec.z)]


def verify_feature(
    doc: Any,
    body: Any,
    feature: Any,
    *,
    require_tip: bool = True,
) -> dict[str, Any]:
    """Validate feature/body state, Tip advancement, B-rep validity, and bounding box."""
    errors: list[str] = []
    for obj in (feature, body):
        errors.extend(collect_state_errors(obj))

    if require_tip:
        tip = getattr(body, "Tip", None)
        if tip is None or getattr(tip, "Name", None) != getattr(feature, "Name", None):
            actual = getattr(tip, "Name", None)
            errors.append(
                f"{body.Name}: Tip is '{actual}', expected '{feature.Name}' "
                "(feature did not advance body tip)."
            )

    shape = getattr(body, "Shape", None)
    shape_valid = False
    volume_mm3 = 0.0
    surface_area_mm2 = 0.0
    bbox: dict[str, float] | None = None

    if shape is not None and not shape.isNull():
        try:
            shape_valid = bool(shape.isValid())
        except Exception as exc:
            errors.append(f"Shape.isValid() raised {exc.__class__.__name__}: {exc}")
        volume_mm3 = float(getattr(shape, "Volume", 0.0))
        surface_area_mm2 = float(getattr(shape, "Area", 0.0))
        bbox = bbox_to_dict(shape.BoundBox)
    else:
        errors.append(f"{body.Name}: resulting shape is null.")

    if not shape_valid and not errors:
        errors.append(f"{body.Name}: OpenCASCADE reported invalid B-rep shape.")
    if volume_mm3 <= 0.0:
        errors.append(f"{body.Name}: expected positive volume, got {volume_mm3}.")

    return {
        "valid": shape_valid and volume_mm3 > 0.0 and not errors,
        "feature_name": str(feature.Name),
        "feature_state": [str(s) for s in getattr(feature, "State", ())],
        "volume_mm3": volume_mm3,
        "surface_area_mm2": surface_area_mm2,
        "bounding_box_mm": bbox,
        "recompute_errors": errors,
    }

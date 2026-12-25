"""Feature lifecycle and multi-body transformation RPC handlers.

Pure stdlib + FreeCAD APIs only (no third-party dependencies).
"""

from __future__ import annotations

import math
import re
from typing import Any

import FreeCAD
import Part
from common import (
    abort_transaction_safely,
    bbox_to_dict,
    collect_state_errors,
    ensure_undo_enabled,
    resolve_body,
    resolve_document,
)

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PROTECTED_ORIGIN_TYPES = frozenset({"App::Origin", "App::Plane", "App::Line", "App::Point"})
_GUARDED_REFERENCE_TYPES = frozenset(
    {
        "Sketcher::SketchObject",
        "PartDesign::Plane",
        "PartDesign::Line",
        "PartDesign::Point",
        "PartDesign::CoordinateSystem",
    }
)
_STANDARD_PLANES: dict[str, tuple[tuple[float, float, float], tuple[float, float, float]]] = {
    "TopXY": ((0.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "FrontXZ": ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
    "RightYZ": ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0)),
}
_VALID_SPLIT_KEEP = ("both", "positive", "negative")


def _require_str(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string (got {type(value).__name__}).")
    return value


def _require_nonempty_str(value: Any, name: str) -> str:
    cleaned = _require_str(value, name).strip()
    if not cleaned:
        raise ValueError(f"{name} must not be empty.")
    return cleaned


def _validate_ident(value: Any, name: str) -> str:
    cleaned = _require_nonempty_str(value, name)
    if not _IDENT_RE.match(cleaned):
        raise ValueError(
            f"Invalid {name} '{value}'. Must match ^[A-Za-z_][A-Za-z0-9_]*$ "
            "(FreeCAD silently rewrites spaces and punctuation)."
        )
    return cleaned


def _require_strict_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{name} must be a finite number (got {type(value).__name__}).")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite (got {value}).")
    return result


def _require_strict_positive(value: Any, name: str) -> float:
    result = _require_strict_number(value, name)
    if result <= 0.0:
        raise ValueError(f"{name} must be strictly positive (got {result}).")
    return result


def _require_vec3(value: Any, name: str) -> tuple[float, float, float]:
    if not isinstance(value, list | tuple) or len(value) != 3:
        raise ValueError(f"{name} must be a 3-element list [x, y, z].")
    return (
        _require_strict_number(value[0], f"{name}[0]"),
        _require_strict_number(value[1], f"{name}[1]"),
        _require_strict_number(value[2], f"{name}[2]"),
    )


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool (got {type(value).__name__}).")
    return value


def _resolve_doc_param(document_name: Any) -> Any:
    if document_name is None:
        return resolve_document(None)
    return resolve_document(_require_nonempty_str(document_name, "document_name"))


def _resolve_body_param(doc: Any, body_name: Any) -> Any:
    if body_name is None:
        return resolve_body(doc, None, create_if_missing=False)
    return resolve_body(doc, _require_nonempty_str(body_name, "body_name"), create_if_missing=False)


def _find_owning_body(doc: Any, obj: Any) -> Any | None:
    for cand in doc.Objects:
        if getattr(cand, "TypeId", "") == "PartDesign::Body" and obj in getattr(cand, "Group", ()):
            return cand
    return None


def _is_protected_origin_object(obj: Any) -> bool:
    return str(getattr(obj, "TypeId", "")) in _PROTECTED_ORIGIN_TYPES


def _check_recompute_not_frozen(doc: Any) -> None:
    if getattr(doc, "RecomputesFrozen", False):
        raise RuntimeError(
            f"Document '{doc.Name}' has RecomputesFrozen=True; cannot verify recompute."
        )


def _snapshot_errors(doc: Any) -> dict[str, list[str]]:
    return {str(obj.Name): collect_state_errors(obj) for obj in doc.Objects}


def _assert_no_new_errors(
    doc: Any,
    preexisting: dict[str, list[str]],
    extra_objs: list[Any] | None = None,
) -> None:
    errors: list[str] = []
    seen: set[str] = set()
    candidates: list[Any] = list(extra_objs or ()) + list(doc.Objects)
    for obj in candidates:
        name = str(obj.Name)
        if name in seen:
            continue
        seen.add(name)
        obj_errors = collect_state_errors(obj)
        if not obj_errors:
            continue
        if preexisting.get(name) == obj_errors:
            continue
        errors.extend(obj_errors)
    if errors:
        joined = "; ".join(errors)
        raise RuntimeError(f"Recompute verification failed and rolled back: {joined}")


def _build_body_state(body: Any) -> dict[str, Any]:
    shape = getattr(body, "Shape", None)
    if shape is None or shape.isNull():
        raise RuntimeError(f"Body '{body.Name}' has a null shape.")
    if not bool(shape.isValid()):
        raise RuntimeError(f"Body '{body.Name}' has an invalid OpenCASCADE B-rep shape.")
    volume_mm3 = float(getattr(shape, "Volume", 0.0))
    surface_area_mm2 = float(getattr(shape, "Area", 0.0))
    if not math.isfinite(volume_mm3) or not math.isfinite(surface_area_mm2):
        raise RuntimeError(
            f"Body '{body.Name}' produced non-finite metrics "
            f"(volume={volume_mm3}, area={surface_area_mm2})."
        )
    if volume_mm3 <= 0.0:
        raise RuntimeError(f"Body '{body.Name}' must have positive volume (got {volume_mm3}).")
    return {
        "body_name": str(body.Name),
        "valid": True,
        "volume_mm3": volume_mm3,
        "surface_area_mm2": surface_area_mm2,
        "bounding_box_mm": bbox_to_dict(shape.BoundBox),
    }


def _extract_world_solid_shape(body: Any) -> Any:
    shape = getattr(body, "Shape", None)
    if shape is None or shape.isNull():
        raise ValueError(f"Body '{body.Name}' has no solid shape.")
    if not bool(shape.isValid()):
        raise ValueError(f"Body '{body.Name}' shape is invalid in OpenCASCADE.")
    vol = float(getattr(shape, "Volume", 0.0))
    if not math.isfinite(vol) or vol <= 0.0:
        raise ValueError(f"Body '{body.Name}' must have positive finite volume (got {vol}).")
    solids = list(getattr(shape, "Solids", ()))
    if not solids:
        raise ValueError(f"Body '{body.Name}' contains no solid topology.")
    if len(solids) == 1:
        return solids[0].copy()
    return Part.makeCompound([s.copy() for s in solids])


def _resolve_cutting_plane(
    doc: Any,
    body: Any,
    plane: Any,
    offset_mm: Any,
    plane_origin_mm: Any,
    plane_normal: Any,
) -> tuple[Any, Any]:
    offset_val = _require_strict_number(offset_mm, "offset_mm")

    if plane_origin_mm is not None and plane_normal is None:
        raise ValueError("plane_origin_mm requires plane_normal to be specified as well.")

    if plane_normal is not None:
        nx, ny, nz = _require_vec3(plane_normal, "plane_normal")
        norm = math.sqrt(nx * nx + ny * ny + nz * nz)
        if norm <= 1e-9:
            raise ValueError("plane_normal must be a non-zero vector.")
        normal_vec = FreeCAD.Vector(nx / norm, ny / norm, nz / norm)
        ox, oy, oz = (
            _require_vec3(plane_origin_mm, "plane_origin_mm")
            if plane_origin_mm is not None
            else (0.0, 0.0, 0.0)
        )
        origin_vec = FreeCAD.Vector(ox, oy, oz) + normal_vec * offset_val
        return origin_vec, normal_vec

    plane_name = _require_nonempty_str(plane, "plane")
    std = _STANDARD_PLANES.get(plane_name)
    if std is not None:
        base_pt, base_n = std
        normal_vec = FreeCAD.Vector(*base_n)
        origin_vec = FreeCAD.Vector(*base_pt) + normal_vec * offset_val
        return origin_vec, normal_vec

    plane_obj = None
    owner_body = None
    for feat in getattr(body, "Group", ()):
        if getattr(feat, "TypeId", "") == "PartDesign::Plane" and (
            getattr(feat, "Name", None) == plane_name or getattr(feat, "Label", None) == plane_name
        ):
            plane_obj = feat
            owner_body = body
            break

    if plane_obj is None:
        for obj in doc.Objects:
            if getattr(obj, "TypeId", "") == "PartDesign::Plane" and (
                getattr(obj, "Name", None) == plane_name
                or getattr(obj, "Label", None) == plane_name
            ):
                plane_obj = obj
                owner_body = _find_owning_body(doc, obj)
                break

    if plane_obj is None:
        supported = ", ".join(sorted(_STANDARD_PLANES))
        raise ValueError(
            f"Plane '{plane_name}' not found. Use one of ({supported}), a PartDesign::Plane, "
            "or pass plane_normal (+ optional plane_origin_mm)."
        )

    pl = (
        owner_body.Placement.multiply(plane_obj.Placement)
        if owner_body is not None
        else plane_obj.Placement
    )
    normal_vec = pl.Rotation.multVec(FreeCAD.Vector(0.0, 0.0, 1.0))
    if normal_vec.Length <= 1e-9:
        raise ValueError(f"Datum plane '{plane_name}' has a degenerate normal.")
    normal_vec.normalize()
    origin_vec = FreeCAD.Vector(pl.Base) + normal_vec * offset_val
    return origin_vec, normal_vec


def _find_pattern_dependents(feat: Any, body: Any, *, active_only: bool = False) -> list[str]:
    deps: list[str] = []
    seen: set[str] = set()
    candidates = list(getattr(feat, "InList", ())) + list(getattr(body, "Group", ()))
    for obj in candidates:
        if obj is feat or obj is body:
            continue
        name = str(getattr(obj, "Name", ""))
        if not name or name in seen:
            continue
        if active_only and bool(getattr(obj, "Suppressed", False)):
            continue
        originals = getattr(obj, "Originals", None)
        if isinstance(originals, list | tuple) and any(o is feat for o in originals):
            seen.add(name)
            deps.append(name)
    return sorted(deps)


def _has_active_base_predecessor(feat: Any) -> bool:
    cur = getattr(feat, "BaseFeature", None)
    visited: set[int] = set()
    while cur is not None and id(cur) not in visited:
        visited.add(id(cur))
        if not bool(getattr(cur, "Suppressed", False)):
            return True
        cur = getattr(cur, "BaseFeature", None)
    return False


def _find_active_downstream_features(feat: Any, body: Any) -> list[str]:
    deps: list[str] = []
    for obj in getattr(body, "Group", ()):
        if obj is feat or not hasattr(obj, "BaseFeature"):
            continue
        if bool(getattr(obj, "Suppressed", False)):
            continue
        cur = getattr(obj, "BaseFeature", None)
        visited: set[int] = set()
        while cur is not None and id(cur) not in visited:
            if cur is feat:
                deps.append(str(obj.Name))
                break
            visited.add(id(cur))
            if not bool(getattr(cur, "Suppressed", False)):
                break
            cur = getattr(cur, "BaseFeature", None)
    return sorted(deps)


def _allocate_helper_name(
    doc: Any,
    base_body_name: str,
    reserved_names: set[str] | None = None,
) -> str:
    reserved = reserved_names or set()
    candidate = f"{base_body_name}_Shape"
    if candidate not in reserved and doc.getObject(candidate) is None:
        return candidate
    idx = 1
    while f"{candidate}_{idx}" in reserved or doc.getObject(f"{candidate}_{idx}") is not None:
        idx += 1
    return f"{candidate}_{idx}"


def _wrap_shape_in_body(
    doc: Any,
    shape: Any,
    target_body_name: str,
    *,
    reserved_names: set[str] | None = None,
) -> Any:
    helper_name = _allocate_helper_name(doc, target_body_name, reserved_names=reserved_names)
    helper = doc.addObject("Part::Feature", helper_name)
    helper.Shape = shape
    if hasattr(helper, "Visibility"):
        helper.Visibility = False

    new_body = doc.addObject("PartDesign::Body", target_body_name)
    if str(new_body.Name) != target_body_name:
        raise ValueError(
            f"FreeCAD renamed body '{target_body_name}' to '{new_body.Name}'. "
            "Use a unique ASCII identifier."
        )
    if len(getattr(shape, "Solids", ())) > 1 and hasattr(new_body, "AllowCompound"):
        new_body.AllowCompound = True
    new_body.BaseFeature = helper
    return new_body


def _extract_profile_sketch(feat: Any, body: Any) -> Any | None:
    prof = getattr(feat, "Profile", None)
    if prof is None:
        return None
    target = prof[0] if isinstance(prof, tuple | list) and prof else prof
    if getattr(target, "TypeId", "") != "Sketcher::SketchObject":
        return None
    if target not in getattr(body, "Group", ()):
        return None
    return target


def handle_delete_feature(params: dict[str, Any]) -> dict[str, Any]:
    feature_name = _require_nonempty_str(params["feature_name"], "feature_name")
    raw_body_name = params.get("body_name")
    delete_profile_sketch = _require_bool(
        params.get("delete_profile_sketch", False),
        "delete_profile_sketch",
    )
    doc = _resolve_doc_param(params.get("document_name"))
    ensure_undo_enabled(doc)
    _check_recompute_not_frozen(doc)

    feat = doc.getObject(feature_name)
    if feat is None:
        raise ValueError(f"Feature '{feature_name}' not found in document '{doc.Name}'.")
    if getattr(feat, "TypeId", "") == "PartDesign::Body":
        raise ValueError(
            f"'{feature_name}' is a PartDesign::Body, not a feature inside a body. "
            "Close or remove bodies explicitly."
        )
    if _is_protected_origin_object(feat):
        raise ValueError(f"Cannot delete protected origin object '{feature_name}' ({feat.TypeId}).")

    if raw_body_name is not None:
        body = _resolve_body_param(doc, raw_body_name)
        if feat not in getattr(body, "Group", ()):
            raise ValueError(f"Feature '{feature_name}' does not belong to body '{body.Name}'.")
    else:
        body = _find_owning_body(doc, feat)
        if body is None:
            raise ValueError(
                f"Object '{feature_name}' is not owned by any PartDesign::Body in '{doc.Name}'."
            )

    # Guard base imported shape features, reference objects, and pattern Originals links.
    feat_type = str(getattr(feat, "TypeId", ""))
    if feat_type == "PartDesign::FeatureBase":
        raise ValueError(
            f"Cannot delete '{feature_name}' (PartDesign::FeatureBase): it provides the base "
            f"solid for body '{body.Name}'."
        )
    if feat_type in _GUARDED_REFERENCE_TYPES:
        dependents = [
            str(o.Name) for o in getattr(feat, "InList", ()) if o is not body and o != body
        ]
        if dependents:
            deps_str = ", ".join(sorted(dependents))
            raise ValueError(
                f"Cannot delete '{feature_name}' ({feat_type}) while referenced by: {deps_str}."
            )
    pattern_deps = _find_pattern_dependents(feat, body, active_only=False)
    if pattern_deps:
        deps_str = ", ".join(pattern_deps)
        raise ValueError(
            f"Cannot delete '{feature_name}' while referenced in Originals by: {deps_str}."
        )

    preexisting = _snapshot_errors(doc)
    doc.openTransaction("DeleteFeature")
    tx_open = True
    try:
        prev_base = getattr(feat, "BaseFeature", None)
        profile_sketch = _extract_profile_sketch(feat, body) if delete_profile_sketch else None

        for other in list(getattr(body, "Group", ())):
            if other is feat:
                continue
            if getattr(other, "BaseFeature", None) is feat:
                other.BaseFeature = prev_base

        if getattr(body, "Tip", None) is feat:
            body.Tip = prev_base

        body.removeObject(feat)
        doc.removeObject(str(feat.Name))
        deleted = [feature_name]

        if profile_sketch is not None:
            remaining_refs = [
                o for o in getattr(profile_sketch, "InList", ()) if o is not body and o != body
            ]
            if not remaining_refs:
                sk_name = str(profile_sketch.Name)
                body.removeObject(profile_sketch)
                doc.removeObject(sk_name)
                deleted.append(sk_name)

        doc.recompute()
        _assert_no_new_errors(doc, preexisting, [body, *list(getattr(body, "Group", ()))])

        if doc.getObject(feature_name) is not None:
            raise RuntimeError(f"Failed to delete feature '{feature_name}'.")

        tip = getattr(body, "Tip", None)
        body_state = _build_body_state(body) if tip is not None else None
        new_tip = str(tip.Name) if tip is not None else None

        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "body_name": str(body.Name),
            "deleted_features": deleted,
            "new_tip": new_tip,
            "body_state": body_state,
        }
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
        raise


def handle_set_feature_suppressed(params: dict[str, Any]) -> dict[str, Any]:
    feature_name = _require_nonempty_str(params["feature_name"], "feature_name")
    suppressed = _require_bool(params["suppressed"], "suppressed")
    raw_body_name = params.get("body_name")
    doc = _resolve_doc_param(params.get("document_name"))
    ensure_undo_enabled(doc)
    _check_recompute_not_frozen(doc)

    feat = doc.getObject(feature_name)
    if feat is None:
        raise ValueError(f"Feature '{feature_name}' not found in document '{doc.Name}'.")
    if raw_body_name is not None:
        body = _resolve_body_param(doc, raw_body_name)
        if feat not in getattr(body, "Group", ()):
            raise ValueError(f"Feature '{feature_name}' does not belong to body '{body.Name}'.")
    else:
        body = _find_owning_body(doc, feat)
        if body is None:
            raise ValueError(
                f"Feature '{feature_name}' is not owned by any PartDesign::Body in '{doc.Name}'."
            )

    if not hasattr(feat, "Suppressed"):
        raise ValueError(
            f"Object '{feat.Name}' ({getattr(feat, 'TypeId', 'unknown')}) does not support "
            "PartDesign suppression."
        )

    if suppressed:
        active_patterns = _find_pattern_dependents(feat, body, active_only=True)
        if active_patterns:
            deps_str = ", ".join(active_patterns)
            raise ValueError(
                f"Cannot suppress '{feat.Name}' while referenced by active pattern feature(s): "
                f"{deps_str}."
            )
        if not _has_active_base_predecessor(feat):
            downstream = _find_active_downstream_features(feat, body)
            if downstream:
                deps_str = ", ".join(downstream)
                raise ValueError(
                    f"Cannot suppress base feature '{feat.Name}' while active downstream "
                    f"feature(s) depend on it: {deps_str} (would invert or invalidate the body)."
                )

    preexisting = _snapshot_errors(doc)
    doc.openTransaction("SetFeatureSuppressed")
    tx_open = True
    try:
        feat.Suppressed = suppressed
        doc.recompute()
        _assert_no_new_errors(doc, preexisting, [body, feat, *list(getattr(body, "Group", ()))])

        actual_suppressed = bool(feat.Suppressed)
        if actual_suppressed is not suppressed:
            raise RuntimeError(
                f"Feature '{feat.Name}' Suppressed stayed {actual_suppressed} "
                f"(expected {suppressed})."
            )

        body_state = _build_body_state(body)
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "body_name": str(body.Name),
            "feature_name": str(feat.Name),
            "suppressed": actual_suppressed,
            "body_state": body_state,
        }
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
        raise


def handle_rename_feature(params: dict[str, Any]) -> dict[str, Any]:
    feature_name = _require_nonempty_str(params["feature_name"], "feature_name")
    new_label = _require_nonempty_str(params["new_label"], "new_label")
    doc = _resolve_doc_param(params.get("document_name"))
    ensure_undo_enabled(doc)
    _check_recompute_not_frozen(doc)

    obj = doc.getObject(feature_name)
    if obj is None:
        raise ValueError(f"Object '{feature_name}' not found in document '{doc.Name}'.")
    if _is_protected_origin_object(obj):
        raise ValueError(f"Cannot rename protected origin object '{feature_name}' ({obj.TypeId}).")

    old_label = str(obj.Label)
    owner = _find_owning_body(doc, obj)
    preexisting = _snapshot_errors(doc)

    doc.openTransaction("RenameFeature")
    tx_open = True
    try:
        obj.Label = new_label
        doc.recompute()
        _assert_no_new_errors(doc, preexisting, [obj])

        actual_label = str(obj.Label)
        if actual_label != new_label:
            raise RuntimeError(
                f"Object '{obj.Name}' Label became '{actual_label}' (expected '{new_label}')."
            )

        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "body_name": str(owner.Name) if owner is not None else None,
            "name": str(obj.Name),
            "old_label": old_label,
            "new_label": actual_label,
            "type_id": str(getattr(obj, "TypeId", "")),
        }
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
        raise


def handle_scale_body(params: dict[str, Any]) -> dict[str, Any]:
    sx = _require_strict_positive(params["scale_x"], "scale_x")
    raw_sy = params.get("scale_y")
    raw_sz = params.get("scale_z")
    if (raw_sy is None) != (raw_sz is None):
        raise ValueError(
            "Provide both scale_y and scale_z for non-uniform scaling, "
            "or omit both for uniform scaling."
        )
    if raw_sy is None and raw_sz is None:
        sy = sx
        sz = sx
    else:
        sy = _require_strict_positive(raw_sy, "scale_y")
        sz = _require_strict_positive(raw_sz, "scale_z")

    raw_center = params.get("center_mm")
    center = _require_vec3(raw_center, "center_mm") if raw_center is not None else (0.0, 0.0, 0.0)

    doc = _resolve_doc_param(params.get("document_name"))
    ensure_undo_enabled(doc)
    _check_recompute_not_frozen(doc)

    body = _resolve_body_param(doc, params.get("body_name"))
    src = _extract_world_solid_shape(body)
    orig_vol = float(src.Volume)

    raw_new_name = params.get("new_body_name")
    target_name = (
        _validate_ident(raw_new_name, "new_body_name")
        if raw_new_name is not None
        else f"{body.Name}_Scaled"
    )
    if doc.getObject(target_name) is not None:
        raise ValueError(f"Object '{target_name}' already exists in document '{doc.Name}'.")

    center_vec = FreeCAD.Vector(*center)
    if sx == sy == sz:
        scaled = src.copy()
        scaled.scale(sx, center_vec)
    else:
        m_to_origin = FreeCAD.Matrix()
        m_to_origin.move(-center_vec)
        m_scale = FreeCAD.Matrix()
        m_scale.scale(sx, sy, sz)
        m_back = FreeCAD.Matrix()
        m_back.move(center_vec)
        scaled = src.transformGeometry(m_back * m_scale * m_to_origin)

    if scaled is None or scaled.isNull() or not bool(scaled.isValid()):
        raise RuntimeError(f"Scaled geometry for body '{body.Name}' is invalid.")
    expected_vol = orig_vol * sx * sy * sz
    scaled_vol = float(scaled.Volume)
    if not math.isfinite(scaled_vol) or scaled_vol <= 0.0:
        raise RuntimeError(f"Scaled body produced non-positive volume: {scaled_vol}.")
    if abs(scaled_vol / expected_vol - 1.0) > 0.01:
        raise RuntimeError(
            f"Scaled volume {scaled_vol:.4f} differs from expected {expected_vol:.4f} by > 1%."
        )

    preexisting = _snapshot_errors(doc)
    doc.openTransaction("ScaleBody")
    tx_open = True
    try:
        new_body = _wrap_shape_in_body(doc, scaled, target_name)
        doc.recompute()
        _assert_no_new_errors(doc, preexisting, [new_body])
        if getattr(new_body, "Tip", None) is None:
            raise RuntimeError(f"New scaled body '{new_body.Name}' has no Tip feature.")
        body_state = _build_body_state(new_body)

        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "source_body_name": str(body.Name),
            "body_name": str(new_body.Name),
            "operation": "scale",
            "body_state": body_state,
        }
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
        raise


def handle_mirror_body(params: dict[str, Any]) -> dict[str, Any]:
    doc = _resolve_doc_param(params.get("document_name"))
    ensure_undo_enabled(doc)
    _check_recompute_not_frozen(doc)

    body = _resolve_body_param(doc, params.get("body_name"))
    src = _extract_world_solid_shape(body)
    orig_vol = float(src.Volume)

    origin_vec, normal_vec = _resolve_cutting_plane(
        doc,
        body,
        params.get("plane", "RightYZ"),
        params.get("offset_mm", 0.0),
        params.get("plane_origin_mm"),
        params.get("plane_normal"),
    )

    raw_new_name = params.get("new_body_name")
    target_name = (
        _validate_ident(raw_new_name, "new_body_name")
        if raw_new_name is not None
        else f"{body.Name}_Mirrored"
    )
    if doc.getObject(target_name) is not None:
        raise ValueError(f"Object '{target_name}' already exists in document '{doc.Name}'.")

    mirrored = src.mirror(origin_vec, normal_vec)
    if mirrored is None or mirrored.isNull() or not bool(mirrored.isValid()):
        raise RuntimeError(f"Mirrored geometry for body '{body.Name}' is invalid.")
    mirrored_vol = float(mirrored.Volume)
    if not math.isfinite(mirrored_vol) or mirrored_vol <= 0.0:
        raise RuntimeError(f"Mirrored body produced non-positive volume: {mirrored_vol}.")
    if abs(mirrored_vol - orig_vol) / orig_vol > 1e-3:
        raise RuntimeError(
            f"Mirrored volume {mirrored_vol:.4f} does not match original {orig_vol:.4f}."
        )

    preexisting = _snapshot_errors(doc)
    doc.openTransaction("MirrorBody")
    tx_open = True
    try:
        new_body = _wrap_shape_in_body(doc, mirrored, target_name)
        doc.recompute()
        _assert_no_new_errors(doc, preexisting, [new_body])
        if getattr(new_body, "Tip", None) is None:
            raise RuntimeError(f"New mirrored body '{new_body.Name}' has no Tip feature.")
        body_state = _build_body_state(new_body)

        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "source_body_name": str(body.Name),
            "body_name": str(new_body.Name),
            "operation": "mirror",
            "body_state": body_state,
        }
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
        raise


def handle_split_body(params: dict[str, Any]) -> dict[str, Any]:
    keep = _require_nonempty_str(params.get("keep", "both"), "keep")
    if keep not in _VALID_SPLIT_KEEP:
        supported = ", ".join(_VALID_SPLIT_KEEP)
        raise ValueError(f"Unsupported keep mode '{keep}'. Expected one of: {supported}.")

    doc = _resolve_doc_param(params.get("document_name"))
    ensure_undo_enabled(doc)
    _check_recompute_not_frozen(doc)

    body = _resolve_body_param(doc, params.get("body_name"))
    src = _extract_world_solid_shape(body)
    orig_vol = float(src.Volume)

    origin_vec, normal_vec = _resolve_cutting_plane(
        doc,
        body,
        params.get("plane", "RightYZ"),
        params.get("offset_mm", 0.0),
        params.get("plane_origin_mm"),
        params.get("plane_normal"),
    )

    # Project body bbox center onto the cutting plane so half-space boxes always enclose it.
    bb = src.BoundBox
    signed_dist = (bb.Center - origin_vec).dot(normal_vec)
    cut_center = bb.Center - normal_vec * signed_dist
    extent = max(float(bb.DiagonalLength), 100.0) * 8.0 + 1000.0
    rot = FreeCAD.Rotation(FreeCAD.Vector(0.0, 0.0, 1.0), normal_vec)

    pos_box = Part.makeBox(
        extent, extent, extent, FreeCAD.Vector(-extent / 2.0, -extent / 2.0, 0.0)
    )
    pos_box.Placement = FreeCAD.Placement(cut_center, rot)
    neg_box = Part.makeBox(
        extent, extent, extent, FreeCAD.Vector(-extent / 2.0, -extent / 2.0, -extent)
    )
    neg_box.Placement = FreeCAD.Placement(cut_center, rot)

    s_pos = src.common(pos_box)
    s_neg = src.common(neg_box)

    pos_ok = (
        s_pos is not None
        and not s_pos.isNull()
        and bool(s_pos.isValid())
        and len(getattr(s_pos, "Solids", ())) >= 1
        and float(s_pos.Volume) > 1e-6
    )
    neg_ok = (
        s_neg is not None
        and not s_neg.isNull()
        and bool(s_neg.isValid())
        and len(getattr(s_neg, "Solids", ())) >= 1
        and float(s_neg.Volume) > 1e-6
    )
    if not (pos_ok and neg_ok):
        raise ValueError(
            f"Splitting plane does not intersect body '{body.Name}' into two valid solids."
        )

    vol_pos = float(s_pos.Volume)
    vol_neg = float(s_neg.Volume)
    if abs((vol_pos + vol_neg) - orig_vol) / orig_vol > 1e-3:
        raise RuntimeError(
            f"Split volume conservation failed: {vol_pos:.4f} + {vol_neg:.4f} != {orig_vol:.4f}."
        )

    targets: list[tuple[str, Any]] = []
    if keep in ("both", "positive"):
        raw_pos = params.get("positive_body_name")
        pos_name = (
            _validate_ident(raw_pos, "positive_body_name")
            if raw_pos is not None
            else f"{body.Name}_Pos"
        )
        targets.append((pos_name, s_pos))
    if keep in ("both", "negative"):
        raw_neg = params.get("negative_body_name")
        neg_name = (
            _validate_ident(raw_neg, "negative_body_name")
            if raw_neg is not None
            else f"{body.Name}_Neg"
        )
        targets.append((neg_name, s_neg))

    target_names = [name for name, _shape in targets]
    if len(set(target_names)) != len(target_names):
        raise ValueError("positive_body_name and negative_body_name must be distinct.")
    for name in target_names:
        if doc.getObject(name) is not None:
            raise ValueError(f"Object '{name}' already exists in document '{doc.Name}'.")

    preexisting = _snapshot_errors(doc)
    reserved = set(target_names)
    doc.openTransaction("SplitBody")
    tx_open = True
    try:
        created_objs: list[Any] = []
        for name, half_shape in targets:
            created_objs.append(_wrap_shape_in_body(doc, half_shape, name, reserved_names=reserved))
        doc.recompute()
        _assert_no_new_errors(doc, preexisting, created_objs)

        created_states: list[dict[str, Any]] = []
        for new_body in created_objs:
            if getattr(new_body, "Tip", None) is None:
                raise RuntimeError(f"Split body '{new_body.Name}' has no Tip feature.")
            created_states.append(_build_body_state(new_body))

        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "source_body_name": str(body.Name),
            "keep": keep,
            "plane_origin_mm": [float(origin_vec.x), float(origin_vec.y), float(origin_vec.z)],
            "plane_normal": [float(normal_vec.x), float(normal_vec.y), float(normal_vec.z)],
            "original_volume_mm3": orig_vol,
            "created_bodies": created_states,
        }
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
        raise

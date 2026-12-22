"""Topology query, feature listing, mass properties, and B-rep check handlers."""

from __future__ import annotations

from typing import Any

from common import (
    NORMAL_AXIS_VECTORS,
    bbox_to_dict,
    collect_state_errors,
    require_finite,
    require_positive,
    resolve_body,
    resolve_document,
    vec_to_list,
)


def _require_body_shape(params: dict[str, Any]) -> tuple[Any, Any, Any]:
    doc = resolve_document(str(params["document_name"]) if params.get("document_name") else None)
    body_name = params.get("body_name")
    body = resolve_body(doc, str(body_name) if body_name else None, create_if_missing=False)
    shape = getattr(body, "Shape", None)
    if shape is None or shape.isNull():
        raise ValueError(f"Body '{body.Name}' has no valid solid shape.")
    return doc, body, shape


def handle_list_features(params: dict[str, Any]) -> list[dict[str, Any]]:
    doc = resolve_document(str(params["document_name"]) if params.get("document_name") else None)
    body_name = params.get("body_name")
    tip_name = ""
    if body_name:
        body = resolve_body(doc, str(body_name), create_if_missing=False)
        tip = getattr(body, "Tip", None)
        tip_name = str(tip.Name) if tip is not None else ""
        objects = list(getattr(body, "Group", ()))
    else:
        bodies = [obj for obj in doc.Objects if getattr(obj, "TypeId", "") == "PartDesign::Body"]
        if len(bodies) == 1:
            tip = getattr(bodies[0], "Tip", None)
            tip_name = str(tip.Name) if tip is not None else ""
            objects = list(getattr(bodies[0], "Group", ()))
        else:
            objects = list(doc.Objects)

    results: list[dict[str, Any]] = []
    for obj in objects:
        shape = getattr(obj, "Shape", None)
        has_valid = False
        if shape is not None and not shape.isNull():
            try:
                has_valid = bool(shape.isValid())
            except Exception:
                has_valid = False
        results.append(
            {
                "name": str(obj.Name),
                "label": str(obj.Label),
                "type_id": str(getattr(obj, "TypeId", "")),
                "state": [str(s) for s in getattr(obj, "State", ())],
                "is_tip": str(obj.Name) == tip_name and bool(tip_name),
                "has_valid_shape": has_valid,
            }
        )
    return results


def handle_query_faces(params: dict[str, Any]) -> list[dict[str, Any]]:
    _doc, _body, shape = _require_body_shape(params)
    surface_filter = str(params.get("surface_type") or "").strip().lower()
    normal_axis = params.get("normal_axis")
    min_area = params.get("min_area_mm2")

    target_normal: tuple[float, float, float] | None = None
    if normal_axis is not None:
        key = str(normal_axis).strip().upper()
        target_normal = NORMAL_AXIS_VECTORS.get(key)
        if target_normal is None:
            supported = ", ".join(sorted(NORMAL_AXIS_VECTORS))
            raise ValueError(
                f"Unsupported normal_axis '{normal_axis}'. Expected one of: {supported}."
            )

    out: list[dict[str, Any]] = []
    for idx, face in enumerate(shape.Faces, start=1):
        surf_type = type(face.Surface).__name__
        area = float(face.Area)
        u0, u1, v0, v1 = face.ParameterRange
        n = face.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
        normal = [float(n.x), float(n.y), float(n.z)]

        if surface_filter and surface_filter not in surf_type.lower():
            continue
        if min_area is not None and area < float(min_area):
            continue
        if target_normal is not None:
            dot = n.x * target_normal[0] + n.y * target_normal[1] + n.z * target_normal[2]
            if dot < 0.99:
                continue

        out.append(
            {
                "name": f"Face{idx}",
                "index": idx,
                "surface_type": surf_type,
                "area_mm2": area,
                "centroid_mm": vec_to_list(face.CenterOfMass),
                "normal": normal,
                "bounding_box_mm": bbox_to_dict(face.BoundBox),
            }
        )
    return out


def handle_query_edges(params: dict[str, Any]) -> list[dict[str, Any]]:
    _doc, _body, shape = _require_body_shape(params)
    curve_filter = str(params.get("curve_type") or "").strip().lower()
    min_len = params.get("min_length_mm")
    max_len = params.get("max_length_mm")
    z_mm = params.get("z_mm")
    z_tol = require_finite(params.get("z_tolerance_mm", 0.05), "z_tolerance_mm")
    if z_tol < 0.0:
        raise ValueError("z_tolerance_mm must be non-negative.")

    out: list[dict[str, Any]] = []
    for idx, edge in enumerate(shape.Edges, start=1):
        curve_type = type(edge.Curve).__name__
        length = float(edge.Length)
        mid = edge.CenterOfMass
        bb = edge.BoundBox
        verts = edge.Vertexes
        start_pt = vec_to_list(verts[0].Point) if verts else vec_to_list(mid)
        end_pt = vec_to_list(verts[-1].Point) if len(verts) > 1 else start_pt

        if curve_filter and curve_filter not in curve_type.lower():
            continue
        if min_len is not None and length < float(min_len):
            continue
        if max_len is not None and length > float(max_len):
            continue
        if z_mm is not None:
            target_z = float(z_mm)
            if abs(float(bb.ZMin) - target_z) > z_tol or abs(float(bb.ZMax) - target_z) > z_tol:
                continue

        out.append(
            {
                "name": f"Edge{idx}",
                "index": idx,
                "curve_type": curve_type,
                "length_mm": length,
                "midpoint_mm": vec_to_list(mid),
                "start_mm": start_pt,
                "end_mm": end_pt,
                "is_closed": bool(edge.isClosed()),
                "bounding_box_mm": bbox_to_dict(bb),
            }
        )
    return out


def handle_get_mass_properties(params: dict[str, Any]) -> dict[str, Any]:
    _doc, body, shape = _require_body_shape(params)
    density = params.get("density_g_cm3")
    density_val: float | None = None
    mass_grams: float | None = None
    volume_mm3 = float(shape.Volume)
    if density is not None:
        density_val = require_positive(density, "density_g_cm3")
        # 1 cm^3 = 1000 mm^3
        mass_grams = volume_mm3 * density_val / 1000.0

    # True principal moments of inertia (invariant under part rotation).
    pp_target = shape
    if not hasattr(pp_target, "PrincipalProperties") and getattr(shape, "Solids", ()):
        pp_target = shape.Solids[0]
    pp = getattr(pp_target, "PrincipalProperties", None)
    if pp and "Moments" in pp:
        principal_moments = sorted((float(m) for m in pp["Moments"]), reverse=True)
    else:
        moi = shape.MatrixOfInertia
        principal_moments = sorted((float(moi.A11), float(moi.A22), float(moi.A33)), reverse=True)
    return {
        "body_name": str(body.Name),
        "volume_mm3": volume_mm3,
        "surface_area_mm2": float(shape.Area),
        "center_of_mass_mm": vec_to_list(shape.CenterOfMass),
        "principal_moments_mm5": principal_moments,
        "density_g_cm3": density_val,
        "mass_grams": mass_grams,
        "bounding_box_mm": bbox_to_dict(shape.BoundBox),
    }


def handle_get_bounding_box(params: dict[str, Any]) -> dict[str, Any]:
    _doc, body, shape = _require_body_shape(params)
    bb = shape.BoundBox
    return {
        "body_name": str(body.Name),
        "bounding_box_mm": bbox_to_dict(bb),
        "size_mm": [
            float(bb.XMax - bb.XMin),
            float(bb.YMax - bb.YMin),
            float(bb.ZMax - bb.ZMin),
        ],
    }


def handle_check_geometry(params: dict[str, Any]) -> dict[str, Any]:
    _doc, body, shape = _require_body_shape(params)
    run_bop = bool(params.get("run_bop_check", True))

    feature_errors: list[str] = []
    feature_errors.extend(collect_state_errors(body))
    for obj in getattr(body, "Group", ()):
        feature_errors.extend(collect_state_errors(obj))

    bop_errors: list[str] = []
    shape_valid = bool(shape.isValid())
    if run_bop:
        try:
            shape.check(True)
        except Exception as exc:
            bop_errors.append(f"{exc.__class__.__name__}: {exc}")

    solid_count = len(shape.Solids)
    volume_mm3 = float(shape.Volume)
    if solid_count == 0 or volume_mm3 <= 0.0:
        bop_errors.append(
            f"Expected at least one closed solid with positive volume "
            f"(solids={solid_count}, volume={volume_mm3:.4f})."
        )

    return {
        "body_name": str(body.Name),
        "valid": shape_valid and not bop_errors and not feature_errors,
        "solid_count": solid_count,
        "shell_count": len(shape.Shells),
        "face_count": len(shape.Faces),
        "edge_count": len(shape.Edges),
        "vertex_count": len(shape.Vertexes),
        "volume_mm3": volume_mm3,
        "bop_errors": bop_errors,
        "feature_errors": feature_errors,
    }

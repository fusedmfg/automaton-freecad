"""Native FreeCAD 1.x / 26.x Assembly workbench RPC handlers.

Pure stdlib + FreeCAD Assembly / JointObject / Part APIs (no third-party deps).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import FreeCAD
import JointObject
import Part
from common import (
    abort_transaction_safely,
    bbox_to_dict,
    collect_state_errors,
    ensure_undo_enabled,
    require_finite,
    require_positive,
    resolve_document,
    vec_to_list,
)

JOINT_TYPE_MAP: dict[str, int] = {
    "Fixed": 0,
    "Revolute": 1,
    "Cylindrical": 2,
    "Slider": 3,
    "Ball": 4,
    "Distance": 5,
    "Parallel": 6,
    "Perpendicular": 7,
    "Angle": 8,
}


def _resolve_assembly(doc: Any, assembly_name: str | None = None) -> Any:
    if assembly_name:
        obj = doc.getObject(str(assembly_name))
        if obj is None or getattr(obj, "TypeId", "") != "Assembly::AssemblyObject":
            raise ValueError(f"Assembly '{assembly_name}' not found in document '{doc.Name}'.")
        return obj
    asms = [o for o in doc.Objects if getattr(o, "TypeId", "") == "Assembly::AssemblyObject"]
    if len(asms) == 1:
        return asms[0]
    if len(asms) > 1:
        names = ", ".join(str(a.Name) for a in asms)
        raise ValueError(
            f"Document '{doc.Name}' has multiple assemblies ({names}); "
            "specify assembly_name explicitly."
        )
    raise ValueError(f"Document '{doc.Name}' has no Assembly::AssemblyObject.")


def _ensure_joint_group(doc: Any, asm: Any) -> Any:
    for obj in getattr(asm, "Group", ()):
        if getattr(obj, "TypeId", "") == "Assembly::JointGroup":
            return obj
    jgrp = doc.addObject("Assembly::JointGroup", "Joints")
    asm.addObject(jgrp)
    return jgrp


def _assembly_components(asm: Any) -> list[Any]:
    skip_types = {
        "Assembly::JointGroup",
        "Assembly::BomGroup",
        "Assembly::ViewGroup",
        "Assembly::SimulationGroup",
        "Assembly::SnapshotGroup",
        "App::Origin",
        "App::Line",
        "App::Plane",
    }
    comps: list[Any] = []
    for obj in getattr(asm, "Group", ()):
        type_id = getattr(obj, "TypeId", "")
        if type_id in skip_types:
            continue
        if type_id == "App::FeaturePython":
            continue
        if hasattr(obj, "Shape") or type_id == "App::Link":
            comps.append(obj)
    return comps


def _resolve_component(asm: Any, comp_name: str) -> Any:
    for comp in _assembly_components(asm):
        if comp.Name == comp_name or comp.Label == comp_name:
            return comp
    raise ValueError(f"Component '{comp_name}' not found in assembly '{asm.Name}'.")


def _component_world_shape(comp: Any) -> Any:
    if getattr(comp, "TypeId", "") == "App::Link":
        linked = comp.LinkedObject
        if linked is None or not hasattr(linked, "Shape") or linked.Shape.isNull():
            return None
        shape = linked.Shape.copy()
        shape.Placement = comp.Placement
        return shape
    shape = getattr(comp, "Shape", None)
    if shape is None or shape.isNull():
        return None
    return shape.copy()


def _parse_placement(
    position_mm: Any | None,
    rotation_deg: Any | None,
) -> Any:
    if position_mm is None:
        pos = FreeCAD.Vector(0.0, 0.0, 0.0)
    else:
        if len(position_mm) != 3:
            raise ValueError("position_mm must contain exactly 3 coordinates [x, y, z].")
        pos = FreeCAD.Vector(
            require_finite(position_mm[0], "position_mm[0]"),
            require_finite(position_mm[1], "position_mm[1]"),
            require_finite(position_mm[2], "position_mm[2]"),
        )
    if rotation_deg is None:
        rot = FreeCAD.Rotation()
    else:
        if len(rotation_deg) != 3:
            raise ValueError("rotation_deg must contain exactly 3 angles [rx, ry, rz].")
        rx = require_finite(rotation_deg[0], "rotation_deg[0]")
        ry = require_finite(rotation_deg[1], "rotation_deg[1]")
        rz = require_finite(rotation_deg[2], "rotation_deg[2]")
        rot = (
            FreeCAD.Rotation(FreeCAD.Vector(1.0, 0.0, 0.0), rx)
            .multiply(FreeCAD.Rotation(FreeCAD.Vector(0.0, 1.0, 0.0), ry))
            .multiply(FreeCAD.Rotation(FreeCAD.Vector(0.0, 0.0, 1.0), rz))
        )
    return FreeCAD.Placement(pos, rot)


def _grounded_names(asm: Any) -> set[str]:
    names: set[str] = set()
    for obj in getattr(asm, "Group", ()):
        if getattr(obj, "TypeId", "") == "Assembly::JointGroup":
            for j in getattr(obj, "Group", ()):
                target = getattr(j, "ObjectToGround", None)
                if target is not None:
                    names.add(str(target.Name))
    return names


def _element_local_placement(comp: Any, element_name: str) -> tuple[Any, str]:
    """Compute local joint coordinate system Placement and FreeCAD subname."""
    clean = element_name.strip() if element_name else ""
    if not clean or clean.lower() == "origin":
        return FreeCAD.Placement(), ""

    is_link = getattr(comp, "TypeId", "") == "App::Link"
    source_obj = comp.LinkedObject if is_link else comp
    tip = getattr(source_obj, "Tip", None)
    subname = f"{tip.Name}.{clean}" if (tip is not None and not is_link) else clean

    shape = getattr(source_obj, "Shape", None)
    if shape is None or shape.isNull():
        raise ValueError(f"Component '{comp.Name}' has no valid shape for element '{clean}'.")

    # Convert world-space element geometry into component-local coordinates.
    inv_plc = source_obj.Placement.inverse() if not is_link else FreeCAD.Placement()

    if clean.startswith("Face"):
        idx = int(clean[4:]) - 1
        if idx < 0 or idx >= len(shape.Faces):
            raise ValueError(f"Face '{clean}' out of range on '{comp.Name}'.")
        face = shape.Faces[idx]
        u0, u1, v0, v1 = face.ParameterRange
        w_normal = face.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
        w_center = face.CenterOfMass
        l_center = inv_plc.multVec(w_center)
        l_normal = inv_plc.Rotation.multVec(w_normal)
        rot = FreeCAD.Rotation(FreeCAD.Vector(0.0, 0.0, 1.0), l_normal)
        return FreeCAD.Placement(l_center, rot), subname

    if clean.startswith("Edge"):
        idx = int(clean[4:]) - 1
        if idx < 0 or idx >= len(shape.Edges):
            raise ValueError(f"Edge '{clean}' out of range on '{comp.Name}'.")
        edge = shape.Edges[idx]
        curve = edge.Curve
        if hasattr(curve, "Center") and hasattr(curve, "Axis"):
            l_center = inv_plc.multVec(curve.Center)
            l_axis = inv_plc.Rotation.multVec(curve.Axis)
        else:
            l_center = inv_plc.multVec(edge.CenterOfMass)
            t_mid = (edge.FirstParameter + edge.LastParameter) / 2.0
            l_axis = inv_plc.Rotation.multVec(edge.tangentAt(t_mid))
        rot = FreeCAD.Rotation(FreeCAD.Vector(0.0, 0.0, 1.0), l_axis)
        return FreeCAD.Placement(l_center, rot), subname

    raise ValueError(
        f"Unsupported element reference '{clean}'. Expected FaceN, EdgeN, or empty/Origin."
    )


def handle_new_assembly(params: dict[str, Any]) -> dict[str, Any]:
    name = str(params.get("name") or "Assembly").strip()
    if not name:
        raise ValueError("Assembly name must not be empty.")
    document_name = params.get("document_name")
    doc = resolve_document(str(document_name) if document_name else None)
    if params.get("name") and doc.getObject(name) is not None:
        raise ValueError(f"Object '{name}' already exists in document '{doc.Name}'.")
    ensure_undo_enabled(doc)

    doc.openTransaction("NewAssembly")
    tx_open = True
    try:
        asm = doc.addObject("Assembly::AssemblyObject", name)
        jgrp = doc.addObject("Assembly::JointGroup", "Joints")
        asm.addObject(jgrp)
        doc.recompute()
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "assembly_name": str(asm.Name),
            "joint_group_name": str(jgrp.Name),
        }
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_add_component(params: dict[str, Any]) -> dict[str, Any]:
    source_object = params.get("source_object")
    file_path = params.get("file_path")
    if bool(source_object) == bool(file_path):
        raise ValueError("Provide exactly one of source_object or file_path.")

    component_name = params.get("component_name")
    use_link = bool(params.get("use_link", False))
    assembly_name = params.get("assembly_name")
    document_name = params.get("document_name")
    plc = _parse_placement(params.get("position_mm"), params.get("rotation_deg"))

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("AddComponent")
    tx_open = True
    try:
        asm = _resolve_assembly(doc, str(assembly_name) if assembly_name else None)
        if source_object:
            src = doc.getObject(str(source_object))
            if src is None:
                raise ValueError(
                    f"Source object '{source_object}' not found in document '{doc.Name}'."
                )
            already_in_asm = src in getattr(asm, "Group", ())
            if use_link or already_in_asm:
                link_name = str(component_name or f"{src.Name}Link")
                comp = doc.addObject("App::Link", link_name)
                comp.LinkedObject = src
                asm.addObject(comp)
            else:
                comp = src
                asm.addObject(comp)
                if component_name:
                    comp.Label = str(component_name)
        else:
            p = Path(str(file_path)).expanduser().resolve()
            if not p.is_file():
                raise ValueError(f"Component file not found: {p}")
            shape = Part.Shape()
            shape.read(str(p))
            if shape.isNull() or float(getattr(shape, "Volume", 0.0)) <= 0.0:
                raise ValueError(f"Imported file contains no valid positive-volume solid: {p}")
            feat_name = str(component_name or p.stem).strip()
            comp = doc.addObject("Part::Feature", feat_name)
            comp.Shape = shape
            asm.addObject(comp)

        comp.Placement = plc
        doc.recompute()

        w_shape = _component_world_shape(comp)
        if w_shape is None:
            raise RuntimeError(f"Component '{comp.Name}' has no valid solid shape.")
        source_label = (
            str(comp.LinkedObject.Label)
            if getattr(comp, "TypeId", "") == "App::Link" and comp.LinkedObject is not None
            else str(comp.Label)
        )
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "assembly_name": str(asm.Name),
            "component_name": str(comp.Name),
            "source_label": source_label,
            "position_mm": vec_to_list(comp.Placement.Base),
            "bounding_box_mm": bbox_to_dict(w_shape.BoundBox),
        }
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_set_component_transform(params: dict[str, Any]) -> dict[str, Any]:
    comp_name = str(params["component_name"])
    assembly_name = params.get("assembly_name")
    document_name = params.get("document_name")
    plc = _parse_placement(params.get("position_mm"), params.get("rotation_deg"))

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("SetComponentTransform")
    tx_open = True
    try:
        asm = _resolve_assembly(doc, str(assembly_name) if assembly_name else None)
        comp = _resolve_component(asm, comp_name)
        comp.Placement = plc
        doc.recompute()
        w_shape = _component_world_shape(comp)
        if w_shape is None:
            raise RuntimeError(f"Component '{comp.Name}' has no valid shape.")
        grounded = str(comp.Name) in _grounded_names(asm)
        source_label = (
            str(comp.LinkedObject.Label)
            if getattr(comp, "TypeId", "") == "App::Link" and comp.LinkedObject is not None
            else str(comp.Label)
        )
        doc.commitTransaction()
        tx_open = False
        return {
            "name": str(comp.Name),
            "label": source_label,
            "type_id": str(getattr(comp, "TypeId", "")),
            "grounded": grounded,
            "position_mm": vec_to_list(comp.Placement.Base),
            "volume_mm3": float(w_shape.Volume),
            "bounding_box_mm": bbox_to_dict(w_shape.BoundBox),
        }
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_ground_component(params: dict[str, Any]) -> dict[str, Any]:
    comp_name = str(params["component_name"])
    assembly_name = params.get("assembly_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("GroundComponent")
    tx_open = True
    try:
        asm = _resolve_assembly(doc, str(assembly_name) if assembly_name else None)
        comp = _resolve_component(asm, comp_name)
        jgrp = _ensure_joint_group(doc, asm)
        gj = jgrp.newObject("App::FeaturePython", f"Ground_{comp.Name}")
        JointObject.GroundedJoint(gj, comp)
        doc.recompute()
        errors = collect_state_errors(gj)
        if errors:
            raise RuntimeError(f"Ground joint failed: {'; '.join(errors)}")
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "assembly_name": str(asm.Name),
            "joint_name": str(gj.Name),
            "component_name": str(comp.Name),
            "grounded": True,
        }
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_add_joint(params: dict[str, Any]) -> dict[str, Any]:
    comp1_name = str(params["component1"])
    comp2_name = str(params["component2"])
    element1 = str(params.get("element1") or "")
    element2 = str(params.get("element2") or "")
    joint_type = str(params.get("joint_type") or "Fixed")
    if joint_type not in JOINT_TYPE_MAP:
        supported = ", ".join(JOINT_TYPE_MAP)
        raise ValueError(f"Unsupported joint_type '{joint_type}'. Expected one of: {supported}.")
    flip = bool(params.get("flip", False))
    distance_mm = require_finite(params.get("distance_mm", 0.0), "distance_mm")
    angle_deg = require_finite(params.get("angle_deg", 0.0), "angle_deg")
    joint_name = str(params.get("joint_name") or f"{joint_type}Joint").strip()
    assembly_name = params.get("assembly_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("AddJoint")
    tx_open = True
    try:
        asm = _resolve_assembly(doc, str(assembly_name) if assembly_name else None)
        comp1 = _resolve_component(asm, comp1_name)
        comp2 = _resolve_component(asm, comp2_name)
        if comp1.Name == comp2.Name:
            raise ValueError("Joint requires two distinct components.")

        plc1, _sub1 = _element_local_placement(comp1, element1)
        plc2, _sub2 = _element_local_placement(comp2, element2)
        if flip:
            plc2 = FreeCAD.Placement(
                plc2.Base,
                plc2.Rotation.multiply(FreeCAD.Rotation(FreeCAD.Vector(1.0, 0.0, 0.0), 180.0)),
            )

        jgrp = _ensure_joint_group(doc, asm)
        j = jgrp.newObject("App::FeaturePython", joint_name)
        JointObject.Joint(j, JOINT_TYPE_MAP[joint_type])
        # FreeCAD 26.3 derives Placement1/2 from findPlacement(ref) * Offset1/2;
        # storing the local JCS in Offset1/2 makes asm.solve() deterministic headless.
        j.Reference1 = (comp1, [""])
        j.Reference2 = (comp2, [""])
        j.Offset1 = plc1
        j.Offset2 = plc2
        if distance_mm != 0.0 and hasattr(j, "Distance"):
            j.Distance = distance_mm
        if angle_deg != 0.0 and hasattr(j, "Angle"):
            j.Angle = angle_deg

        j.Proxy.updateJCSPlacements(j)
        doc.recompute()
        solve_rc = int(asm.solve())
        doc.recompute()

        errors = collect_state_errors(j)
        if solve_rc != 0:
            errors.append(f"Assembly solver returned non-zero status {solve_rc}.")
        if errors:
            raise RuntimeError(f"Joint solve failed and rolled back: {'; '.join(errors)}")

        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "assembly_name": str(asm.Name),
            "joint_name": str(j.Name),
            "joint_type": joint_type,
            "component1": str(comp1.Name),
            "component2": str(comp2.Name),
            "solve_status": solve_rc,
            "component1_position_mm": vec_to_list(comp1.Placement.Base),
            "component2_position_mm": vec_to_list(comp2.Placement.Base),
        }
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_list_components(params: dict[str, Any]) -> list[dict[str, Any]]:
    assembly_name = params.get("assembly_name")
    document_name = params.get("document_name")
    doc = resolve_document(str(document_name) if document_name else None)
    asm = _resolve_assembly(doc, str(assembly_name) if assembly_name else None)
    grounded = _grounded_names(asm)
    out: list[dict[str, Any]] = []
    for comp in _assembly_components(asm):
        w_shape = _component_world_shape(comp)
        if w_shape is None:
            continue
        source_label = (
            str(comp.LinkedObject.Label)
            if getattr(comp, "TypeId", "") == "App::Link" and comp.LinkedObject is not None
            else str(comp.Label)
        )
        out.append(
            {
                "name": str(comp.Name),
                "label": source_label,
                "type_id": str(getattr(comp, "TypeId", "")),
                "grounded": str(comp.Name) in grounded,
                "position_mm": vec_to_list(comp.Placement.Base),
                "volume_mm3": float(w_shape.Volume),
                "bounding_box_mm": bbox_to_dict(w_shape.BoundBox),
            }
        )
    return out


def handle_check_interference(params: dict[str, Any]) -> dict[str, Any]:
    assembly_name = params.get("assembly_name")
    document_name = params.get("document_name")
    tol_mm3 = require_finite(params.get("clearance_tolerance_mm3", 1e-3), "clearance_tolerance_mm3")
    if tol_mm3 < 0.0:
        raise ValueError("clearance_tolerance_mm3 must be non-negative.")

    doc = resolve_document(str(document_name) if document_name else None)
    asm = _resolve_assembly(doc, str(assembly_name) if assembly_name else None)
    items: list[tuple[str, Any]] = []
    for comp in _assembly_components(asm):
        w_shape = _component_world_shape(comp)
        if w_shape is not None:
            items.append((str(comp.Name), w_shape))

    interferences: list[dict[str, Any]] = []
    pair_count = 0
    for i in range(len(items)):
        name_i, shape_i = items[i]
        bb_i = shape_i.BoundBox
        for j in range(i + 1, len(items)):
            name_j, shape_j = items[j]
            pair_count += 1
            if not bb_i.intersect(shape_j.BoundBox):
                continue
            common = shape_i.common(shape_j)
            if common is not None and not common.isNull():
                vol = float(common.Volume)
                if vol > tol_mm3:
                    interferences.append(
                        {
                            "component1": name_i,
                            "component2": name_j,
                            "overlap_volume_mm3": vol,
                            "overlap_bbox_mm": bbox_to_dict(common.BoundBox),
                        }
                    )

    return {
        "document_name": str(doc.Name),
        "assembly_name": str(asm.Name),
        "component_count": len(items),
        "pair_count": pair_count,
        "has_interference": len(interferences) > 0,
        "interferences": interferences,
    }


def handle_extract_bom(params: dict[str, Any]) -> dict[str, Any]:
    assembly_name = params.get("assembly_name")
    document_name = params.get("document_name")
    density_raw = params.get("density_g_cm3")
    density_val = (
        require_positive(density_raw, "density_g_cm3") if density_raw is not None else None
    )

    doc = resolve_document(str(document_name) if document_name else None)
    asm = _resolve_assembly(doc, str(assembly_name) if assembly_name else None)
    comps = _assembly_components(asm)

    grouped: dict[str, dict[str, Any]] = {}
    total = 0
    for comp in comps:
        w_shape = _component_world_shape(comp)
        if w_shape is None:
            continue
        total += 1
        part_name = (
            str(comp.LinkedObject.Label)
            if getattr(comp, "TypeId", "") == "App::Link" and comp.LinkedObject is not None
            else str(comp.Label)
        )
        vol = float(w_shape.Volume)
        bb = w_shape.BoundBox
        size_mm = [
            float(bb.XMax - bb.XMin),
            float(bb.YMax - bb.YMin),
            float(bb.ZMax - bb.ZMin),
        ]
        if part_name not in grouped:
            grouped[part_name] = {
                "part_name": part_name,
                "quantity": 1,
                "unit_volume_mm3": vol,
                "unit_mass_grams": (vol * density_val / 1000.0)
                if density_val is not None
                else None,
                "size_mm": size_mm,
            }
        else:
            grouped[part_name]["quantity"] += 1

    return {
        "document_name": str(doc.Name),
        "assembly_name": str(asm.Name),
        "total_components": total,
        "unique_parts": len(grouped),
        "items": list(grouped.values()),
    }

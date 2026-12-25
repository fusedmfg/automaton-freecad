"""CAD interchange (STEP, BREP, STL, 3MF) export RPC handlers."""

from __future__ import annotations

import contextlib
import math
import os
import re
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

import FreeCAD
import Part
from assembly import _assembly_components, _component_world_shape
from common import (
    abort_transaction_safely,
    bbox_to_dict,
    collect_state_errors,
    ensure_undo_enabled,
    resolve_document,
)

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SANITIZE_RE = re.compile(r"[^A-Za-z0-9_]+")
_MAX_IMPORT_BYTES = 256 * 1024 * 1024
_MAX_3MF_ENTRIES = 256
_MAX_3MF_ENTRY_BYTES = 64 * 1024 * 1024
_MAX_3MF_TOTAL_BYTES = 128 * 1024 * 1024
_MAX_3MF_COMPRESSION_RATIO = 100.0
_THREE_MF_UNIT_TO_MM: dict[str, float] = {
    "micron": 0.001,
    "millimeter": 1.0,
    "centimeter": 10.0,
    "inch": 25.4,
    "foot": 304.8,
    "meter": 1000.0,
}

FORMAT_EXTENSIONS = {
    ".step": "step",
    ".stp": "step",
    ".brep": "brep",
    ".brp": "brep",
    ".stl": "stl",
    ".3mf": "3mf",
}


def _normalize_format(raw: str) -> str:
    fmt = raw.strip().lower().lstrip(".")
    if fmt == "stp":
        return "step"
    if fmt == "brp":
        return "brep"
    return fmt


def _collect_assembly_export_items(asm: Any) -> tuple[list[Any], list[Any]]:
    objects: list[Any] = []
    shapes: list[Any] = []
    for comp in _assembly_components(asm):
        sh = _component_world_shape(comp)
        if sh is not None and not sh.isNull() and float(getattr(sh, "Volume", 0.0)) > 0.0:
            objects.append(comp)
            shapes.append(sh)
    if not shapes:
        raise ValueError(
            f"Assembly '{asm.Name}' has no positive-volume solid components to export."
        )
    return objects, shapes


def _referenced_source_names(asm: Any) -> set[str]:
    names: set[str] = set()
    for comp in _assembly_components(asm):
        names.add(str(comp.Name))
        if getattr(comp, "TypeId", "") == "App::Link":
            linked = getattr(comp, "LinkedObject", None)
            if linked is not None:
                names.add(str(linked.Name))
    return names


def handle_export_model(params: dict[str, Any]) -> dict[str, Any]:
    raw_path = str(params["output_path"]).strip()
    if not raw_path:
        raise ValueError("output_path must not be empty.")
    out_path = Path(raw_path).expanduser().resolve()
    ext = out_path.suffix.lower()
    ext_fmt = FORMAT_EXTENSIONS.get(ext, "")

    fmt_param = params.get("format")
    if fmt_param:
        fmt = _normalize_format(str(fmt_param))
        if ext_fmt and ext_fmt != fmt:
            raise ValueError(
                f"Export format '{fmt}' does not match output_path extension '{ext}' "
                f"(expected format '{ext_fmt}')."
            )
    else:
        fmt = ext_fmt

    if fmt not in ("step", "brep", "stl", "3mf"):
        raise ValueError(
            f"Unsupported export format '{fmt_param or out_path.suffix}'. "
            "Expected step, brep, stl, or 3mf."
        )

    doc = resolve_document(str(params["document_name"]) if params.get("document_name") else None)
    object_name = params.get("object_name")
    is_assembly = False
    assembly_shapes: list[Any] = []
    if object_name:
        target = doc.getObject(str(object_name))
        if target is None:
            raise ValueError(f"Object '{object_name}' not found in document '{doc.Name}'.")
        if getattr(target, "TypeId", "") == "Assembly::AssemblyObject":
            is_assembly = True
            objects, assembly_shapes = _collect_assembly_export_items(target)
        else:
            shape = getattr(target, "Shape", None)
            if shape is None or shape.isNull() or float(getattr(shape, "Volume", 0.0)) <= 0.0:
                raise ValueError(
                    f"Object '{object_name}' has no positive-volume solid shape to export."
                )
            objects = [target]
    else:
        asms = [o for o in doc.Objects if getattr(o, "TypeId", "") == "Assembly::AssemblyObject"]
        bodies = [
            obj
            for obj in doc.Objects
            if getattr(obj, "TypeId", "") == "PartDesign::Body"
            and getattr(obj, "Shape", None) is not None
            and not obj.Shape.isNull()
            and float(getattr(obj.Shape, "Volume", 0.0)) > 0.0
        ]
        if len(asms) == 1:
            ref_names = _referenced_source_names(asms[0])
            loose_bodies = [b for b in bodies if str(b.Name) not in ref_names]
            if not loose_bodies:
                is_assembly = True
                objects, assembly_shapes = _collect_assembly_export_items(asms[0])
            else:
                objects = bodies
        else:
            objects = bodies
        if not objects and not is_assembly:
            objects = [
                obj
                for obj in doc.Objects
                if getattr(obj, "Shape", None) is not None
                and not obj.Shape.isNull()
                and float(getattr(obj.Shape, "Volume", 0.0)) > 0.0
            ]
    if not objects:
        raise ValueError(f"Document '{doc.Name}' has no solid objects to export.")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".automaton_export_",
        suffix=out_path.suffix or f".{fmt}",
        dir=str(out_path.parent),
    )
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        if tmp_path.exists():
            tmp_path.unlink()

        if is_assembly:
            compound = (
                assembly_shapes[0]
                if len(assembly_shapes) == 1
                else Part.makeCompound(assembly_shapes)
            )
            if fmt == "step":
                compound.exportStep(str(tmp_path))
            elif fmt == "brep":
                compound.exportBrep(str(tmp_path))
            elif fmt in ("stl", "3mf"):
                import Mesh

                # Use a transient document so the caller's live document/undo stack is untouched.
                prev_doc_name = str(doc.Name)
                tmp_doc = FreeCAD.newDocument("_AutomatonExportTmp")
                try:
                    temp_objs: list[Any] = []
                    for idx, sh in enumerate(assembly_shapes):
                        tmp_feat = tmp_doc.addObject("Part::Feature", f"ExportPart_{idx}")
                        tmp_feat.Shape = sh
                        temp_objs.append(tmp_feat)
                    Mesh.export(temp_objs, str(tmp_path))
                finally:
                    FreeCAD.closeDocument(tmp_doc.Name)
                    with contextlib.suppress(NameError):
                        FreeCAD.setActiveDocument(prev_doc_name)
        elif fmt == "step":
            Part.export(objects, str(tmp_path))
        elif fmt == "brep":
            compound = Part.makeCompound([obj.Shape for obj in objects])
            compound.exportBrep(str(tmp_path))
        elif fmt in ("stl", "3mf"):
            import Mesh

            Mesh.export(objects, str(tmp_path))

        if not tmp_path.is_file():
            raise RuntimeError(f"Export did not create output file: {out_path}")
        size_bytes = tmp_path.stat().st_size
        if size_bytes <= 0:
            raise RuntimeError(f"Export created an empty file (0 bytes): {out_path}")
        if fmt == "stl" and size_bytes <= 84:
            raise RuntimeError(f"Export created an empty STL file ({size_bytes} bytes): {out_path}")
        os.replace(tmp_path, out_path)
    except Exception:
        with contextlib.suppress(OSError):
            if tmp_path.exists():
                tmp_path.unlink()
        raise

    return {
        "document_name": str(doc.Name),
        "object_names": [str(obj.Name) for obj in objects],
        "format": fmt,
        "output_path": str(out_path),
        "size_bytes": int(size_bytes),
    }


def _require_import_str(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string (got {type(value).__name__}).")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{name} must not be empty.")
    return cleaned


def _require_strict_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool (got {type(value).__name__}).")
    return value


def _require_strict_positive(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{name} must be a positive finite number (got {type(value).__name__}).")
    result = float(value)
    if not math.isfinite(result) or result <= 0.0:
        raise ValueError(f"{name} must be a positive finite number (got {result}).")
    return result


def _validate_bbox_finite(bb: Any, label: str) -> tuple[dict[str, float], list[float]]:
    bbox = bbox_to_dict(bb)
    for k, v in bbox.items():
        if not math.isfinite(v):
            raise RuntimeError(f"Imported {label} has non-finite bounding box {k}={v}.")
    size = [
        float(bb.XLength),
        float(bb.YLength),
        float(bb.ZLength),
    ]
    if not all(math.isfinite(s) for s in size):
        raise RuntimeError(f"Imported {label} has non-finite bounding box dimensions.")
    if max(size) <= 0.0:
        raise RuntimeError(f"Imported {label} has degenerate zero-size bounding box.")
    return bbox, size


def _allocate_import_name(doc: Any, stem: str) -> str:
    cleaned = _SANITIZE_RE.sub("_", stem).strip("_")
    base = f"Import_{cleaned}" if cleaned else "Import_Model"
    if doc.getObject(base) is None:
        return base
    idx = 1
    while doc.getObject(f"{base}_{idx}") is not None:
        idx += 1
    return f"{base}_{idx}"


def _allocate_helper_name(doc: Any, target_name: str) -> str:
    candidate = f"{target_name}_Shape"
    if doc.getObject(candidate) is None:
        return candidate
    idx = 1
    while doc.getObject(f"{candidate}_{idx}") is not None:
        idx += 1
    return f"{candidate}_{idx}"


def _snapshot_errors(doc: Any) -> dict[str, list[str]]:
    return {str(obj.Name): collect_state_errors(obj) for obj in doc.Objects}


def _assert_no_new_errors(
    doc: Any,
    preexisting: dict[str, list[str]],
    extra_objs: list[Any],
) -> None:
    errors: list[str] = []
    seen: set[str] = set()
    for obj in list(extra_objs) + list(doc.Objects):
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
        raise RuntimeError(f"Import recompute verification failed and rolled back: {joined}")


def _add_shape_object(
    doc: Any,
    shape: Any,
    target_name: str,
    *,
    wrap_body: bool,
    solid_count: int,
) -> tuple[Any, list[Any]]:
    created: list[Any] = []
    if wrap_body:
        helper_name = _allocate_helper_name(doc, target_name)
        helper = doc.addObject("Part::Feature", helper_name)
        helper.Shape = shape
        if hasattr(helper, "Visibility"):
            helper.Visibility = False
        created.append(helper)

        body = doc.addObject("PartDesign::Body", target_name)
        if str(body.Name) != target_name:
            raise ValueError(
                f"FreeCAD renamed imported body '{target_name}' to '{body.Name}'. "
                "Use a unique ASCII identifier."
            )
        if solid_count > 1 and hasattr(body, "AllowCompound"):
            body.AllowCompound = True
        body.BaseFeature = helper
        created.append(body)
        return body, created

    feat = doc.addObject("Part::Feature", target_name)
    if str(feat.Name) != target_name:
        raise ValueError(
            f"FreeCAD renamed imported object '{target_name}' to '{feat.Name}'. "
            "Use a unique ASCII identifier."
        )
    feat.Shape = shape
    created.append(feat)
    return feat, created


def _validate_3mf_archive(in_path: Path) -> float:
    """Validate a 3MF ZIP archive against bombs/DTD entities and return scale factor to mm."""
    unit_scale = 1.0
    try:
        with zipfile.ZipFile(in_path, "r") as zf:
            infos = zf.infolist()
            if not infos:
                raise ValueError(f"3MF archive is empty: {in_path}")
            if len(infos) > _MAX_3MF_ENTRIES:
                raise ValueError(
                    f"3MF archive exceeds maximum entry count ({len(infos)} > {_MAX_3MF_ENTRIES})."
                )
            total_uncompressed = 0
            found_model = False
            for info in infos:
                entry_name = info.filename
                if (
                    entry_name.startswith(("/", "\\"))
                    or (len(entry_name) >= 2 and entry_name[1] == ":")
                    or ".." in PurePosixPath(entry_name.replace("\\", "/")).parts
                ):
                    raise ValueError(f"3MF archive contains unsafe path entry: '{entry_name}'.")
                file_size = int(info.file_size)
                compress_size = int(info.compress_size)
                if file_size > _MAX_3MF_ENTRY_BYTES:
                    raise ValueError(
                        f"3MF entry '{entry_name}' exceeds max uncompressed size "
                        f"({file_size} > {_MAX_3MF_ENTRY_BYTES} bytes)."
                    )
                total_uncompressed += file_size
                if total_uncompressed > _MAX_3MF_TOTAL_BYTES:
                    raise ValueError(
                        f"3MF archive exceeds max total uncompressed size "
                        f"({total_uncompressed} > {_MAX_3MF_TOTAL_BYTES} bytes)."
                    )
                if file_size >= 4096 and (
                    compress_size <= 0 or file_size / compress_size > _MAX_3MF_COMPRESSION_RATIO
                ):
                    raise ValueError(
                        f"3MF entry '{entry_name}' exceeds max compression ratio "
                        f"({_MAX_3MF_COMPRESSION_RATIO:.0f}x)."
                    )

                lower_name = entry_name.lower()
                if lower_name.endswith((".model", ".xml", ".rels")):
                    raw = zf.read(info)
                    raw_lower = raw.lower()
                    if b"<!doctype" in raw_lower or b"<!entity" in raw_lower:
                        raise ValueError(
                            f"3MF entry '{entry_name}' contains disallowed XML DTD/ENTITY "
                            "declaration."
                        )
                    if lower_name.endswith(".model") and not found_model:
                        found_model = True
                        try:
                            root = ET.fromstring(raw)
                        except ET.ParseError as xml_exc:
                            raise ValueError(
                                f"3MF model XML in '{entry_name}' failed to parse: {xml_exc}"
                            ) from xml_exc
                        raw_unit = str(root.attrib.get("unit", "millimeter")).strip().lower()
                        scale = _THREE_MF_UNIT_TO_MM.get(raw_unit)
                        if scale is None:
                            supported = ", ".join(sorted(_THREE_MF_UNIT_TO_MM))
                            raise ValueError(
                                f"Unsupported 3MF model unit '{raw_unit}'. Expected: {supported}."
                            )
                        unit_scale = scale
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Invalid 3MF archive '{in_path}': {exc}") from exc
    return unit_scale


def handle_import_model(params: dict[str, Any]) -> dict[str, Any]:
    raw_path = _require_import_str(params.get("file_path"), "file_path")
    in_path = Path(raw_path).expanduser().resolve()
    ext = in_path.suffix.lower()
    ext_fmt = FORMAT_EXTENSIONS.get(ext, "")
    if not ext_fmt:
        allowed = ", ".join(sorted(FORMAT_EXTENSIONS))
        raise ValueError(
            f"Unsupported import file extension '{ext or '(none)'}'. Allowed: {allowed}."
        )

    fmt_param = params.get("format")
    if fmt_param is not None:
        fmt = _normalize_format(_require_import_str(fmt_param, "format"))
        if fmt not in ("step", "brep", "stl", "3mf"):
            raise ValueError(
                f"Unsupported import format '{fmt_param}'. Expected step, brep, stl, or 3mf."
            )
        if fmt != ext_fmt:
            raise ValueError(
                f"Import format '{fmt}' does not match file_path extension '{ext}' "
                f"(expected format '{ext_fmt}')."
            )
    else:
        fmt = ext_fmt

    if not in_path.exists():
        raise ValueError(f"Import file not found: {in_path}")
    if not in_path.is_file():
        raise ValueError(f"Import path is not a regular file: {in_path}")
    size_bytes = int(in_path.stat().st_size)
    if size_bytes <= 0:
        raise ValueError(f"Import file is empty (0 bytes): {in_path}")
    if size_bytes > _MAX_IMPORT_BYTES:
        raise ValueError(
            f"Import file exceeds maximum size limit ({size_bytes} > {_MAX_IMPORT_BYTES} bytes)."
        )

    convert_mesh_to_solid = _require_strict_bool(
        params.get("convert_mesh_to_solid", False),
        "convert_mesh_to_solid",
    )
    mesh_tolerance_mm = _require_strict_positive(
        params.get("mesh_tolerance_mm", 0.1),
        "mesh_tolerance_mm",
    )
    raw_as_body = params.get("as_body")
    as_body: bool | None = None
    if raw_as_body is not None:
        as_body = _require_strict_bool(raw_as_body, "as_body")

    is_mesh_fmt = fmt in ("stl", "3mf")
    if not is_mesh_fmt and convert_mesh_to_solid:
        raise ValueError(
            f"convert_mesh_to_solid=True is only valid for mesh formats (stl, 3mf), not '{fmt}'."
        )
    if is_mesh_fmt and not convert_mesh_to_solid and as_body is True:
        raise ValueError(
            "as_body=True for mesh formats (stl, 3mf) requires convert_mesh_to_solid=True."
        )

    wrap_body = (as_body is not False) if (not is_mesh_fmt or convert_mesh_to_solid) else False

    doc_param = params.get("document_name")
    doc = resolve_document(
        _require_import_str(doc_param, "document_name") if doc_param is not None else None
    )
    ensure_undo_enabled(doc)
    if getattr(doc, "RecomputesFrozen", False):
        raise RuntimeError(
            f"Document '{doc.Name}' has RecomputesFrozen=True; cannot verify import."
        )

    raw_obj_name = params.get("object_name")
    if raw_obj_name is not None:
        target_name = _require_import_str(raw_obj_name, "object_name")
        if not _IDENT_RE.match(target_name):
            raise ValueError(
                f"Invalid object_name '{raw_obj_name}'. Must match ^[A-Za-z_][A-Za-z0-9_]*$."
            )
        if doc.getObject(target_name) is not None:
            raise ValueError(f"Object '{target_name}' already exists in document '{doc.Name}'.")
    else:
        target_name = _allocate_import_name(doc, in_path.stem)

    if not is_mesh_fmt:
        shape = Part.read(str(in_path))
        if shape is None or shape.isNull():
            raise RuntimeError(f"Failed to read valid B-rep geometry from '{in_path}'.")
        if not bool(shape.isValid()):
            raise RuntimeError(f"Imported '{fmt}' shape from '{in_path}' failed B-rep validation.")
        solids = list(getattr(shape, "Solids", ()))
        faces = list(getattr(shape, "Faces", ()))
        if not solids and not faces:
            raise RuntimeError(f"Imported '{fmt}' file '{in_path}' contains no faces or solids.")
        vol = float(getattr(shape, "Volume", 0.0))
        area = float(getattr(shape, "Area", 0.0))
        if not math.isfinite(vol) or not math.isfinite(area):
            raise RuntimeError(
                f"Imported '{fmt}' shape has non-finite metrics (volume={vol}, area={area})."
            )
        if wrap_body:
            if not solids:
                raise ValueError(
                    f"Imported '{fmt}' file contains no solid bodies for a PartDesign::Body. "
                    "Pass as_body=False to import surface/shell geometry."
                )
            inverted = [i for i, s in enumerate(solids) if float(getattr(s, "Volume", 0.0)) <= 0.0]
            if inverted:
                raise ValueError(
                    f"Imported '{fmt}' file contains inverted or zero-volume solid(s) "
                    f"(indices: {inverted})."
                )
            solid_face_count = sum(len(getattr(s, "Faces", ())) for s in solids)
            if len(faces) != solid_face_count:
                raise ValueError(
                    f"Imported '{fmt}' file mixes solid and free surface/shell geometry "
                    f"({len(faces)} total faces vs {solid_face_count} solid faces). "
                    "Pass as_body=False to retain all geometry."
                )
            shape_to_store = (
                solids[0].copy()
                if len(solids) == 1
                else Part.makeCompound([s.copy() for s in solids])
            )
        else:
            if solids and any(float(getattr(s, "Volume", 0.0)) < 0.0 for s in solids):
                raise ValueError(
                    f"Imported '{fmt}' file contains inverted (negative-volume) solid(s)."
                )
            shape_to_store = shape
        bbox, size_mm = _validate_bbox_finite(shape_to_store.BoundBox, fmt)

        preexisting = _snapshot_errors(doc)
        doc.openTransaction("ImportModel")
        tx_open = True
        try:
            obj, created_objs = _add_shape_object(
                doc,
                shape_to_store,
                target_name,
                wrap_body=wrap_body,
                solid_count=len(solids),
            )
            doc.recompute()
            _assert_no_new_errors(doc, preexisting, created_objs)
            out_shape = getattr(obj, "Shape", None)
            if out_shape is None or out_shape.isNull() or not bool(out_shape.isValid()):
                raise RuntimeError(f"Imported object '{obj.Name}' has an invalid shape.")
            if wrap_body and getattr(obj, "Tip", None) is None:
                raise RuntimeError(f"Imported body '{obj.Name}' has no Tip feature.")
            out_vol = float(getattr(out_shape, "Volume", 0.0))
            out_area = float(getattr(out_shape, "Area", 0.0))
            if not math.isfinite(out_vol) or not math.isfinite(out_area):
                raise RuntimeError(
                    f"Imported object '{obj.Name}' has non-finite metrics "
                    f"(volume={out_vol}, area={out_area})."
                )
            if wrap_body and out_vol <= 0.0:
                raise RuntimeError(
                    f"Imported body '{obj.Name}' produced non-positive volume ({out_vol})."
                )
            bbox, size_mm = _validate_bbox_finite(out_shape.BoundBox, str(obj.Name))
            doc.commitTransaction()
            tx_open = False
            return {
                "document_name": str(doc.Name),
                "object_name": str(obj.Name),
                "object_type": str(obj.TypeId),
                "format": fmt,
                "file_path": str(in_path),
                "size_bytes": size_bytes,
                "valid": True,
                "solid_count": len(getattr(out_shape, "Solids", ())),
                "face_count": len(getattr(out_shape, "Faces", ())),
                "facet_count": None,
                "point_count": None,
                "is_watertight": None,
                "volume_mm3": out_vol,
                "surface_area_mm2": out_area,
                "bounding_box_mm": bbox,
                "size_mm": size_mm,
            }
        except Exception as exc:
            if tx_open:
                abort_transaction_safely(doc, cause=exc)
            raise

    # Mesh import path (STL / 3MF).
    unit_scale = _validate_3mf_archive(in_path) if fmt == "3mf" else 1.0

    import Mesh

    mesh = Mesh.Mesh(str(in_path))
    if unit_scale != 1.0:
        scale_mat = FreeCAD.Matrix()
        scale_mat.scale(unit_scale, unit_scale, unit_scale)
        mesh.transform(scale_mat)
    facet_count = int(getattr(mesh, "CountFacets", 0))
    point_count = int(getattr(mesh, "CountPoints", 0))
    if facet_count <= 0 or point_count <= 0:
        raise RuntimeError(
            f"Imported '{fmt}' mesh from '{in_path}' is empty "
            f"(facets={facet_count}, points={point_count})."
        )
    mesh_bbox, mesh_size = _validate_bbox_finite(mesh.BoundBox, fmt)
    is_watertight = bool(mesh.isSolid())
    mesh_area = float(getattr(mesh, "Area", 0.0))
    if not math.isfinite(mesh_area) or mesh_area <= 0.0:
        raise RuntimeError(f"Imported mesh has invalid surface area: {mesh_area}.")

    if not convert_mesh_to_solid:
        # Note: FreeCAD Mesh.Volume is unsigned on closed meshes.
        raw_vol = float(getattr(mesh, "Volume", 0.0)) if is_watertight else 0.0
        if is_watertight and not math.isfinite(raw_vol):
            raise RuntimeError(f"Imported watertight mesh has non-finite volume ({raw_vol}).")
        mesh_vol = raw_vol if is_watertight else 0.0

        preexisting = _snapshot_errors(doc)
        doc.openTransaction("ImportModel")
        tx_open = True
        try:
            feat = doc.addObject("Mesh::Feature", target_name)
            if str(feat.Name) != target_name:
                raise ValueError(
                    f"FreeCAD renamed mesh '{target_name}' to '{feat.Name}'. "
                    "Use a unique ASCII identifier."
                )
            feat.Mesh = mesh
            doc.recompute()
            _assert_no_new_errors(doc, preexisting, [feat])
            if int(feat.Mesh.CountFacets) != facet_count:
                raise RuntimeError(
                    "Imported mesh facet count mismatch "
                    f"({feat.Mesh.CountFacets} != {facet_count})."
                )
            doc.commitTransaction()
            tx_open = False
            return {
                "document_name": str(doc.Name),
                "object_name": str(feat.Name),
                "object_type": str(feat.TypeId),
                "format": fmt,
                "file_path": str(in_path),
                "size_bytes": size_bytes,
                "valid": True,
                "solid_count": 0,
                "face_count": 0,
                "facet_count": facet_count,
                "point_count": point_count,
                "is_watertight": is_watertight,
                "volume_mm3": mesh_vol,
                "surface_area_mm2": mesh_area,
                "bounding_box_mm": mesh_bbox,
                "size_mm": mesh_size,
            }
        except Exception as exc:
            if tx_open:
                abort_transaction_safely(doc, cause=exc)
            raise

    # Convert watertight mesh to B-rep solid(s).
    if not is_watertight:
        raise ValueError(
            f"Cannot convert non-watertight mesh '{in_path}' to solid "
            "(close holes or import with convert_mesh_to_solid=False)."
        )
    if hasattr(mesh, "hasNonUniformOrientedFacets") and bool(mesh.hasNonUniformOrientedFacets()):
        raise ValueError(
            f"Cannot convert mesh '{in_path}' to solid: mesh has inconsistent facet "
            "orientations (repair normals or import with convert_mesh_to_solid=False)."
        )
    mesh_vol = float(getattr(mesh, "Volume", 0.0))
    shell_shape = Part.Shape()
    shell_shape.makeShapeFromMesh(mesh.Topology, mesh_tolerance_mm)
    shells = list(getattr(shell_shape, "Shells", ()))
    if not shells:
        raise RuntimeError(f"Failed to extract closed shell(s) from mesh '{in_path}'.")
    converted_solids: list[Any] = []
    for sh in shells:
        cand = Part.makeSolid(sh)
        if cand is None or cand.isNull() or not bool(cand.isValid()):
            raise RuntimeError(f"Failed to convert mesh '{in_path}' into a valid solid.")
        converted_solids.append(cand)
    solid = (
        converted_solids[0] if len(converted_solids) == 1 else Part.makeCompound(converted_solids)
    )
    if solid is None or solid.isNull() or not bool(solid.isValid()):
        raise RuntimeError(f"Failed to convert mesh '{in_path}' into a valid solid.")
    solids = list(getattr(solid, "Solids", ()))
    solid_vol = float(getattr(solid, "Volume", 0.0))
    if not solids or not math.isfinite(solid_vol) or solid_vol <= 0.0:
        raise RuntimeError(f"Converted solid from '{in_path}' has invalid volume ({solid_vol}).")
    if math.isfinite(mesh_vol) and mesh_vol > 0.0 and abs(solid_vol - mesh_vol) / mesh_vol > 0.05:
        raise RuntimeError(
            f"Converted solid volume ({solid_vol:.4f}) drifted >5% from source mesh "
            f"volume ({mesh_vol:.4f}); try a smaller mesh_tolerance_mm."
        )

    preexisting = _snapshot_errors(doc)
    doc.openTransaction("ImportModel")
    tx_open = True
    try:
        obj, created_objs = _add_shape_object(
            doc,
            solid,
            target_name,
            wrap_body=wrap_body,
            solid_count=len(solids),
        )
        doc.recompute()
        _assert_no_new_errors(doc, preexisting, created_objs)
        out_shape = getattr(obj, "Shape", None)
        if out_shape is None or out_shape.isNull() or not bool(out_shape.isValid()):
            raise RuntimeError(f"Converted object '{obj.Name}' has an invalid shape.")
        if wrap_body and getattr(obj, "Tip", None) is None:
            raise RuntimeError(f"Converted body '{obj.Name}' has no Tip feature.")
        out_vol = float(getattr(out_shape, "Volume", 0.0))
        out_area = float(getattr(out_shape, "Area", 0.0))
        if not math.isfinite(out_vol) or not math.isfinite(out_area) or out_vol <= 0.0:
            raise RuntimeError(
                f"Converted object '{obj.Name}' has invalid metrics "
                f"(volume={out_vol}, area={out_area})."
            )
        bbox, size_mm = _validate_bbox_finite(out_shape.BoundBox, str(obj.Name))
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "object_name": str(obj.Name),
            "object_type": str(obj.TypeId),
            "format": fmt,
            "file_path": str(in_path),
            "size_bytes": size_bytes,
            "valid": True,
            "solid_count": len(getattr(out_shape, "Solids", ())),
            "face_count": len(getattr(out_shape, "Faces", ())),
            "facet_count": facet_count,
            "point_count": point_count,
            "is_watertight": True,
            "volume_mm3": out_vol,
            "surface_area_mm2": out_area,
            "bounding_box_mm": bbox,
            "size_mm": size_mm,
        }
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
        raise

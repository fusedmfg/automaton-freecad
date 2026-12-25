"""CAD interchange (STEP, BREP, STL, 3MF) export RPC handlers."""

from __future__ import annotations

import contextlib
import os
import tempfile
from pathlib import Path
from typing import Any

import FreeCAD
import Part
from assembly import _assembly_components, _component_world_shape
from common import resolve_document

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

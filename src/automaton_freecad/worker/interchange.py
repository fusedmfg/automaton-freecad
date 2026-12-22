"""CAD interchange (STEP, BREP, STL, 3MF) export RPC handlers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import Part
from common import resolve_document

FORMAT_EXTENSIONS = {
    ".step": "step",
    ".stp": "step",
    ".brep": "brep",
    ".brp": "brep",
    ".stl": "stl",
    ".3mf": "3mf",
}


def handle_export_model(params: dict[str, Any]) -> dict[str, Any]:
    raw_path = str(params["output_path"]).strip()
    if not raw_path:
        raise ValueError("output_path must not be empty.")
    out_path = Path(raw_path).expanduser().resolve()
    fmt_param = params.get("format")
    if fmt_param:
        fmt = str(fmt_param).lower().lstrip(".")
        if fmt == "stp":
            fmt = "step"
    else:
        ext = out_path.suffix.lower()
        fmt = FORMAT_EXTENSIONS.get(ext, "")
    if fmt not in ("step", "brep", "stl", "3mf"):
        raise ValueError(
            f"Unsupported export format '{fmt_param or out_path.suffix}'. "
            "Expected step, brep, stl, or 3mf."
        )

    doc = resolve_document(str(params["document_name"]) if params.get("document_name") else None)
    object_name = params.get("object_name")
    if object_name:
        target = doc.getObject(str(object_name))
        if target is None:
            raise ValueError(f"Object '{object_name}' not found in document '{doc.Name}'.")
        objects = [target]
    else:
        objects = [obj for obj in doc.Objects if getattr(obj, "TypeId", "") == "PartDesign::Body"]
        if not objects:
            objects = [
                obj
                for obj in doc.Objects
                if hasattr(obj, "Shape") and not obj.Shape.isNull() and obj.Shape.Volume > 0.0
            ]
    if not objects:
        raise ValueError(f"Document '{doc.Name}' has no solid objects to export.")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "step":
        Part.export(objects, str(out_path))
    elif fmt == "brep":
        compound = Part.makeCompound([obj.Shape for obj in objects])
        compound.exportBrep(str(out_path))
    elif fmt in ("stl", "3mf"):
        import Mesh

        Mesh.export(objects, str(out_path))

    if not out_path.is_file():
        raise RuntimeError(f"Export did not create output file: {out_path}")
    size_bytes = out_path.stat().st_size
    if size_bytes <= 0:
        raise RuntimeError(f"Export created an empty file (0 bytes): {out_path}")

    return {
        "document_name": str(doc.Name),
        "object_names": [str(obj.Name) for obj in objects],
        "format": fmt,
        "output_path": str(out_path),
        "size_bytes": int(size_bytes),
    }

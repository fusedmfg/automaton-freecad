"""Pure-stdlib + FreeCAD headless worker communicating over authenticated loopback TCP.

Executed directly by ``FreeCADCmd`` so it intentionally avoids all third-party
dependencies (no pydantic, no mcp) and runs inside FreeCAD's bundled Python runtime.
"""

from __future__ import annotations

import contextlib
import json
import os
import socket
import sys
import traceback
from pathlib import Path
from typing import Any

import FreeCAD
import Part
import Sketcher

PLANE_ROLES = {
    "TopXY": "XY_Plane",
    "FrontXZ": "XZ_Plane",
    "RightYZ": "YZ_Plane",
}

FORMAT_EXTENSIONS = {
    ".step": "step",
    ".stp": "step",
    ".brep": "brep",
    ".brp": "brep",
    ".stl": "stl",
}

PROBE_WORKBENCHES = (
    "Part",
    "PartDesign",
    "Sketcher",
    "Assembly",
    "TechDraw",
    "Mesh",
    "MeshPart",
    "SheetMetalCmd",
)


def _send_json(sock: socket.socket, payload: dict[str, Any]) -> None:
    encoded = (json.dumps(payload) + "\n").encode("utf-8")
    sock.sendall(encoded)


def _probe_workbenches() -> dict[str, bool]:
    availability: dict[str, bool] = {}
    for name in PROBE_WORKBENCHES:
        try:
            __import__(name)
            availability[name] = True
        except Exception:
            availability[name] = False
    return availability


def _resolve_document(document_name: str | None) -> Any:
    if document_name:
        doc = FreeCAD.getDocument(document_name)
        if doc is None:
            raise ValueError(f"Document '{document_name}' is not open.")
        return doc
    doc = FreeCAD.ActiveDocument
    if doc is None:
        raise ValueError("No active document. Call cad_new_document first.")
    return doc


def _find_origin_plane(body: Any, plane: str) -> Any:
    role = PLANE_ROLES.get(plane)
    if role is None:
        supported = ", ".join(sorted(PLANE_ROLES))
        raise ValueError(f"Unsupported plane '{plane}'. Expected one of: {supported}.")
    for feat in body.Origin.OriginFeatures:
        if getattr(feat, "Role", None) == role:
            return feat
    raise RuntimeError(f"Origin plane '{role}' not found on body '{body.Name}'.")


def _attach_sketch_to_plane(sketch: Any, plane_obj: Any) -> None:
    # FreeCAD 1.0+ / 26.x uses AttachmentSupport; older builds used Support.
    if hasattr(sketch, "AttachmentSupport"):
        sketch.AttachmentSupport = [(plane_obj, "")]
    elif hasattr(sketch, "Support"):
        sketch.Support = [(plane_obj, "")]
    else:
        raise RuntimeError("Sketch object exposes neither AttachmentSupport nor Support.")
    sketch.MapMode = "FlatFace"


def _verify_feature(doc: Any, body: Any, feature: Any) -> dict[str, Any]:
    errors: list[str] = []
    for obj in (feature, body):
        state = list(getattr(obj, "State", ()))
        if "Invalid" in state or "Error" in state:
            status = ""
            if hasattr(obj, "getStatusString"):
                try:
                    status = str(obj.getStatusString())
                except Exception:
                    status = ""
            detail = f"{obj.Name}: {status}" if status else f"{obj.Name}: state={state}"
            errors.append(detail)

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
        bb = shape.BoundBox
        bbox = {
            "x_min": float(bb.XMin),
            "y_min": float(bb.YMin),
            "z_min": float(bb.ZMin),
            "x_max": float(bb.XMax),
            "y_max": float(bb.YMax),
            "z_max": float(bb.ZMax),
        }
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


def _list_documents() -> list[dict[str, Any]]:
    active = FreeCAD.ActiveDocument
    active_name = active.Name if active is not None else None
    docs: list[dict[str, Any]] = []
    for name, doc in FreeCAD.listDocuments().items():
        docs.append(
            {
                "name": str(name),
                "label": str(doc.Label),
                "object_count": len(doc.Objects),
                "active": name == active_name,
            }
        )
    return docs


def _handle_get_status(_params: dict[str, Any]) -> dict[str, Any]:
    return {
        "freecad_version": ".".join(FreeCAD.Version()[:4]),
        "worker_python_version": sys.version,
        "workbenches": _probe_workbenches(),
        "documents": _list_documents(),
    }


def _handle_new_document(params: dict[str, Any]) -> dict[str, Any]:
    name = str(params.get("name") or "Model").strip()
    if not name:
        raise ValueError("Document name must not be empty.")
    doc = FreeCAD.newDocument(name)
    FreeCAD.setActiveDocument(doc.Name)
    return {
        "name": str(doc.Name),
        "label": str(doc.Label),
        "object_count": len(doc.Objects),
        "active": True,
    }


def _handle_close_document(params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    doc = _resolve_document(str(name) if name is not None else None)
    closed_name = str(doc.Name)
    FreeCAD.closeDocument(closed_name)
    return {"closed": closed_name}


def _handle_extrude_box(params: dict[str, Any]) -> dict[str, Any]:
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
    if plane not in PLANE_ROLES:
        supported = ", ".join(sorted(PLANE_ROLES))
        raise ValueError(f"Unsupported plane '{plane}'. Expected one of: {supported}.")

    doc = _resolve_document(str(document_name) if document_name else None)
    if getattr(doc, "UndoMode", 0) != 1:
        doc.UndoMode = 1

    ox, oy, oz = float(origin[0]), float(origin[1]), float(origin[2])

    doc.openTransaction("ExtrudeBox")
    try:
        body = doc.addObject("PartDesign::Body", str(body_name))
        plane_obj = _find_origin_plane(body, plane)

        sketch = body.newObject("Sketcher::SketchObject", "Sketch")
        _attach_sketch_to_plane(sketch, plane_obj)

        # Sketch coords live in the plane's local XY frame; offset Z via AttachmentOffset.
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
        if oz != 0.0:
            sketch.AttachmentOffset = FreeCAD.Placement(
                FreeCAD.Vector(0.0, 0.0, oz),
                FreeCAD.Rotation(FreeCAD.Vector(0.0, 0.0, 1.0), 0.0),
            )

        pad = body.newObject("PartDesign::Pad", "Pad")
        pad.Profile = sketch
        pad.Length = height_mm

        doc.recompute()
        verification = _verify_feature(doc, body, pad)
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


def _handle_export_model(params: dict[str, Any]) -> dict[str, Any]:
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
    if fmt not in ("step", "brep", "stl"):
        raise ValueError(
            f"Unsupported export format '{fmt_param or out_path.suffix}'. "
            "Expected step, brep, or stl."
        )

    doc = _resolve_document(str(params["document_name"]) if params.get("document_name") else None)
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
    elif fmt == "stl":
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


HANDLERS = {
    "ping": lambda _params: {"pong": True},
    "get_status": _handle_get_status,
    "new_document": _handle_new_document,
    "list_documents": lambda _params: _list_documents(),
    "close_document": _handle_close_document,
    "extrude_box": _handle_extrude_box,
    "export_model": _handle_export_model,
}


def main() -> None:
    host = os.environ["AUTOMATON_FREECAD_HOST"]
    port = int(os.environ["AUTOMATON_FREECAD_PORT"])
    token = os.environ["AUTOMATON_FREECAD_TOKEN"]

    sock = socket.create_connection((host, port), timeout=15.0)
    rfile = sock.makefile("r", encoding="utf-8", newline="\n")

    try:
        _send_json(
            sock,
            {
                "type": "hello",
                "token": token,
                "freecad_version": ".".join(FreeCAD.Version()[:4]),
                "python_version": sys.version,
                "workbenches": _probe_workbenches(),
            },
        )

        for line in rfile:
            line = line.strip()
            if not line:
                continue
            req = json.loads(line)
            req_id = req.get("id")
            method = req.get("method")
            params = req.get("params") or {}
            if method == "shutdown":
                _send_json(sock, {"id": req_id, "result": {"bye": True}})
                break
            handler = HANDLERS.get(method)
            if handler is None:
                _send_json(
                    sock,
                    {
                        "id": req_id,
                        "error": {
                            "type": "MethodNotFound",
                            "message": f"Unknown RPC method: {method}",
                        },
                    },
                )
                continue
            try:
                result = handler(params)
                _send_json(sock, {"id": req_id, "result": result})
            except Exception as exc:
                _send_json(
                    sock,
                    {
                        "id": req_id,
                        "error": {
                            "type": exc.__class__.__name__,
                            "message": str(exc),
                            "traceback": traceback.format_exc(),
                        },
                    },
                )
    finally:
        with contextlib.suppress(Exception):
            rfile.close()
        with contextlib.suppress(Exception):
            sock.close()

    os._exit(0)


if __name__ == "__main__" or "FreeCAD" in sys.modules:
    main()

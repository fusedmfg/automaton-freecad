"""Document lifecycle and datum plane RPC handlers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import FreeCAD
from common import (
    abort_transaction_safely,
    attach_to_plane,
    collect_state_errors,
    ensure_undo_enabled,
    require_finite,
    resolve_body,
    resolve_document,
    resolve_plane_in_body,
    vec_to_list,
)


def list_documents() -> list[dict[str, Any]]:
    """Return summaries of all open FreeCAD documents."""
    active = FreeCAD.ActiveDocument
    active_name = active.Name if active is not None else None
    return [
        {
            "name": str(name),
            "label": str(doc.Label),
            "object_count": len(doc.Objects),
            "active": name == active_name,
        }
        for name, doc in FreeCAD.listDocuments().items()
    ]


def handle_new_document(params: dict[str, Any]) -> dict[str, Any]:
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


def handle_open_document(params: dict[str, Any]) -> dict[str, Any]:
    raw_path = str(params.get("file_path") or "").strip()
    if not raw_path:
        raise ValueError("file_path must not be empty.")
    path = Path(raw_path).expanduser().resolve()
    if not path.is_file():
        raise ValueError(f"Document file not found: {path}")
    doc = FreeCAD.openDocument(str(path))
    FreeCAD.setActiveDocument(doc.Name)
    return {
        "name": str(doc.Name),
        "label": str(doc.Label),
        "object_count": len(doc.Objects),
        "active": True,
    }


def handle_save_document(params: dict[str, Any]) -> dict[str, Any]:
    doc = resolve_document(str(params["document_name"]) if params.get("document_name") else None)
    raw_path = params.get("file_path")
    if raw_path:
        target = Path(str(raw_path).strip()).expanduser().resolve()
        if not target.suffix:
            target = target.with_suffix(".FCStd")
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            target.unlink()
        doc.saveAs(str(target))
    else:
        existing = str(getattr(doc, "FileName", "") or "").strip()
        if not existing:
            raise ValueError(
                f"Document '{doc.Name}' has not been saved yet; provide file_path to save."
            )
        target = Path(existing).resolve()
        prev_mtime = target.stat().st_mtime_ns if target.exists() else None
        doc.save()
        if prev_mtime is not None and target.exists() and target.stat().st_mtime_ns < prev_mtime:
            raise RuntimeError(f"Save did not update file: {target}")

    if not target.is_file():
        raise RuntimeError(f"Save did not create file: {target}")
    size_bytes = target.stat().st_size
    if size_bytes <= 0:
        raise RuntimeError(f"Save produced an empty file (0 bytes): {target}")

    return {
        "document_name": str(doc.Name),
        "file_path": str(target),
        "size_bytes": int(size_bytes),
    }


def handle_close_document(params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    doc = resolve_document(str(name) if name is not None else None)
    closed_name = str(doc.Name)
    FreeCAD.closeDocument(closed_name)
    return {"closed": closed_name}


def handle_create_datum_plane(params: dict[str, Any]) -> dict[str, Any]:
    base_plane = str(params.get("base_plane") or "TopXY")
    offset_mm = require_finite(params.get("offset_mm", 0.0), "offset_mm")
    angle_deg = require_finite(params.get("angle_deg", 0.0), "angle_deg")
    rotation_axis = str(params.get("rotation_axis") or "X").upper()
    plane_name = str(params.get("plane_name") or "DatumPlane").strip()
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    if not plane_name:
        raise ValueError("plane_name must not be empty.")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction("CreateDatumPlane")
    tx_open = True
    try:
        body = resolve_body(
            doc,
            str(body_name) if body_name else None,
            create_if_missing=True,
        )
        base_obj = resolve_plane_in_body(body, base_plane)
        dp = body.newObject("PartDesign::Plane", plane_name)
        attach_to_plane(
            dp,
            base_obj,
            offset_mm=offset_mm,
            angle_deg=angle_deg,
            rotation_axis=rotation_axis,
        )
        doc.recompute()

        errors = collect_state_errors(dp)
        if errors:
            raise RuntimeError(f"Datum plane creation failed and rolled back: {'; '.join(errors)}")

        placement = dp.Placement
        normal = placement.Rotation.multVec(FreeCAD.Vector(0.0, 0.0, 1.0))
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "body_name": str(body.Name),
            "plane_name": str(dp.Name),
            "base_plane": base_plane,
            "offset_mm": offset_mm,
            "angle_deg": angle_deg,
            "rotation_axis": rotation_axis,
            "placement_origin_mm": vec_to_list(placement.Base),
            "normal": vec_to_list(normal),
        }
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise

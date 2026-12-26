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

# Ensure sibling worker modules resolve identically on Windows and Linux AppImage.
_WORKER_DIR = str(Path(__file__).resolve().parent)
if _WORKER_DIR not in sys.path:
    sys.path.insert(0, _WORKER_DIR)

import FreeCAD  # noqa: E402
from assembly import (  # noqa: E402
    handle_add_component,
    handle_add_joint,
    handle_check_interference,
    handle_extract_bom,
    handle_ground_component,
    handle_list_components,
    handle_new_assembly,
    handle_set_component_transform,
)
from documents import (  # noqa: E402
    handle_close_document,
    handle_create_datum_plane,
    handle_new_document,
    handle_open_document,
    handle_save_document,
    list_documents,
)
from inspection import (  # noqa: E402
    handle_check_geometry,
    handle_get_bounding_box,
    handle_get_mass_properties,
    handle_list_features,
    handle_query_edges,
    handle_query_faces,
)
from interchange import handle_export_model, handle_import_model  # noqa: E402
from lifecycle import (  # noqa: E402
    handle_delete_feature,
    handle_mirror_body,
    handle_rename_feature,
    handle_scale_body,
    handle_set_feature_suppressed,
    handle_split_body,
)
from sheetmetal import (  # noqa: E402
    handle_export_flat_pattern_dxf,
    handle_sheet_metal_base_wall,
    handle_sheet_metal_bend_relief,
    handle_sheet_metal_capabilities,
    handle_sheet_metal_cutout,
    handle_sheet_metal_flange,
    handle_sheet_metal_hem,
    handle_sheet_metal_jog,
    handle_sheet_metal_multi_flange,
)
from sketches import handle_create_sketch, handle_list_sketches  # noqa: E402
from solids import (  # noqa: E402
    handle_add_draft,
    handle_boolean_bodies,
    handle_chamfer_edges,
    handle_circular_pattern,
    handle_create_hole,
    handle_extrude_box,
    handle_extrude_cylinder,
    handle_extrude_from_sketch,
    handle_fillet_edges,
    handle_linear_pattern,
    handle_loft_profiles,
    handle_mirror_features,
    handle_revolve_profile,
    handle_shell_body,
    handle_sweep_profile,
)
from standards import handle_create_gear, handle_create_thread  # noqa: E402
from techdraw import (  # noqa: E402
    handle_add_bom_table,
    handle_add_detail_view,
    handle_add_drawing_center_line,
    handle_add_drawing_center_mark,
    handle_add_drawing_dimension,
    handle_add_drawing_gdt,
    handle_add_drawing_surface_finish,
    handle_add_drawing_views,
    handle_add_section_view,
    handle_export_drawing,
    handle_new_drawing,
)
from variables import (  # noqa: E402
    handle_add_variable,
    handle_bind_expression,
    handle_list_variables,
    handle_set_variable,
)
from viewport import handle_capture_viewport  # noqa: E402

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
    encoded = (json.dumps(payload, allow_nan=False) + "\n").encode("utf-8")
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


def _handle_get_status(_params: dict[str, Any]) -> dict[str, Any]:
    return {
        "freecad_version": ".".join(FreeCAD.Version()[:4]),
        "worker_python_version": sys.version,
        "workbenches": _probe_workbenches(),
        "documents": list_documents(),
    }


HANDLERS = {
    "ping": lambda _params: {"pong": True},
    "get_status": _handle_get_status,
    "new_document": handle_new_document,
    "open_document": handle_open_document,
    "save_document": handle_save_document,
    "list_documents": lambda _params: list_documents(),
    "close_document": handle_close_document,
    "create_datum_plane": handle_create_datum_plane,
    "create_sketch": handle_create_sketch,
    "list_sketches": handle_list_sketches,
    "extrude_box": handle_extrude_box,
    "extrude_cylinder": handle_extrude_cylinder,
    "extrude_from_sketch": handle_extrude_from_sketch,
    "revolve_profile": handle_revolve_profile,
    "loft_profiles": handle_loft_profiles,
    "sweep_profile": handle_sweep_profile,
    "create_hole": handle_create_hole,
    "fillet_edges": handle_fillet_edges,
    "chamfer_edges": handle_chamfer_edges,
    "shell_body": handle_shell_body,
    "add_draft": handle_add_draft,
    "circular_pattern": handle_circular_pattern,
    "linear_pattern": handle_linear_pattern,
    "mirror_features": handle_mirror_features,
    "boolean_bodies": handle_boolean_bodies,
    "create_thread": handle_create_thread,
    "create_gear": handle_create_gear,
    "new_assembly": handle_new_assembly,
    "add_component": handle_add_component,
    "set_component_transform": handle_set_component_transform,
    "ground_component": handle_ground_component,
    "add_joint": handle_add_joint,
    "list_components": handle_list_components,
    "check_interference": handle_check_interference,
    "extract_bom": handle_extract_bom,
    "sheet_metal_base_wall": handle_sheet_metal_base_wall,
    "sheet_metal_flange": handle_sheet_metal_flange,
    "sheet_metal_hem": handle_sheet_metal_hem,
    "sheet_metal_cutout": handle_sheet_metal_cutout,
    "sheet_metal_jog": handle_sheet_metal_jog,
    "sheet_metal_bend_relief": handle_sheet_metal_bend_relief,
    "sheet_metal_multi_flange": handle_sheet_metal_multi_flange,
    "sheet_metal_capabilities": handle_sheet_metal_capabilities,
    "export_flat_pattern_dxf": handle_export_flat_pattern_dxf,
    "new_drawing": handle_new_drawing,
    "add_drawing_views": handle_add_drawing_views,
    "add_section_view": handle_add_section_view,
    "add_detail_view": handle_add_detail_view,
    "add_drawing_center_mark": handle_add_drawing_center_mark,
    "add_drawing_center_line": handle_add_drawing_center_line,
    "add_drawing_gdt": handle_add_drawing_gdt,
    "add_drawing_surface_finish": handle_add_drawing_surface_finish,
    "add_drawing_dimension": handle_add_drawing_dimension,
    "add_bom_table": handle_add_bom_table,
    "export_drawing": handle_export_drawing,
    "export_model": handle_export_model,
    "import_model": handle_import_model,
    "capture_viewport": handle_capture_viewport,
    "list_features": handle_list_features,
    "query_faces": handle_query_faces,
    "query_edges": handle_query_edges,
    "get_mass_properties": handle_get_mass_properties,
    "get_bounding_box": handle_get_bounding_box,
    "check_geometry": handle_check_geometry,
    "add_variable": handle_add_variable,
    "set_variable": handle_set_variable,
    "list_variables": handle_list_variables,
    "bind_expression": handle_bind_expression,
    "delete_feature": handle_delete_feature,
    "set_feature_suppressed": handle_set_feature_suppressed,
    "rename_feature": handle_rename_feature,
    "scale_body": handle_scale_body,
    "mirror_body": handle_mirror_body,
    "split_body": handle_split_body,
}


def main() -> None:
    host = os.environ["AUTOMATON_FREECAD_HOST"]
    port = int(os.environ["AUTOMATON_FREECAD_PORT"])
    token = os.environ["AUTOMATON_FREECAD_TOKEN"]

    sock = socket.create_connection((host, port), timeout=15.0)
    # Disarm the connect timeout so an idle persistent worker never self-terminates.
    sock.settimeout(None)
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
            try:
                req = json.loads(line)
                if not isinstance(req, dict):
                    raise ValueError("RPC request frame must be a JSON object.")
            except Exception as exc:
                _send_json(
                    sock,
                    {
                        "id": None,
                        "error": {
                            "type": "ParseError",
                            "message": f"Invalid JSON-RPC request: {exc}",
                        },
                    },
                )
                continue
            req_id = req.get("id")
            method = req.get("method")
            params = req.get("params") or {}
            if not isinstance(params, dict):
                _send_json(
                    sock,
                    {
                        "id": req_id,
                        "error": {
                            "type": "InvalidParams",
                            "message": "RPC params must be a JSON object.",
                        },
                    },
                )
                continue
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
                try:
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
                except ValueError as ser_exc:
                    _send_json(
                        sock,
                        {
                            "id": req_id,
                            "error": {
                                "type": "SerializationError",
                                "message": f"Failed to serialize RPC response: {ser_exc}",
                            },
                        },
                    )
    finally:
        with contextlib.suppress(Exception):
            rfile.close()
        with contextlib.suppress(Exception):
            sock.close()

    os._exit(0)


if __name__ == "__main__" or os.environ.get("AUTOMATON_FREECAD_WORKER") == "1":
    main()

"""Unit tests verifying MCPServer registration and mock-bridge tool invocations (58 tools)."""

from __future__ import annotations

import asyncio
from typing import Any

from automaton_freecad.server import create_server

EXPECTED_TOOLS = {
    "cad_status",
    "cad_new_document",
    "cad_open_document",
    "cad_save_document",
    "cad_list_documents",
    "cad_close_document",
    "cad_create_datum_plane",
    "cad_create_sketch",
    "cad_list_sketches",
    "cad_extrude_box",
    "cad_extrude_cylinder",
    "cad_extrude_from_sketch",
    "cad_revolve_profile",
    "cad_loft_profiles",
    "cad_sweep_profile",
    "cad_create_hole",
    "cad_fillet_edges",
    "cad_chamfer_edges",
    "cad_shell_body",
    "cad_add_draft",
    "cad_circular_pattern",
    "cad_linear_pattern",
    "cad_mirror_features",
    "cad_boolean_bodies",
    "cad_calculate_thread",
    "cad_list_standard_threads",
    "cad_create_thread",
    "cad_calculate_gear",
    "cad_create_gear",
    "cad_new_assembly",
    "cad_add_component",
    "cad_set_component_transform",
    "cad_ground_component",
    "cad_add_joint",
    "cad_list_components",
    "cad_check_interference",
    "cad_extract_bom",
    "cad_sheet_metal_base_wall",
    "cad_sheet_metal_flange",
    "cad_sheet_metal_hem",
    "cad_export_flat_pattern_dxf",
    "cad_new_drawing",
    "cad_add_drawing_views",
    "cad_add_drawing_dimension",
    "cad_add_bom_table",
    "cad_export_drawing",
    "cad_export_model",
    "cad_capture_viewport",
    "cad_list_features",
    "cad_query_faces",
    "cad_query_edges",
    "cad_get_mass_properties",
    "cad_get_bounding_box",
    "cad_check_geometry",
    "cad_add_variable",
    "cad_set_variable",
    "cad_list_variables",
    "cad_bind_expression",
}


class _RecordingBridge:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        payload = dict(params or {})
        self.calls.append((method, payload))
        if method == "extrude_box":
            return {
                "document_name": "Doc",
                "body_name": "Body",
                "sketch_name": "Sketch",
                "feature_name": "Pad",
                "plane": payload["plane"],
                "verification": {
                    "valid": True,
                    "feature_name": "Pad",
                    "feature_state": ["Up-to-date"],
                    "volume_mm3": 1000.0,
                    "surface_area_mm2": 600.0,
                    "bounding_box_mm": {
                        "x_min": 0.0,
                        "y_min": 0.0,
                        "z_min": 0.0,
                        "x_max": 10.0,
                        "y_max": 10.0,
                        "z_max": 10.0,
                    },
                    "recompute_errors": [],
                },
            }
        if method == "add_variable":
            return {
                "document_name": "Doc",
                "varset_name": payload["varset_name"],
                "created_varset": True,
                "variable": {
                    "varset_name": payload["varset_name"],
                    "name": payload["name"],
                    "var_type": payload["var_type"],
                    "freecad_type": "App::PropertyLength",
                    "group": payload["group"],
                    "description": payload["description"],
                    "value": payload["value"],
                    "unit": "mm",
                    "expression": payload["expression"],
                },
                "affected_bodies": [],
            }
        if method == "set_variable":
            return {
                "document_name": "Doc",
                "varset_name": payload["varset_name"],
                "created_varset": False,
                "variable": {
                    "varset_name": payload["varset_name"],
                    "name": payload["name"],
                    "var_type": "length",
                    "freecad_type": "App::PropertyLength",
                    "group": "Parameters",
                    "description": "",
                    "value": payload["value"],
                    "unit": "mm",
                    "expression": payload["expression"],
                },
                "affected_bodies": [],
            }
        if method == "list_variables":
            return {
                "document_name": "Doc",
                "varsets": ["Params"],
                "variables": [
                    {
                        "varset_name": "Params",
                        "name": "Height",
                        "var_type": "length",
                        "freecad_type": "App::PropertyLength",
                        "group": "Parameters",
                        "description": "",
                        "value": 55.0,
                        "unit": "mm",
                        "expression": None,
                    }
                ],
                "bound_expressions": [
                    {
                        "object_name": "Pad",
                        "property_path": "Length",
                        "expression": "Params.Height",
                    }
                ],
            }
        if method == "bind_expression":
            return {
                "document_name": "Doc",
                "object_name": payload["object_name"],
                "property_path": payload["property_path"],
                "expression": payload["expression"],
                "evaluated_value": 40.0,
                "unit": "mm",
                "affected_bodies": [],
            }
        raise AssertionError(f"Unexpected RPC method: {method}")


def test_create_server_registers_all_expected_tools() -> None:
    server = create_server()
    tools = asyncio.run(server.list_tools())
    registered = {t.name for t in tools}
    assert registered == EXPECTED_TOOLS
    assert len(registered) == 58


def test_server_forwards_extrude_box_and_runs_pure_python_calculators() -> None:
    bridge = _RecordingBridge()
    server = create_server(bridge=bridge)  # type: ignore[arg-type]

    # Pure-Python standards tools never call the bridge
    thread_call = asyncio.run(server.call_tool("cad_calculate_thread", {"designation": "M12"}))
    assert not thread_call.is_error
    assert thread_call.structured_content is not None
    assert thread_call.structured_content["pitch_mm"] == 1.75
    assert bridge.calls == []

    gear_call = asyncio.run(
        server.call_tool("cad_calculate_gear", {"teeth": 24, "module_or_dp": 2.0})
    )
    assert not gear_call.is_error
    assert gear_call.structured_content is not None
    assert gear_call.structured_content["pitch_diameter_mm"] == 48.0
    assert bridge.calls == []

    # Mutating tool forwards exact arguments and validates Pydantic result
    box_call = asyncio.run(
        server.call_tool(
            "cad_extrude_box",
            {
                "length_mm": 10.0,
                "width_mm": 10.0,
                "height_mm": 10.0,
                "plane": "FrontXZ",
                "origin_mm": [1.0, 2.0, 3.0],
            },
        )
    )
    assert len(bridge.calls) == 1
    method, params = bridge.calls[0]
    assert method == "extrude_box"
    assert params["plane"] == "FrontXZ"
    assert params["origin_mm"] == [1.0, 2.0, 3.0]
    assert not box_call.is_error
    assert box_call.structured_content is not None
    assert box_call.structured_content["verification"]["valid"] is True


def test_server_forwards_variable_and_expression_tools() -> None:
    bridge = _RecordingBridge()
    server = create_server(bridge=bridge)  # type: ignore[arg-type]

    add_call = asyncio.run(
        server.call_tool(
            "cad_add_variable",
            {
                "name": "Height",
                "var_type": "length",
                "value": 40.0,
                "group": "Dims",
                "description": "Box height",
            },
        )
    )
    assert not add_call.is_error
    assert add_call.structured_content is not None
    assert add_call.structured_content["created_varset"] is True
    assert add_call.structured_content["variable"]["value"] == 40.0
    assert bridge.calls[0][0] == "add_variable"
    assert bridge.calls[0][1]["varset_name"] == "Params"
    assert bridge.calls[0][1]["group"] == "Dims"

    bind_call = asyncio.run(
        server.call_tool(
            "cad_bind_expression",
            {
                "object_name": "Pad",
                "property_path": "Length",
                "expression": "Params.Height",
            },
        )
    )
    assert not bind_call.is_error
    assert bind_call.structured_content is not None
    assert bind_call.structured_content["expression"] == "Params.Height"
    assert bridge.calls[1] == (
        "bind_expression",
        {
            "object_name": "Pad",
            "property_path": "Length",
            "expression": "Params.Height",
            "document_name": None,
        },
    )

    set_call = asyncio.run(
        server.call_tool(
            "cad_set_variable",
            {"name": "Height", "value": 55.0, "varset_name": "Params"},
        )
    )
    assert not set_call.is_error
    assert set_call.structured_content is not None
    assert set_call.structured_content["created_varset"] is False
    assert set_call.structured_content["variable"]["value"] == 55.0
    assert bridge.calls[2] == (
        "set_variable",
        {
            "name": "Height",
            "value": 55.0,
            "expression": None,
            "varset_name": "Params",
            "document_name": None,
        },
    )

    list_call = asyncio.run(server.call_tool("cad_list_variables", {"varset_name": "Params"}))
    assert not list_call.is_error
    assert list_call.structured_content is not None
    assert list_call.structured_content["varsets"] == ["Params"]
    assert list_call.structured_content["bound_expressions"][0]["property_path"] == "Length"
    assert bridge.calls[3] == (
        "list_variables",
        {"varset_name": "Params", "document_name": None},
    )

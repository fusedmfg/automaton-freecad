"""Unit tests verifying MCPServer registration and mock-bridge tool invocations (76 tools)."""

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
    "cad_sheet_metal_cutout",
    "cad_sheet_metal_jog",
    "cad_sheet_metal_bend_relief",
    "cad_sheet_metal_multi_flange",
    "cad_sheet_metal_capabilities",
    "cad_export_flat_pattern_dxf",
    "cad_new_drawing",
    "cad_add_drawing_views",
    "cad_add_section_view",
    "cad_add_detail_view",
    "cad_add_drawing_center_mark",
    "cad_add_drawing_center_line",
    "cad_add_drawing_gdt",
    "cad_add_drawing_surface_finish",
    "cad_add_drawing_dimension",
    "cad_add_bom_table",
    "cad_export_drawing",
    "cad_export_model",
    "cad_import_model",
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
    "cad_delete_feature",
    "cad_set_feature_suppressed",
    "cad_rename_feature",
    "cad_scale_body",
    "cad_mirror_body",
    "cad_split_body",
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
        body_state = {
            "body_name": "Body",
            "valid": True,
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
        }
        if method == "delete_feature":
            return {
                "document_name": "Doc",
                "body_name": "Body",
                "deleted_features": [payload["feature_name"]],
                "new_tip": "Pad",
                "body_state": body_state,
            }
        if method == "set_feature_suppressed":
            return {
                "document_name": "Doc",
                "body_name": "Body",
                "feature_name": payload["feature_name"],
                "suppressed": payload["suppressed"],
                "body_state": body_state,
            }
        if method == "rename_feature":
            return {
                "document_name": "Doc",
                "body_name": "Body",
                "name": payload["feature_name"],
                "old_label": payload["feature_name"],
                "new_label": payload["new_label"],
                "type_id": "PartDesign::Pad",
            }
        if method in ("scale_body", "mirror_body"):
            return {
                "document_name": "Doc",
                "source_body_name": "Body",
                "body_name": payload["new_body_name"] or "Body_Out",
                "operation": "scale" if method == "scale_body" else "mirror",
                "body_state": {**body_state, "body_name": payload["new_body_name"] or "Body_Out"},
            }
        if method == "split_body":
            return {
                "document_name": "Doc",
                "source_body_name": "Body",
                "keep": payload["keep"],
                "plane_origin_mm": [0.0, 0.0, 0.0],
                "plane_normal": [1.0, 0.0, 0.0],
                "original_volume_mm3": 2000.0,
                "created_bodies": [
                    {**body_state, "body_name": "Body_Pos"},
                    {**body_state, "body_name": "Body_Neg"},
                ],
            }
        if method == "import_model":
            return {
                "document_name": "Doc",
                "object_name": payload["object_name"] or "Import_part",
                "object_type": "PartDesign::Body",
                "format": "step",
                "file_path": payload["file_path"],
                "size_bytes": 4096,
                "valid": True,
                "solid_count": 1,
                "face_count": 6,
                "facet_count": None,
                "point_count": None,
                "is_watertight": None,
                "volume_mm3": 24000.0,
                "surface_area_mm2": 5200.0,
                "bounding_box_mm": {
                    "x_min": 0.0,
                    "y_min": 0.0,
                    "z_min": 0.0,
                    "x_max": 40.0,
                    "y_max": 30.0,
                    "z_max": 20.0,
                },
                "size_mm": [40.0, 30.0, 20.0],
            }
        if method == "add_section_view":
            return {
                "document_name": "Doc",
                "page_name": "DrawingPage",
                "view_name": "Section_A",
                "label": "A-A",
                "x_mm": 200.0,
                "y_mm": 120.0,
                "scale": 1.0,
                "plane_origin_mm": [0.0, 0.0, 5.0],
                "view_normal": [0.0, 0.0, 1.0],
                "parent_view_name": payload["parent_view_name"],
                "cut_face_count": 1,
                "hatch_line_count": 12,
            }
        if method == "add_detail_view":
            return {
                "document_name": "Doc",
                "page_name": "DrawingPage",
                "view_name": "Detail_B",
                "parent_view_name": payload["parent_view_name"],
                "label": payload["label"],
                "x_mm": 220.0,
                "y_mm": 80.0,
                "scale": 2.0,
                "magnification": payload["magnification"],
                "callout_center_sheet_mm": [80.0, 120.0],
                "callout_radius_mm": payload["radius_mm"],
                "detail_radius_mm": payload["radius_mm"] * payload["magnification"],
                "clipped_segment_count": 6,
            }
        if method == "add_drawing_center_mark":
            return {
                "document_name": "Doc",
                "page_name": "DrawingPage",
                "annotation_name": "CenterMark_1",
                "view_name": payload["view_name"],
                "marks_added": [{"x_mm": 50.0, "y_mm": 60.0, "radius_mm": 5.0}],
                "total_center_marks": 1,
            }
        if method == "add_drawing_center_line":
            return {
                "document_name": "Doc",
                "page_name": "DrawingPage",
                "annotation_name": "CenterLine_1",
                "view_name": payload["view_name"],
                "lines_added": [{"start_mm": [10.0, 20.0], "end_mm": [50.0, 20.0]}],
                "total_center_lines": 1,
            }
        if method == "add_drawing_gdt":
            return {
                "document_name": "Doc",
                "page_name": "DrawingPage",
                "annotation_name": "GDT_1",
                "characteristic": payload["characteristic"],
                "tolerance_mm": payload["tolerance_mm"],
                "diameter_zone": payload["diameter_zone"],
                "material_condition": payload["material_condition"],
                "datums": payload["datums"] or [],
                "datum_feature_label": payload["datum_feature_label"],
                "x_mm": 110.0,
                "y_mm": 120.0,
                "gdt_count": 1,
            }
        if method == "add_drawing_surface_finish":
            return {
                "document_name": "Doc",
                "page_name": "DrawingPage",
                "annotation_name": "SurfaceFinish_1",
                "symbol_type": payload["symbol_type"],
                "parameter": payload["parameter"],
                "value_um": payload["value_um"],
                "upper_value_um": payload["upper_value_um"],
                "x_mm": payload["x_mm"],
                "y_mm": payload["y_mm"],
                "surface_finish_count": 1,
            }
        if method in (
            "sheet_metal_flange",
            "sheet_metal_hem",
            "sheet_metal_cutout",
            "sheet_metal_jog",
            "sheet_metal_bend_relief",
            "sheet_metal_multi_flange",
        ):
            op_map = {
                "sheet_metal_flange": "flange",
                "sheet_metal_hem": "hem",
                "sheet_metal_cutout": "cutout",
                "sheet_metal_jog": "jog",
                "sheet_metal_bend_relief": "bend_relief",
                "sheet_metal_multi_flange": "multi_flange",
            }
            return {
                "document_name": "Doc",
                "body_name": "SheetBody",
                "operation": op_map[method],
                "bend_allowance_mm": 4.4,
                "bend_count": 2,
                "cutout_count": 1 if method == "sheet_metal_cutout" else 0,
                "relief_count": 2 if method == "sheet_metal_bend_relief" else 0,
                "backend_used": "native",
                "verification": {
                    "valid": True,
                    "feature_name": "SheetBodyShape",
                    "feature_state": ["Up-to-date"],
                    "volume_mm3": 12000.0,
                    "surface_area_mm2": 12640.0,
                    "bounding_box_mm": {
                        "x_min": 0.0,
                        "y_min": 0.0,
                        "z_min": 0.0,
                        "x_max": 100.0,
                        "y_max": 60.0,
                        "z_max": 2.0,
                    },
                    "recompute_errors": [],
                },
            }
        if method == "sheet_metal_capabilities":
            return {
                "addon_installed": False,
                "addon_version": None,
                "available_modules": [],
                "supported_addon_operations": [],
                "native_operations": [
                    "base_wall",
                    "flange",
                    "hem",
                    "cutout",
                    "jog",
                    "bend_relief",
                    "multi_flange",
                    "export_flat_pattern_dxf",
                ],
                "default_backend": "native",
            }
        if method == "export_flat_pattern_dxf":
            return {
                "document_name": "Doc",
                "body_name": "SheetBody",
                "output_path": payload["output_path"],
                "size_bytes": 1024,
                "flat_length_mm": 120.0,
                "flat_width_mm": 60.0,
                "bend_count": 1,
                "cutout_count": 0,
                "relief_count": 0,
                "backend_used": "native",
                "bend_lines": [
                    {
                        "edge_side": "+X",
                        "x1": 102.2,
                        "y1": 0.0,
                        "x2": 102.2,
                        "y2": 60.0,
                        "bend_direction": "UP",
                        "bend_angle_deg": 90.0,
                    }
                ],
>>>>>>> dafb74b (feat(sheetmetal): add cutouts, jogs, reliefs, multi-flange, and SheetMetalCmd parity (#24))
            }
        raise AssertionError(f"Unexpected RPC method: {method}")


def test_create_server_registers_all_expected_tools() -> None:
    server = create_server()
    tools = asyncio.run(server.list_tools())
    registered = {t.name for t in tools}
    assert registered == EXPECTED_TOOLS
    assert len(registered) == 76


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


def test_server_forwards_lifecycle_and_multibody_tools() -> None:
    bridge = _RecordingBridge()
    server = create_server(bridge=bridge)  # type: ignore[arg-type]

    del_call = asyncio.run(
        server.call_tool(
            "cad_delete_feature",
            {"feature_name": "Fillet", "delete_profile_sketch": True},
        )
    )
    assert not del_call.is_error
    assert del_call.structured_content is not None
    assert del_call.structured_content["new_tip"] == "Pad"
    assert bridge.calls[0][0] == "delete_feature"
    assert bridge.calls[0][1]["delete_profile_sketch"] is True

    sup_call = asyncio.run(
        server.call_tool(
            "cad_set_feature_suppressed",
            {"feature_name": "Pocket", "suppressed": True},
        )
    )
    assert not sup_call.is_error
    assert sup_call.structured_content is not None
    assert sup_call.structured_content["suppressed"] is True
    assert bridge.calls[1][0] == "set_feature_suppressed"

    ren_call = asyncio.run(
        server.call_tool(
            "cad_rename_feature",
            {"feature_name": "Pad", "new_label": "MainBlock"},
        )
    )
    assert not ren_call.is_error
    assert ren_call.structured_content is not None
    assert ren_call.structured_content["new_label"] == "MainBlock"
    assert bridge.calls[2][0] == "rename_feature"

    scale_call = asyncio.run(
        server.call_tool(
            "cad_scale_body",
            {"scale_x": 2.0, "new_body_name": "Scaled"},
        )
    )
    assert not scale_call.is_error
    assert scale_call.structured_content is not None
    assert scale_call.structured_content["operation"] == "scale"
    assert bridge.calls[3][0] == "scale_body"

    mirror_call = asyncio.run(
        server.call_tool(
            "cad_mirror_body",
            {"plane": "FrontXZ", "offset_mm": 10.0, "new_body_name": "Mirrored"},
        )
    )
    assert not mirror_call.is_error
    assert mirror_call.structured_content is not None
    assert mirror_call.structured_content["operation"] == "mirror"
    assert bridge.calls[4][0] == "mirror_body"

    split_call = asyncio.run(
        server.call_tool(
            "cad_split_body",
            {"plane": "RightYZ", "offset_mm": 15.0, "keep": "both"},
        )
    )
    assert not split_call.is_error
    assert split_call.structured_content is not None
    assert len(split_call.structured_content["created_bodies"]) == 2
    assert bridge.calls[5][0] == "split_body"

    imp_call = asyncio.run(
        server.call_tool(
            "cad_import_model",
            {"file_path": "part.step", "object_name": "ImportedPart"},
        )
    )
    assert not imp_call.is_error
    assert imp_call.structured_content is not None
    assert imp_call.structured_content["object_name"] == "ImportedPart"
    assert bridge.calls[6] == (
        "import_model",
        {
            "file_path": "part.step",
            "format": None,
            "object_name": "ImportedPart",
            "as_body": None,
            "convert_mesh_to_solid": False,
            "mesh_tolerance_mm": 0.1,
            "document_name": None,
        },
    )


def test_server_forwards_phase5_techdraw_tools() -> None:
    bridge = _RecordingBridge()
    server = create_server(bridge=bridge)  # type: ignore[arg-type]

    sec_call = asyncio.run(
        server.call_tool(
            "cad_add_section_view",
            {"plane": "XY", "offset_mm": 5.0, "parent_view_name": "View_front"},
        )
    )
    assert not sec_call.is_error
    assert sec_call.structured_content is not None
    assert sec_call.structured_content["label"] == "A-A"

    det_call = asyncio.run(
        server.call_tool(
            "cad_add_detail_view",
            {"parent_view_name": "Section_A", "radius_mm": 10.0, "magnification": 2.0},
        )
    )
    assert not det_call.is_error
    assert det_call.structured_content is not None
    assert det_call.structured_content["detail_radius_mm"] == 20.0

    cm_call = asyncio.run(
        server.call_tool("cad_add_drawing_center_mark", {"view_name": "View_top"})
    )
    assert not cm_call.is_error
    assert cm_call.structured_content is not None
    assert cm_call.structured_content["total_center_marks"] == 1

    cl_call = asyncio.run(
        server.call_tool("cad_add_drawing_center_line", {"view_name": "View_top"})
    )
    assert not cl_call.is_error
    assert cl_call.structured_content is not None
    assert cl_call.structured_content["total_center_lines"] == 1

    gdt_call = asyncio.run(
        server.call_tool(
            "cad_add_drawing_gdt",
            {
                "characteristic": "position",
                "tolerance_mm": 0.05,
                "target_x_mm": 50.0,
                "target_y_mm": 60.0,
                "diameter_zone": True,
                "material_condition": "MMC",
                "datums": ["A", "B"],
            },
        )
    )
    assert not gdt_call.is_error
    assert gdt_call.structured_content is not None
    assert gdt_call.structured_content["gdt_count"] == 1

    sf_call = asyncio.run(
        server.call_tool(
            "cad_add_drawing_surface_finish",
            {"value_um": 1.6, "x_mm": 100.0, "y_mm": 100.0, "lay": "="},
        )
    )
    assert not sf_call.is_error
    assert sf_call.structured_content is not None
    assert sf_call.structured_content["surface_finish_count"] == 1
    assert [m for m, _p in bridge.calls] == [
        "add_section_view",
        "add_detail_view",
        "add_drawing_center_mark",
        "add_drawing_center_line",
        "add_drawing_gdt",
        "add_drawing_surface_finish",
    ]


def test_server_forwards_phase5_sheetmetal_tools() -> None:
    bridge = _RecordingBridge()
    server = create_server(bridge=bridge)  # type: ignore[arg-type]

    flange_call = asyncio.run(
        server.call_tool(
            "cad_sheet_metal_flange",
            {
                "edge_side": "+X",
                "flange_length_mm": 20.0,
                "start_inset_mm": 5.0,
                "end_inset_mm": 5.0,
                "relief_type": "round",
                "backend": "native",
            },
        )
    )
    assert not flange_call.is_error
    assert bridge.calls[0][0] == "sheet_metal_flange"
    assert bridge.calls[0][1]["start_inset_mm"] == 5.0
    assert bridge.calls[0][1]["relief_type"] == "round"
    assert bridge.calls[0][1]["backend"] == "native"

    cut_call = asyncio.run(
        server.call_tool(
            "cad_sheet_metal_cutout",
            {
                "shape": "circle",
                "center_u_mm": 50.0,
                "center_v_mm": 30.0,
                "diameter_mm": 10.0,
            },
        )
    )
    assert not cut_call.is_error
    assert cut_call.structured_content is not None
    assert cut_call.structured_content["cutout_count"] == 1
    assert bridge.calls[1][0] == "sheet_metal_cutout"

    jog_call = asyncio.run(
        server.call_tool(
            "cad_sheet_metal_jog",
            {
                "edge_side": "-X",
                "jog_height_mm": 10.0,
                "jog_length_mm": 15.0,
                "bend_angle_deg": 90.0,
            },
        )
    )
    assert not jog_call.is_error
    assert bridge.calls[2][0] == "sheet_metal_jog"

    rel_call = asyncio.run(
        server.call_tool(
            "cad_sheet_metal_bend_relief",
            {"relief_type": "obround", "corners": "both"},
        )
    )
    assert not rel_call.is_error
    assert rel_call.structured_content is not None
    assert rel_call.structured_content["relief_count"] == 2
    assert bridge.calls[3][0] == "sheet_metal_bend_relief"

    multi_call = asyncio.run(
        server.call_tool(
            "cad_sheet_metal_multi_flange",
            {
                "edge_sides": ["+X", "+Y"],
                "flange_length_mm": 20.0,
                "corner_gap_mm": 1.0,
            },
        )
    )
    assert not multi_call.is_error
    assert bridge.calls[4][0] == "sheet_metal_multi_flange"

    cap_call = asyncio.run(server.call_tool("cad_sheet_metal_capabilities", {}))
    assert not cap_call.is_error
    assert cap_call.structured_content is not None
    assert cap_call.structured_content["default_backend"] == "native"
    assert bridge.calls[5] == ("sheet_metal_capabilities", {})

    dxf_call = asyncio.run(
        server.call_tool(
            "cad_export_flat_pattern_dxf",
            {"output_path": "flat.dxf", "backend": "auto"},
        )
    )
    assert not dxf_call.is_error
    assert bridge.calls[6][0] == "export_flat_pattern_dxf"
    assert bridge.calls[6][1]["backend"] == "auto"

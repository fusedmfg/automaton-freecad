"""Unit tests for Pydantic v2 IPC and KernelVerification contracts."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from automaton_freecad.protocol import (
    BendLine,
    BindExpressionResult,
    BodyStateSummary,
    BodyTransformResult,
    BoundExpressionInfo,
    BoundingBoxMm,
    BridgeError,
    CenterLineSegment,
    CenterMarkPlacement,
    DeleteFeatureResult,
    DetailViewResult,
    DrawingCenterLineResult,
    DrawingCenterMarkResult,
    DrawingGdtResult,
    DrawingSurfaceFinishResult,
    ExportDrawingResult,
    FeatureSummary,
    FlatPatternDxfResult,
    ImportModelResult,
    KernelVerification,
    ListVariablesResult,
    RenameFeatureResult,
    RpcRequest,
    RpcResponse,
    SectionViewResult,
    SheetMetalCapabilitiesResult,
    SheetMetalResult,
    SketchShape,
    SplitBodyResult,
    SuppressFeatureResult,
    VariableInfo,
    VariableMutationResult,
    WorkerHello,
)


def test_kernel_verification_roundtrip() -> None:
    kv = KernelVerification(
        valid=True,
        feature_name="Pad",
        feature_state=["Up-to-date"],
        volume_mm3=60000.0,
        surface_area_mm2=9400.0,
        bounding_box_mm=BoundingBoxMm(
            x_min=0.0, y_min=0.0, z_min=0.0, x_max=50.0, y_max=40.0, z_max=30.0
        ),
        recompute_errors=[],
    )
    payload = kv.model_dump_json()
    parsed = KernelVerification.model_validate_json(payload)
    assert parsed == kv


def test_kernel_verification_forbids_extra_fields() -> None:
    with pytest.raises(ValidationError):
        KernelVerification.model_validate({"valid": True, "unexpected": 123})


def test_rpc_request_and_response_error_envelope() -> None:
    req = RpcRequest(id=7, method="ping", params={})
    assert '"method":"ping"' in req.model_dump_json()

    resp = RpcResponse.model_validate_json(
        '{"id": 7, "error": {"type": "ValueError", "message": "bad dims", "traceback": "tb"}}'
    )
    assert resp.id == 7
    assert resp.error is not None
    assert resp.error.type == "ValueError"
    assert resp.error.message == "bad dims"


def test_worker_hello_ignores_future_metadata() -> None:
    hello = WorkerHello.model_validate(
        {
            "type": "hello",
            "token": "abc",
            "freecad_version": "26.3.0.20261203",
            "python_version": "3.13.18",
            "workbenches": {"Part": True},
            "future_field": "ignored",
        }
    )
    assert hello.freecad_version == "26.3.0.20261203"
    assert hello.workbenches["Part"] is True


def test_bridge_error_carries_remote_details() -> None:
    err = BridgeError("boom", error_type="RuntimeError", remote_traceback="trace")
    assert str(err) == "boom"
    assert err.error_type == "RuntimeError"
    assert err.remote_traceback == "trace"


@pytest.mark.parametrize(
    "spec",
    [
        {"kind": "rectangle", "width_mm": 20.0, "height_mm": 10.0},
        {"kind": "circle", "radius_mm": 5.0},
        {"kind": "ellipse", "major_radius_mm": 10.0, "minor_radius_mm": 4.0, "angle_deg": 30.0},
        {"kind": "polygon", "sides": 6, "radius_mm": 8.0},
        {"kind": "slot", "length_mm": 25.0, "width_mm": 8.0},
        {"kind": "spline", "points_mm": [[0.0, 0.0], [5.0, 5.0], [10.0, 0.0]], "closed": True},
        {"kind": "polyline", "points_mm": [[0.0, 0.0], [10.0, 0.0]], "closed": False},
    ],
)
def test_sketch_shape_valid_kinds(spec: dict[str, object]) -> None:
    shape = SketchShape.model_validate(spec)
    assert shape.kind == spec["kind"]


@pytest.mark.parametrize(
    "bad_spec",
    [
        {"kind": "rectangle", "width_mm": -5.0, "height_mm": 10.0},
        {"kind": "rectangle", "width_mm": 5.0},
        {"kind": "rectangle", "width_mm": float("inf"), "height_mm": 10.0},
        {"kind": "circle", "radius_mm": 0.0},
        {"kind": "circle", "radius_mm": float("nan")},
        {"kind": "circle", "radius_mm": 5.0, "width_mm": 10.0},
        {"kind": "ellipse", "major_radius_mm": 10.0},
        {"kind": "polygon", "sides": 2, "radius_mm": 8.0},
        {"kind": "polygon", "sides": 6, "radius_mm": 8.0, "angle_deg": 45.0},
        {"kind": "slot", "length_mm": 8.0, "width_mm": 8.0},
        {"kind": "spline", "points_mm": [[0.0, 0.0], [5.0, 5.0]], "closed": True},
        {"kind": "polyline", "points_mm": [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]], "closed": False},
        {"kind": "circle", "radius_mm": 5.0, "center_mm": [0.0]},
    ],
)
def test_sketch_shape_rejects_invalid_specs(bad_spec: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        SketchShape.model_validate(bad_spec)


@pytest.mark.parametrize(
    ("raw_value", "expected_type"),
    [
        (True, bool),
        (False, bool),
        (0, int),
        (1, int),
        (6, int),
        (1.5, float),
        (50.0, float),
        ("6061-T6", str),
        ("1.5", str),
        ("true", str),
    ],
)
def test_variable_info_preserves_strict_value_types(
    raw_value: bool | int | float | str,
    expected_type: type[object],
) -> None:
    info = VariableInfo(
        varset_name="Params",
        name="V",
        var_type="custom",
        freecad_type="App::PropertyString",
        group="Parameters",
        description="",
        value=raw_value,
    )
    assert type(info.value) is expected_type
    assert info.value == raw_value


def test_variable_info_rejects_non_finite_and_extra_fields() -> None:
    base = {
        "varset_name": "Params",
        "name": "Height",
        "var_type": "length",
        "freecad_type": "App::PropertyLength",
        "group": "Parameters",
        "description": "",
        "value": 10.0,
    }
    with pytest.raises(ValidationError):
        VariableInfo.model_validate({**base, "value": float("nan")})
    with pytest.raises(ValidationError):
        VariableInfo.model_validate({**base, "value": float("inf")})
    with pytest.raises(ValidationError):
        VariableInfo.model_validate({**base, "extra_field": 1})


def test_variable_and_expression_result_contracts() -> None:
    bbox = BoundingBoxMm(x_min=0.0, y_min=0.0, z_min=0.0, x_max=10.0, y_max=20.0, z_max=30.0)
    body = BodyStateSummary(
        body_name="Body",
        valid=True,
        volume_mm3=6000.0,
        surface_area_mm2=2200.0,
        bounding_box_mm=bbox,
    )
    var = VariableInfo(
        varset_name="Params",
        name="Height",
        var_type="length",
        freecad_type="App::PropertyLength",
        group="Dims",
        description="Box height",
        value=30.0,
        unit="mm",
        expression=None,
    )
    mut = VariableMutationResult(
        document_name="Doc",
        varset_name="Params",
        created_varset=True,
        variable=var,
        affected_bodies=[body],
    )
    assert VariableMutationResult.model_validate_json(mut.model_dump_json()) == mut

    bound = BoundExpressionInfo(
        object_name="Pad", property_path="Length", expression="Params.Height"
    )
    listed = ListVariablesResult(
        document_name="Doc",
        varsets=["Params"],
        variables=[var],
        bound_expressions=[bound],
    )
    assert ListVariablesResult.model_validate_json(listed.model_dump_json()) == listed

    bind_res = BindExpressionResult(
        document_name="Doc",
        object_name="Pad",
        property_path="Length",
        expression="Params.Height",
        evaluated_value=30.0,
        unit="mm",
        affected_bodies=[body],
    )
    assert BindExpressionResult.model_validate_json(bind_res.model_dump_json()) == bind_res

    with pytest.raises(ValidationError):
        BodyStateSummary.model_validate({**body.model_dump(), "volume_mm3": float("nan")})
    with pytest.raises(ValidationError):
        BodyStateSummary.model_validate({**body.model_dump(), "volume_mm3": float("inf")})
    with pytest.raises(ValidationError):
        BoundExpressionInfo.model_validate({**bound.model_dump(), "extra": True})
    with pytest.raises(ValidationError):
        BindExpressionResult.model_validate({**bind_res.model_dump(), "extra": True})


def test_lifecycle_and_multibody_result_contracts() -> None:
    bbox = BoundingBoxMm(x_min=0.0, y_min=0.0, z_min=0.0, x_max=10.0, y_max=20.0, z_max=30.0)
    body = BodyStateSummary(
        body_name="Body",
        valid=True,
        volume_mm3=6000.0,
        surface_area_mm2=2200.0,
        bounding_box_mm=bbox,
    )
    feat = FeatureSummary(
        name="Pad",
        label="Pad",
        type_id="PartDesign::Pad",
        state=["Up-to-date"],
        is_tip=True,
        has_valid_shape=True,
    )
    assert feat.suppressed is False

    del_res = DeleteFeatureResult(
        document_name="Doc",
        body_name="Body",
        deleted_features=["Pocket", "PocketSketch"],
        new_tip="Pad",
        body_state=body,
    )
    assert DeleteFeatureResult.model_validate_json(del_res.model_dump_json()) == del_res

    sup_res = SuppressFeatureResult(
        document_name="Doc",
        body_name="Body",
        feature_name="Pocket",
        suppressed=True,
        body_state=body,
    )
    assert SuppressFeatureResult.model_validate_json(sup_res.model_dump_json()) == sup_res

    ren_res = RenameFeatureResult(
        document_name="Doc",
        body_name="Body",
        name="Pad",
        old_label="Pad",
        new_label="MainBlock",
        type_id="PartDesign::Pad",
    )
    assert RenameFeatureResult.model_validate_json(ren_res.model_dump_json()) == ren_res

    xform_res = BodyTransformResult(
        document_name="Doc",
        source_body_name="Body",
        body_name="Body_Scaled",
        operation="scale",
        body_state={**body.model_dump(), "body_name": "Body_Scaled"},
    )
    assert BodyTransformResult.model_validate_json(xform_res.model_dump_json()) == xform_res

    split_res = SplitBodyResult(
        document_name="Doc",
        source_body_name="Body",
        keep="both",
        plane_origin_mm=[10.0, 0.0, 0.0],
        plane_normal=[1.0, 0.0, 0.0],
        original_volume_mm3=6000.0,
        created_bodies=[body],
    )
    assert SplitBodyResult.model_validate_json(split_res.model_dump_json()) == split_res

    with pytest.raises(ValidationError):
        SplitBodyResult.model_validate(
            {**split_res.model_dump(), "original_volume_mm3": float("nan")}
        )
    with pytest.raises(ValidationError):
        DeleteFeatureResult.model_validate({**del_res.model_dump(), "extra": 1})
    with pytest.raises(ValidationError):
        SuppressFeatureResult.model_validate({**sup_res.model_dump(), "extra": 1})
    with pytest.raises(ValidationError):
        RenameFeatureResult.model_validate({**ren_res.model_dump(), "extra": 1})
    with pytest.raises(ValidationError):
        BodyTransformResult.model_validate({**xform_res.model_dump(), "extra": 1})


def test_import_model_result_contract() -> None:
    bbox = BoundingBoxMm(x_min=0.0, y_min=0.0, z_min=0.0, x_max=40.0, y_max=30.0, z_max=20.0)
    res = ImportModelResult(
        document_name="Doc",
        object_name="Import_box",
        object_type="PartDesign::Body",
        format="step",
        file_path="/tmp/box.step",
        size_bytes=4096,
        valid=True,
        solid_count=1,
        face_count=6,
        volume_mm3=24000.0,
        surface_area_mm2=5200.0,
        bounding_box_mm=bbox,
        size_mm=[40.0, 30.0, 20.0],
    )
    assert ImportModelResult.model_validate_json(res.model_dump_json()) == res
    with pytest.raises(ValidationError):
        ImportModelResult.model_validate({**res.model_dump(), "volume_mm3": float("nan")})
    with pytest.raises(ValidationError):
        ImportModelResult.model_validate({**res.model_dump(), "size_mm": [40.0, 30.0]})
    with pytest.raises(ValidationError):
        ImportModelResult.model_validate({**res.model_dump(), "size_bytes": 0})
    with pytest.raises(ValidationError):
        ImportModelResult.model_validate({**res.model_dump(), "format": "stp"})
    with pytest.raises(ValidationError):
        ImportModelResult.model_validate({**res.model_dump(), "extra": 1})

    mesh_res = ImportModelResult(
        document_name="Doc",
        object_name="StlMesh",
        object_type="Mesh::Feature",
        format="stl",
        file_path="/tmp/box.stl",
        size_bytes=684,
        valid=True,
        solid_count=0,
        face_count=0,
        facet_count=12,
        point_count=8,
        is_watertight=True,
        volume_mm3=24000.0,
        surface_area_mm2=5200.0,
        bounding_box_mm=bbox,
        size_mm=[40.0, 30.0, 20.0],
    )
    assert ImportModelResult.model_validate_json(mesh_res.model_dump_json()) == mesh_res


def test_phase5_techdraw_result_contracts() -> None:
    sec = SectionViewResult(
        document_name="Doc",
        page_name="Page",
        view_name="Section_A",
        label="A-A",
        x_mm=150.0,
        y_mm=100.0,
        scale=1.0,
        plane_origin_mm=[0.0, 0.0, 5.0],
        view_normal=[0.0, 0.0, 1.0],
        parent_view_name="View_front",
        cut_face_count=1,
        hatch_line_count=14,
    )
    assert SectionViewResult.model_validate_json(sec.model_dump_json()) == sec
    with pytest.raises(ValidationError):
        SectionViewResult.model_validate({**sec.model_dump(), "x_mm": float("nan")})
    with pytest.raises(ValidationError):
        SectionViewResult.model_validate({**sec.model_dump(), "extra": 1})

    det = DetailViewResult(
        document_name="Doc",
        page_name="Page",
        view_name="Detail_B",
        parent_view_name="Section_A",
        label="B",
        x_mm=220.0,
        y_mm=80.0,
        scale=2.0,
        magnification=2.0,
        callout_center_sheet_mm=[150.0, 100.0],
        callout_radius_mm=10.0,
        detail_radius_mm=20.0,
        clipped_segment_count=8,
    )
    assert DetailViewResult.model_validate_json(det.model_dump_json()) == det
    with pytest.raises(ValidationError):
        DetailViewResult.model_validate({**det.model_dump(), "magnification": float("inf")})

    cm = DrawingCenterMarkResult(
        document_name="Doc",
        page_name="Page",
        annotation_name="CenterMark_1",
        view_name="View_top",
        marks_added=[CenterMarkPlacement(x_mm=50.0, y_mm=60.0, radius_mm=6.0)],
        total_center_marks=1,
    )
    assert DrawingCenterMarkResult.model_validate_json(cm.model_dump_json()) == cm
    with pytest.raises(ValidationError):
        CenterMarkPlacement.model_validate({"x_mm": 0.0, "y_mm": float("nan"), "radius_mm": 5.0})

    cl = DrawingCenterLineResult(
        document_name="Doc",
        page_name="Page",
        annotation_name="CenterLine_1",
        view_name="View_top",
        lines_added=[CenterLineSegment(start_mm=[10.0, 20.0], end_mm=[90.0, 20.0])],
        total_center_lines=1,
    )
    assert DrawingCenterLineResult.model_validate_json(cl.model_dump_json()) == cl
    with pytest.raises(ValidationError):
        CenterLineSegment.model_validate({"start_mm": [0.0, float("inf")], "end_mm": [1.0, 1.0]})

    gdt = DrawingGdtResult(
        document_name="Doc",
        page_name="Page",
        annotation_name="GDT_1",
        characteristic="position",
        tolerance_mm=0.05,
        diameter_zone=True,
        material_condition="MMC",
        datums=["A", "B"],
        datum_feature_label="A",
        x_mm=120.0,
        y_mm=130.0,
        gdt_count=1,
    )
    assert DrawingGdtResult.model_validate_json(gdt.model_dump_json()) == gdt
    with pytest.raises(ValidationError):
        DrawingGdtResult.model_validate({**gdt.model_dump(), "characteristic": "unknown"})

    sf = DrawingSurfaceFinishResult(
        document_name="Doc",
        page_name="Page",
        annotation_name="SurfaceFinish_1",
        symbol_type="material_removal_required",
        parameter="Ra",
        value_um=1.6,
        upper_value_um=3.2,
        x_mm=140.0,
        y_mm=150.0,
        surface_finish_count=1,
    )
    assert DrawingSurfaceFinishResult.model_validate_json(sf.model_dump_json()) == sf
    with pytest.raises(ValidationError):
        DrawingSurfaceFinishResult.model_validate({**sf.model_dump(), "value_um": float("nan")})

    # ExportDrawingResult keeps backward compatibility when new counters are omitted
    exp = ExportDrawingResult(
        document_name="Doc",
        page_name="Page",
        format="pdf",
        output_path="/tmp/out.pdf",
        size_bytes=1234,
        view_count=2,
        visible_edge_count=20,
        hidden_edge_count=4,
    )
    assert exp.hatch_line_count == 0
    assert exp.annotation_count == 0


def test_sheet_metal_phase5_protocol_contracts() -> None:
    kv = KernelVerification(valid=True, feature_name="Base", volume_mm3=1000.0)
    # Legacy defaults remain backward-compatible
    legacy_sm = SheetMetalResult(
        document_name="Doc",
        body_name="Chassis",
        operation="flange",
        bend_allowance_mm=4.0,
        bend_count=1,
        verification=kv,
    )
    assert legacy_sm.cutout_count == 0
    assert legacy_sm.relief_count == 0
    assert legacy_sm.backend_used == "native"

    for op in ("base_wall", "flange", "hem", "cutout", "jog", "bend_relief", "multi_flange"):
        sm = SheetMetalResult(
            document_name="Doc",
            body_name="Chassis",
            operation=op,  # type: ignore[arg-type]
            bend_allowance_mm=2.0,
            bend_count=1,
            cutout_count=2,
            relief_count=1,
            backend_used="sheetmetal_addon",
            verification=kv,
        )
        assert SheetMetalResult.model_validate_json(sm.model_dump_json()) == sm

    with pytest.raises(ValidationError):
        SheetMetalResult.model_validate({**legacy_sm.model_dump(), "operation": "unknown"})
    with pytest.raises(ValidationError):
        SheetMetalResult.model_validate({**legacy_sm.model_dump(), "backend_used": "auto"})
    with pytest.raises(ValidationError):
        SheetMetalResult.model_validate(
            {**legacy_sm.model_dump(), "bend_allowance_mm": float("nan")}
        )
    with pytest.raises(ValidationError):
        SheetMetalResult.model_validate({**legacy_sm.model_dump(), "extra": 1})

    bl = BendLine(edge_side="+X", x1=10.0, y1=0.0, x2=10.0, y2=50.0)
    assert bl.bend_direction == "UP"
    assert bl.bend_angle_deg is None
    bl2 = BendLine(
        edge_side="-X",
        x1=-5.0,
        y1=0.0,
        x2=-5.0,
        y2=50.0,
        bend_direction="DOWN",
        bend_angle_deg=45.0,
    )
    assert BendLine.model_validate_json(bl2.model_dump_json()) == bl2
    with pytest.raises(ValidationError):
        BendLine.model_validate({**bl.model_dump(), "bend_direction": "LEFT"})
    with pytest.raises(ValidationError):
        BendLine.model_validate({**bl.model_dump(), "x1": float("inf")})

    dxf = FlatPatternDxfResult(
        document_name="Doc",
        body_name="Chassis",
        output_path="/tmp/flat.dxf",
        size_bytes=512,
        flat_length_mm=120.0,
        flat_width_mm=60.0,
        bend_count=1,
        bend_lines=[bl],
    )
    assert dxf.cutout_count == 0
    assert dxf.relief_count == 0
    assert dxf.backend_used == "native"
    assert FlatPatternDxfResult.model_validate_json(dxf.model_dump_json()) == dxf
    with pytest.raises(ValidationError):
        FlatPatternDxfResult.model_validate({**dxf.model_dump(), "extra": True})

    caps = SheetMetalCapabilitiesResult(
        addon_installed=True,
        addon_version="0.7.4",
        available_modules=["SheetMetalCmd", "SheetMetalUnfolder"],
        supported_addon_operations=["export_flat_pattern_dxf", "flange", "hem"],
        native_operations=[
            "base_wall",
            "flange",
            "hem",
            "cutout",
            "jog",
            "bend_relief",
            "multi_flange",
        ],
        default_backend="native",
    )
    assert SheetMetalCapabilitiesResult.model_validate_json(caps.model_dump_json()) == caps
    with pytest.raises(ValidationError):
        SheetMetalCapabilitiesResult.model_validate(
            {**caps.model_dump(), "default_backend": "auto"}
        )
    with pytest.raises(ValidationError):
        SheetMetalCapabilitiesResult.model_validate({**caps.model_dump(), "extra": 1})

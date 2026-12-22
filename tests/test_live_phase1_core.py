"""Live headless FreeCAD integration tests for Phase 1 Batch 1 tools."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from automaton_freecad.bridge import FreeCADBridge
from automaton_freecad.discovery import discover_freecad_cmd
from automaton_freecad.protocol import (
    BoundingBoxResult,
    CreateSketchResult,
    DatumPlaneResult,
    DocumentSummary,
    EdgeInfo,
    FaceInfo,
    FeatureSummary,
    GeometryCheckResult,
    MassPropertiesResult,
    SaveDocumentResult,
    SketchSummary,
)


def _require_freecad() -> None:
    inst = discover_freecad_cmd()
    live_required = os.environ.get("AUTOMATON_FREECAD_LIVE_TESTS") == "1"
    if inst is None:
        if live_required:
            pytest.fail("AUTOMATON_FREECAD_LIVE_TESTS=1 is set, but FreeCADCmd could not be found.")
        pytest.skip("FreeCADCmd not installed (set AUTOMATON_FREECAD_LIVE_TESTS=1 to require).")


@pytest.mark.live_freecad
def test_fcstd_save_close_and_open_roundtrip(tmp_path: Path) -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "SaveRoundtrip"}))
        bridge.call(
            "extrude_box",
            {
                "length_mm": 50.0,
                "width_mm": 40.0,
                "height_mm": 30.0,
                "plane": "TopXY",
                "document_name": doc.name,
            },
        )
        fcstd_path = tmp_path / "part.FCStd"
        saved = SaveDocumentResult.model_validate(
            bridge.call("save_document", {"file_path": str(fcstd_path), "document_name": doc.name})
        )
        assert fcstd_path.is_file()
        assert saved.size_bytes > 100

        bridge.call("close_document", {"name": doc.name})
        reopened = DocumentSummary.model_validate(
            bridge.call("open_document", {"file_path": str(fcstd_path)})
        )
        mass = MassPropertiesResult.model_validate(
            bridge.call("get_mass_properties", {"document_name": reopened.name})
        )
        assert mass.volume_mm3 == pytest.approx(60000.0, rel=1e-5)
        bridge.call("close_document", {"name": reopened.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_datum_plane_and_multi_loop_sketch() -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(
            bridge.call("new_document", {"name": "DatumSketchDoc"})
        )
        dp = DatumPlaneResult.model_validate(
            bridge.call(
                "create_datum_plane",
                {
                    "base_plane": "TopXY",
                    "offset_mm": 25.0,
                    "angle_deg": 30.0,
                    "rotation_axis": "X",
                    "plane_name": "AngledPlane",
                    "document_name": doc.name,
                },
            )
        )
        assert dp.placement_origin_mm[2] == pytest.approx(25.0, abs=1e-5)
        assert abs(dp.normal[1]) == pytest.approx(0.5, abs=1e-4)

        sketch = CreateSketchResult.model_validate(
            bridge.call(
                "create_sketch",
                {
                    "plane": dp.plane_name,
                    "body_name": dp.body_name,
                    "sketch_name": "MultiLoopSketch",
                    "document_name": doc.name,
                    "shapes": [
                        {"kind": "rectangle", "width_mm": 40.0, "height_mm": 25.0},
                        {"kind": "circle", "radius_mm": 6.0},
                    ],
                },
            )
        )
        assert sketch.geometry_count == 5
        assert sketch.wire_count == 2
        assert sketch.all_wires_closed is True

        sketches = [
            SketchSummary.model_validate(s)
            for s in bridge.call(
                "list_sketches", {"body_name": dp.body_name, "document_name": doc.name}
            )
        ]
        assert any(s.name == sketch.sketch_name and s.all_wires_closed for s in sketches)
        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
@pytest.mark.parametrize(
    ("label", "shape_spec"),
    [
        ("rectangle", {"kind": "rectangle", "width_mm": 30.0, "height_mm": 20.0}),
        ("circle", {"kind": "circle", "radius_mm": 12.0}),
        (
            "ellipse",
            {
                "kind": "ellipse",
                "major_radius_mm": 15.0,
                "minor_radius_mm": 8.0,
                "angle_deg": 30.0,
            },
        ),
        (
            "polygon",
            {"kind": "polygon", "sides": 6, "radius_mm": 10.0, "rotation_deg": 15.0},
        ),
        (
            "slot",
            {"kind": "slot", "length_mm": 30.0, "width_mm": 10.0, "angle_deg": 45.0},
        ),
        (
            "spline",
            {
                "kind": "spline",
                "points_mm": [[0.0, 10.0], [10.0, 20.0], [20.0, 10.0], [10.0, 0.0]],
                "closed": True,
            },
        ),
        (
            "polyline",
            {
                "kind": "polyline",
                "points_mm": [[0.0, 0.0], [20.0, 0.0], [10.0, 15.0]],
                "closed": True,
            },
        ),
    ],
)
def test_all_seven_sketch_primitives_form_closed_wires(
    label: str, shape_spec: dict[str, object]
) -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": f"Sk_{label}"}))
        sketch = CreateSketchResult.model_validate(
            bridge.call(
                "create_sketch",
                {"shapes": [shape_spec], "sketch_name": f"Sk_{label}", "document_name": doc.name},
            )
        )
        assert sketch.wire_count == 1
        assert sketch.all_wires_closed is True
        assert "Invalid" not in sketch.state
        assert "Error" not in sketch.state
        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_inspection_suite_on_box() -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "InspectDoc"}))
        box = bridge.call(
            "extrude_box",
            {
                "length_mm": 20.0,
                "width_mm": 10.0,
                "height_mm": 5.0,
                "plane": "TopXY",
                "origin_mm": [0.0, 0.0, 0.0],
                "document_name": doc.name,
            },
        )
        body_name = box["body_name"]

        features = [
            FeatureSummary.model_validate(f)
            for f in bridge.call(
                "list_features", {"body_name": body_name, "document_name": doc.name}
            )
        ]
        assert any(
            f.type_id == "PartDesign::Pad" and f.is_tip and f.has_valid_shape for f in features
        )

        all_faces = [
            FaceInfo.model_validate(f)
            for f in bridge.call("query_faces", {"body_name": body_name, "document_name": doc.name})
        ]
        assert len(all_faces) == 6
        assert all(f.surface_type == "Plane" for f in all_faces)

        top_faces = [
            FaceInfo.model_validate(f)
            for f in bridge.call(
                "query_faces",
                {"body_name": body_name, "document_name": doc.name, "normal_axis": "+Z"},
            )
        ]
        assert len(top_faces) == 1
        assert top_faces[0].area_mm2 == pytest.approx(200.0, rel=1e-5)
        assert top_faces[0].centroid_mm[2] == pytest.approx(5.0, abs=1e-5)

        all_edges = [
            EdgeInfo.model_validate(e)
            for e in bridge.call("query_edges", {"body_name": body_name, "document_name": doc.name})
        ]
        assert len(all_edges) == 12
        assert all(e.curve_type == "Line" for e in all_edges)

        top_edges = [
            EdgeInfo.model_validate(e)
            for e in bridge.call(
                "query_edges", {"body_name": body_name, "document_name": doc.name, "z_mm": 5.0}
            )
        ]
        assert len(top_edges) == 4

        long_edges = [
            EdgeInfo.model_validate(e)
            for e in bridge.call(
                "query_edges",
                {"body_name": body_name, "document_name": doc.name, "min_length_mm": 15.0},
            )
        ]
        assert len(long_edges) == 4
        assert all(e.length_mm == pytest.approx(20.0, rel=1e-5) for e in long_edges)

        mass = MassPropertiesResult.model_validate(
            bridge.call(
                "get_mass_properties",
                {"body_name": body_name, "document_name": doc.name, "density_g_cm3": 2.7},
            )
        )
        assert mass.volume_mm3 == pytest.approx(1000.0, rel=1e-5)
        assert mass.mass_grams == pytest.approx(2.7, rel=1e-5)
        assert mass.center_of_mass_mm == pytest.approx([10.0, 5.0, 2.5], abs=1e-5)
        assert mass.principal_moments_mm5 == pytest.approx(
            [41666.6667, 35416.6667, 10416.6667], rel=1e-4
        )

        bbox = BoundingBoxResult.model_validate(
            bridge.call("get_bounding_box", {"body_name": body_name, "document_name": doc.name})
        )
        assert bbox.size_mm == pytest.approx([20.0, 10.0, 5.0], rel=1e-5)

        check = GeometryCheckResult.model_validate(
            bridge.call(
                "check_geometry",
                {"body_name": body_name, "document_name": doc.name, "run_bop_check": True},
            )
        )
        assert check.valid is True
        assert check.bop_errors == []
        assert check.feature_errors == []
        assert check.solid_count == 1
        assert check.face_count == 6
        assert check.edge_count == 12
        assert check.vertex_count == 8

        # Asymmetric L-shape: true principal moments differ from global diagonal inertia
        l_sk = bridge.call(
            "create_sketch",
            {
                "body_name": "LBody",
                "sketch_name": "LSk",
                "document_name": doc.name,
                "shapes": [
                    {
                        "kind": "polyline",
                        "closed": True,
                        "points_mm": [
                            [0.0, 0.0],
                            [20.0, 0.0],
                            [20.0, 5.0],
                            [5.0, 5.0],
                            [5.0, 15.0],
                            [0.0, 15.0],
                        ],
                    }
                ],
            },
        )
        bridge.call(
            "extrude_from_sketch",
            {
                "sketch_name": l_sk["sketch_name"],
                "length_mm": 5.0,
                "body_name": "LBody",
                "document_name": doc.name,
            },
        )
        l_mass = MassPropertiesResult.model_validate(
            bridge.call("get_mass_properties", {"body_name": "LBody", "document_name": doc.name})
        )
        assert l_mass.principal_moments_mm5 == pytest.approx([39062.5, 32812.5, 9375.0], rel=1e-3)

        # Non-XY extrude_box transforms world origin_mm into FrontXZ local frame
        xz_box = bridge.call(
            "extrude_box",
            {
                "length_mm": 12.0,
                "width_mm": 8.0,
                "height_mm": 6.0,
                "plane": "FrontXZ",
                "origin_mm": [10.0, 20.0, 30.0],
                "body_name": "XZBox",
                "document_name": doc.name,
            },
        )
        xz_bb = xz_box["verification"]["bounding_box_mm"]
        assert xz_bb["x_min"] == pytest.approx(10.0, abs=1e-3)
        assert xz_bb["y_min"] == pytest.approx(20.0, abs=1e-3) or xz_bb["y_max"] == pytest.approx(
            20.0, abs=1e-3
        )
        assert xz_bb["z_min"] == pytest.approx(30.0, abs=1e-3)

        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()

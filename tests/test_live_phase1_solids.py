"""Live headless FreeCAD tests for Phase 1 Batch 2 solids, dress-ups, 3MF & viewport."""

from __future__ import annotations

import math
import os
import struct
import zlib
from pathlib import Path

import pytest

from automaton_freecad.bridge import FreeCADBridge
from automaton_freecad.discovery import discover_freecad_cmd
from automaton_freecad.protocol import (
    BridgeError,
    DocumentSummary,
    ExportModelResult,
    FaceInfo,
    FeatureOperationResult,
    GeometryCheckResult,
    ViewportCaptureResult,
)


def _assert_png_has_shaded_geometry(
    png_path: Path, bg_rgb: tuple[int, int, int] = (245, 247, 250)
) -> None:
    data = png_path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos = 8
    width = 0
    height = 0
    idat = bytearray()
    while pos < len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        tag = data[pos + 4 : pos + 8]
        payload = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height = struct.unpack(">II", payload[:8])
        elif tag == b"IDAT":
            idat.extend(payload)
        elif tag == b"IEND":
            break
    raw = zlib.decompress(bytes(idat))
    stride = width * 3 + 1
    non_bg = 0
    distinct_colors: set[tuple[int, int, int]] = set()
    for y in range(height):
        row = raw[y * stride + 1 : (y + 1) * stride]
        for x in range(0, len(row), 3):
            px = (row[x], row[x + 1], row[x + 2])
            if px != bg_rgb:
                non_bg += 1
                distinct_colors.add(px)
    frac = non_bg / (width * height)
    assert 0.05 < frac < 0.95, f"Unexpected foreground coverage: {frac:.3f}"
    assert len(distinct_colors) >= 3, f"Expected shaded colors, got {len(distinct_colors)}"


def _require_freecad() -> None:
    inst = discover_freecad_cmd()
    live_required = os.environ.get("AUTOMATON_FREECAD_LIVE_TESTS") == "1"
    if inst is None:
        if live_required:
            pytest.fail("AUTOMATON_FREECAD_LIVE_TESTS=1 is set, but FreeCADCmd could not be found.")
        pytest.skip("FreeCADCmd not installed (set AUTOMATON_FREECAD_LIVE_TESTS=1 to require).")


@pytest.mark.live_freecad
def test_cylinder_and_concentric_bore_cut() -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "CylDoc"}))
        cyl = FeatureOperationResult.model_validate(
            bridge.call(
                "extrude_cylinder",
                {"radius_mm": 10.0, "height_mm": 20.0, "document_name": doc.name},
            )
        )
        assert cyl.verification.valid is True
        assert cyl.verification.volume_mm3 == pytest.approx(math.pi * 100.0 * 20.0, rel=1e-4)

        bore = FeatureOperationResult.model_validate(
            bridge.call(
                "extrude_cylinder",
                {
                    "radius_mm": 5.0,
                    "height_mm": 20.0,
                    "offset_mm": 20.0,
                    "cut": True,
                    "body_name": cyl.body_name,
                    "document_name": doc.name,
                },
            )
        )
        assert bore.verification.valid is True
        assert bore.verification.volume_mm3 == pytest.approx(
            math.pi * (100.0 - 25.0) * 20.0, rel=1e-4
        )

        # Off-part missed cut must fail delta verification and roll back cleanly
        with pytest.raises(BridgeError):
            bridge.call(
                "extrude_cylinder",
                {
                    "radius_mm": 3.0,
                    "height_mm": 5.0,
                    "center_mm": [200.0, 200.0],
                    "offset_mm": 20.0,
                    "cut": True,
                    "body_name": cyl.body_name,
                    "document_name": doc.name,
                },
            )
        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_extrude_from_sketch_pad_and_pocket() -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "SkPadDoc"}))
        sk = bridge.call(
            "create_sketch",
            {
                "sketch_name": "PlateSk",
                "document_name": doc.name,
                "shapes": [
                    {"kind": "rectangle", "width_mm": 40.0, "height_mm": 30.0},
                    {"kind": "circle", "radius_mm": 5.0},
                ],
            },
        )
        pad = FeatureOperationResult.model_validate(
            bridge.call(
                "extrude_from_sketch",
                {
                    "sketch_name": sk["sketch_name"],
                    "length_mm": 10.0,
                    "body_name": sk["body_name"],
                    "document_name": doc.name,
                },
            )
        )
        expected_pad = (40.0 * 30.0 - math.pi * 25.0) * 10.0
        assert pad.verification.valid is True
        assert pad.verification.volume_mm3 == pytest.approx(expected_pad, rel=1e-4)

        cut_sk = bridge.call(
            "create_sketch",
            {
                "sketch_name": "CutSk",
                "offset_mm": 10.0,
                "body_name": sk["body_name"],
                "document_name": doc.name,
                "shapes": [
                    {"kind": "circle", "radius_mm": 3.0, "center_mm": [12.0, 0.0]},
                ],
            },
        )
        pocket = FeatureOperationResult.model_validate(
            bridge.call(
                "extrude_from_sketch",
                {
                    "sketch_name": cut_sk["sketch_name"],
                    "cut": True,
                    "extent_type": "ThroughAll",
                    "body_name": sk["body_name"],
                    "document_name": doc.name,
                },
            )
        )
        assert pocket.verification.valid is True
        assert pocket.verification.volume_mm3 == pytest.approx(
            expected_pad - math.pi * 9.0 * 10.0, rel=1e-4
        )
        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_revolve_loft_and_sweep() -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "RLS_Doc"}))

        # 1. Revolve ring (R=5..15, H=10 -> 2000*pi)
        sk_rev = bridge.call(
            "create_sketch",
            {
                "plane": "FrontXZ",
                "body_name": "RevBody",
                "sketch_name": "RingSk",
                "document_name": doc.name,
                "shapes": [
                    {
                        "kind": "polyline",
                        "closed": True,
                        "points_mm": [[5.0, 0.0], [15.0, 0.0], [15.0, 10.0], [5.0, 10.0]],
                    }
                ],
            },
        )
        rev = FeatureOperationResult.model_validate(
            bridge.call(
                "revolve_profile",
                {
                    "sketch_name": sk_rev["sketch_name"],
                    "axis": "Z",
                    "angle_deg": 360.0,
                    "body_name": "RevBody",
                    "document_name": doc.name,
                },
            )
        )
        assert rev.verification.valid is True
        assert rev.verification.volume_mm3 == pytest.approx(2000.0 * math.pi, rel=1e-4)

        # 2. Loft frustum (R=15 -> 8, H=30)
        s1 = bridge.call(
            "create_sketch",
            {
                "body_name": "LoftBody",
                "sketch_name": "BaseCircle",
                "document_name": doc.name,
                "shapes": [{"kind": "circle", "radius_mm": 15.0}],
            },
        )
        s2 = bridge.call(
            "create_sketch",
            {
                "body_name": "LoftBody",
                "sketch_name": "TopCircle",
                "offset_mm": 30.0,
                "document_name": doc.name,
                "shapes": [{"kind": "circle", "radius_mm": 8.0}],
            },
        )
        loft = FeatureOperationResult.model_validate(
            bridge.call(
                "loft_profiles",
                {
                    "sketch_names": [s1["sketch_name"], s2["sketch_name"]],
                    "body_name": "LoftBody",
                    "document_name": doc.name,
                },
            )
        )
        expected_loft = (1.0 / 3.0) * math.pi * 30.0 * (15.0**2 + 15.0 * 8.0 + 8.0**2)
        assert loft.verification.valid is True
        assert loft.verification.volume_mm3 == pytest.approx(expected_loft, rel=1e-3)

        # 3. Sweep circle R=3 along L-path of length 40
        sp_prof = bridge.call(
            "create_sketch",
            {
                "plane": "TopXY",
                "body_name": "SweepBody",
                "sketch_name": "TubeProf",
                "document_name": doc.name,
                "shapes": [{"kind": "circle", "radius_mm": 3.0}],
            },
        )
        sp_path = bridge.call(
            "create_sketch",
            {
                "plane": "FrontXZ",
                "body_name": "SweepBody",
                "sketch_name": "TubePath",
                "document_name": doc.name,
                "shapes": [
                    {
                        "kind": "polyline",
                        "closed": False,
                        "points_mm": [[0.0, 0.0], [0.0, 20.0], [20.0, 20.0]],
                    }
                ],
            },
        )
        sweep = FeatureOperationResult.model_validate(
            bridge.call(
                "sweep_profile",
                {
                    "profile_sketch": sp_prof["sketch_name"],
                    "path_sketch": sp_path["sketch_name"],
                    "body_name": "SweepBody",
                    "document_name": doc.name,
                },
            )
        )
        assert sweep.verification.valid is True
        assert sweep.verification.volume_mm3 > 500.0
        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_hole_fillet_chamfer_shell_and_draft() -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "DressUpDoc"}))

        # 1. Counterbored hole: 40x30x15 - (pi*4^2*11 + pi*7^2*4)
        hb = bridge.call(
            "extrude_box",
            {
                "length_mm": 40.0,
                "width_mm": 30.0,
                "height_mm": 15.0,
                "body_name": "HoleBody",
                "document_name": doc.name,
            },
        )
        hole = FeatureOperationResult.model_validate(
            bridge.call(
                "create_hole",
                {
                    "diameter_mm": 8.0,
                    "through_all": True,
                    "cut_type": "Counterbore",
                    "cut_diameter_mm": 14.0,
                    "cut_depth_mm": 4.0,
                    "center_mm": [20.0, 15.0],
                    "offset_mm": 15.0,
                    "body_name": hb["body_name"],
                    "document_name": doc.name,
                },
            )
        )
        expected_hole_vol = 18000.0 - (math.pi * 16.0 * 11.0 + math.pi * 49.0 * 4.0)
        assert hole.verification.valid is True
        assert hole.verification.volume_mm3 == pytest.approx(expected_hole_vol, rel=1e-4)

        # 2. Fillet + Chamfer on clean box
        fb = bridge.call(
            "extrude_box",
            {
                "length_mm": 40.0,
                "width_mm": 30.0,
                "height_mm": 20.0,
                "body_name": "FilletBody",
                "document_name": doc.name,
            },
        )
        fillet = FeatureOperationResult.model_validate(
            bridge.call(
                "fillet_edges",
                {
                    "radius_mm": 2.0,
                    "edge_names": ["Edge1"],
                    "body_name": fb["body_name"],
                    "document_name": doc.name,
                },
            )
        )
        assert fillet.verification.valid is True
        assert fillet.verification.volume_mm3 < 24000.0

        chamfer = FeatureOperationResult.model_validate(
            bridge.call(
                "chamfer_edges",
                {
                    "size_mm": 1.5,
                    "edge_names": ["Edge3"],
                    "body_name": fb["body_name"],
                    "document_name": doc.name,
                },
            )
        )
        assert chamfer.verification.valid is True
        assert chamfer.verification.volume_mm3 < fillet.verification.volume_mm3
        chk = GeometryCheckResult.model_validate(
            bridge.call(
                "check_geometry",
                {"body_name": fb["body_name"], "document_name": doc.name, "run_bop_check": True},
            )
        )
        assert chk.valid is True

        # 3. Shell (inward 2 mm removing +Z face of 40x30x20 box -> 7152 mm^3)
        sb = bridge.call(
            "extrude_box",
            {
                "length_mm": 40.0,
                "width_mm": 30.0,
                "height_mm": 20.0,
                "body_name": "ShellBody",
                "document_name": doc.name,
            },
        )
        top_faces = [
            FaceInfo.model_validate(f)
            for f in bridge.call(
                "query_faces",
                {"body_name": sb["body_name"], "document_name": doc.name, "normal_axis": "+Z"},
            )
        ]
        shell = FeatureOperationResult.model_validate(
            bridge.call(
                "shell_body",
                {
                    "thickness_mm": 2.0,
                    "face_names": [top_faces[0].name],
                    "inward": True,
                    "body_name": sb["body_name"],
                    "document_name": doc.name,
                },
            )
        )
        assert shell.verification.valid is True
        assert shell.verification.volume_mm3 == pytest.approx(7152.0, rel=1e-4)

        # 4. Draft 5 deg on 4 side faces relative to bottom face
        db = bridge.call(
            "extrude_box",
            {
                "length_mm": 40.0,
                "width_mm": 30.0,
                "height_mm": 20.0,
                "body_name": "DraftBody",
                "document_name": doc.name,
            },
        )
        all_faces = [
            FaceInfo.model_validate(f)
            for f in bridge.call(
                "query_faces", {"body_name": db["body_name"], "document_name": doc.name}
            )
        ]
        bot_face = next(f.name for f in all_faces if f.normal[2] < -0.99)
        side_faces = [f.name for f in all_faces if abs(f.normal[2]) < 0.1]
        draft = FeatureOperationResult.model_validate(
            bridge.call(
                "add_draft",
                {
                    "angle_deg": 5.0,
                    "face_names": side_faces,
                    "neutral_plane_face": bot_face,
                    "body_name": db["body_name"],
                    "document_name": doc.name,
                },
            )
        )
        assert draft.verification.valid is True
        assert draft.verification.volume_mm3 < 24000.0
        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_patterns_mirror_and_boolean() -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "PatBoolDoc"}))

        # 1. Circular pattern: 6 pins on R=40 disk
        disk = FeatureOperationResult.model_validate(
            bridge.call(
                "extrude_cylinder",
                {
                    "radius_mm": 40.0,
                    "height_mm": 5.0,
                    "body_name": "PolarBody",
                    "document_name": doc.name,
                },
            )
        )
        v_base = disk.verification.volume_mm3
        pin = FeatureOperationResult.model_validate(
            bridge.call(
                "extrude_cylinder",
                {
                    "radius_mm": 3.0,
                    "height_mm": 10.0,
                    "center_mm": [25.0, 0.0],
                    "offset_mm": 5.0,
                    "body_name": "PolarBody",
                    "document_name": doc.name,
                },
            )
        )
        v_one = pin.verification.volume_mm3
        polar = FeatureOperationResult.model_validate(
            bridge.call(
                "circular_pattern",
                {
                    "occurrences": 6,
                    "axis": "Z",
                    "angle_deg": 360.0,
                    "feature_names": [pin.feature_name],
                    "body_name": "PolarBody",
                    "document_name": doc.name,
                },
            )
        )
        assert polar.verification.valid is True
        assert polar.verification.volume_mm3 == pytest.approx(
            v_base + 6.0 * (v_one - v_base), rel=1e-4
        )

        # 2. Linear pattern: 3 through-holes along X
        plate = bridge.call(
            "extrude_box",
            {
                "length_mm": 60.0,
                "width_mm": 20.0,
                "height_mm": 5.0,
                "origin_mm": [0.0, -10.0, 0.0],
                "body_name": "LinBody",
                "document_name": doc.name,
            },
        )
        v2_base = plate["verification"]["volume_mm3"]
        hole_sk = bridge.call(
            "create_sketch",
            {
                "sketch_name": "LinHoleSk",
                "offset_mm": 5.0,
                "body_name": "LinBody",
                "document_name": doc.name,
                "shapes": [{"kind": "circle", "radius_mm": 2.0, "center_mm": [10.0, 0.0]}],
            },
        )
        pk = FeatureOperationResult.model_validate(
            bridge.call(
                "extrude_from_sketch",
                {
                    "sketch_name": hole_sk["sketch_name"],
                    "cut": True,
                    "extent_type": "ThroughAll",
                    "body_name": "LinBody",
                    "document_name": doc.name,
                },
            )
        )
        v2_one = pk.verification.volume_mm3
        lin = FeatureOperationResult.model_validate(
            bridge.call(
                "linear_pattern",
                {
                    "occurrences": 3,
                    "length_mm": 40.0,
                    "axis": "X",
                    "feature_names": [pk.feature_name],
                    "body_name": "LinBody",
                    "document_name": doc.name,
                },
            )
        )
        assert lin.verification.valid is True
        assert lin.verification.volume_mm3 == pytest.approx(
            v2_base - 3.0 * (v2_base - v2_one), rel=1e-4
        )

        # 3. Mirror boss across RightYZ
        plate3 = bridge.call(
            "extrude_box",
            {
                "length_mm": 40.0,
                "width_mm": 20.0,
                "height_mm": 5.0,
                "origin_mm": [-20.0, -10.0, 0.0],
                "body_name": "MirBody",
                "document_name": doc.name,
            },
        )
        v3_base = plate3["verification"]["volume_mm3"]
        boss = FeatureOperationResult.model_validate(
            bridge.call(
                "extrude_cylinder",
                {
                    "radius_mm": 3.0,
                    "height_mm": 8.0,
                    "center_mm": [12.0, 0.0],
                    "offset_mm": 5.0,
                    "body_name": "MirBody",
                    "document_name": doc.name,
                },
            )
        )
        v3_one = boss.verification.volume_mm3
        mir = FeatureOperationResult.model_validate(
            bridge.call(
                "mirror_features",
                {
                    "mirror_plane": "RightYZ",
                    "feature_names": [boss.feature_name],
                    "body_name": "MirBody",
                    "document_name": doc.name,
                },
            )
        )
        assert mir.verification.valid is True
        assert mir.verification.volume_mm3 == pytest.approx(
            v3_base + 2.0 * (v3_one - v3_base), rel=1e-4
        )

        # 4. Boolean Cut: 20x20x20 - 10x10x20 = 6000 mm^3
        bridge.call(
            "extrude_box",
            {
                "length_mm": 20.0,
                "width_mm": 20.0,
                "height_mm": 20.0,
                "body_name": "BoolBase",
                "document_name": doc.name,
            },
        )
        bridge.call(
            "extrude_box",
            {
                "length_mm": 10.0,
                "width_mm": 10.0,
                "height_mm": 20.0,
                "body_name": "BoolTool",
                "document_name": doc.name,
            },
        )
        bcut = FeatureOperationResult.model_validate(
            bridge.call(
                "boolean_bodies",
                {
                    "base_body": "BoolBase",
                    "tool_bodies": ["BoolTool"],
                    "operation": "Cut",
                    "document_name": doc.name,
                },
            )
        )
        assert bcut.verification.valid is True
        assert bcut.verification.volume_mm3 == pytest.approx(6000.0, rel=1e-4)

        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_export_3mf_and_capture_viewport_png(tmp_path: Path) -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "RenderDoc"}))
        cyl = FeatureOperationResult.model_validate(
            bridge.call(
                "extrude_cylinder",
                {"radius_mm": 18.0, "height_mm": 25.0, "document_name": doc.name},
            )
        )
        path_3mf = tmp_path / "part.3mf"
        exp = ExportModelResult.model_validate(
            bridge.call(
                "export_model",
                {
                    "output_path": str(path_3mf),
                    "document_name": doc.name,
                    "object_name": cyl.body_name,
                },
            )
        )
        assert exp.format == "3mf"
        assert exp.size_bytes > 500
        assert path_3mf.read_bytes()[:4] == b"PK\x03\x04"

        path_png = tmp_path / "iso.png"
        shot = ViewportCaptureResult.model_validate(
            bridge.call(
                "capture_viewport",
                {
                    "output_path": str(path_png),
                    "view": "isometric",
                    "width": 400,
                    "height": 300,
                    "body_name": cyl.body_name,
                    "document_name": doc.name,
                },
            )
        )
        assert shot.view == "isometric"
        assert shot.size_bytes > 500
        assert shot.triangle_count >= 12
        _assert_png_has_shaded_geometry(path_png)
        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()

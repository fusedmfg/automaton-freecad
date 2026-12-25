"""Live headless FreeCAD integration tests for Phase 4 feature lifecycle & multi-body tools."""

from __future__ import annotations

import math
import os
import subprocess
from pathlib import Path

import pytest

from automaton_freecad.bridge import FreeCADBridge
from automaton_freecad.discovery import discover_freecad_cmd
from automaton_freecad.protocol import (
    BodyTransformResult,
    BridgeError,
    DeleteFeatureResult,
    DocumentSummary,
    ExportModelResult,
    ExtrudeBoxResult,
    FeatureOperationResult,
    FeatureSummary,
    MassPropertiesResult,
    RenameFeatureResult,
    SaveDocumentResult,
    SplitBodyResult,
    SuppressFeatureResult,
)


def _require_freecad() -> None:
    inst = discover_freecad_cmd()
    live_required = os.environ.get("AUTOMATON_FREECAD_LIVE_TESTS") == "1"
    if inst is None:
        if live_required:
            pytest.fail("AUTOMATON_FREECAD_LIVE_TESTS=1 is set, but FreeCADCmd could not be found.")
        pytest.skip("FreeCADCmd not installed (set AUTOMATON_FREECAD_LIVE_TESTS=1 to require).")


def _build_box_with_hole_and_fillet(bridge: FreeCADBridge, doc_name: str) -> tuple[str, str, str]:
    """Create 40x30x20 box -> through hole r=5 -> fillet Edge1 r=2."""
    box = ExtrudeBoxResult.model_validate(
        bridge.call(
            "extrude_box",
            {
                "length_mm": 40.0,
                "width_mm": 30.0,
                "height_mm": 20.0,
                "plane": "TopXY",
                "document_name": doc_name,
            },
        )
    )
    hole = FeatureOperationResult.model_validate(
        bridge.call(
            "extrude_cylinder",
            {
                "radius_mm": 5.0,
                "height_mm": 20.0,
                "plane": "TopXY",
                "center_mm": [20.0, 15.0],
                "cut": True,
                "reversed": True,
                "body_name": box.body_name,
                "document_name": doc_name,
            },
        )
    )
    fillet = FeatureOperationResult.model_validate(
        bridge.call(
            "fillet_edges",
            {
                "edge_names": ["Edge1"],
                "radius_mm": 2.0,
                "body_name": box.body_name,
                "document_name": doc_name,
            },
        )
    )
    return box.feature_name, hole.feature_name, fillet.feature_name


@pytest.mark.live_freecad
def test_feature_suppression_and_rollback() -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "SuppressDoc"}))
        pad_name, hole_name, fillet_name = _build_box_with_hole_and_fillet(bridge, doc.name)
        vol_hole = 24000.0 - (math.pi * 25.0 * 20.0)
        mass_init = MassPropertiesResult.model_validate(
            bridge.call("get_mass_properties", {"document_name": doc.name})
        )
        assert mass_init.volume_mm3 < vol_hole

        # Suppress fillet -> volume restores exact pocketed box volume.
        sup_f = SuppressFeatureResult.model_validate(
            bridge.call(
                "set_feature_suppressed",
                {"feature_name": fillet_name, "suppressed": True, "document_name": doc.name},
            )
        )
        assert sup_f.suppressed is True
        assert sup_f.body_state.volume_mm3 == pytest.approx(vol_hole, rel=1e-4)

        feats = [
            FeatureSummary.model_validate(f)
            for f in bridge.call("list_features", {"document_name": doc.name})
        ]
        by_name = {f.name: f for f in feats}
        assert by_name[fillet_name].suppressed is True
        assert by_name[hole_name].suppressed is False

        # Unsuppress fillet -> exact initial volume restored.
        unsup_f = SuppressFeatureResult.model_validate(
            bridge.call(
                "set_feature_suppressed",
                {"feature_name": fillet_name, "suppressed": False, "document_name": doc.name},
            )
        )
        assert unsup_f.suppressed is False
        assert unsup_f.body_state.volume_mm3 == pytest.approx(mass_init.volume_mm3, rel=1e-5)

        # Suppress hole while fillet remains active -> volume jumps above pocketed volume.
        sup_h = SuppressFeatureResult.model_validate(
            bridge.call(
                "set_feature_suppressed",
                {"feature_name": hole_name, "suppressed": True, "document_name": doc.name},
            )
        )
        assert sup_h.body_state.volume_mm3 > vol_hole + 1000.0

        # Suppressing base Pad must fail and roll back cleanly.
        with pytest.raises(BridgeError, match=r"Cannot suppress base feature|Tip shape is empty"):
            bridge.call(
                "set_feature_suppressed",
                {"feature_name": pad_name, "suppressed": True, "document_name": doc.name},
            )
        feats_after = [
            FeatureSummary.model_validate(f)
            for f in bridge.call("list_features", {"document_name": doc.name})
        ]
        assert {f.name: f for f in feats_after}[pad_name].suppressed is False

        # Suppressing a Sketch (unsupported) must fail loudly.
        with pytest.raises(BridgeError, match="does not support PartDesign suppression"):
            bridge.call(
                "set_feature_suppressed",
                {"feature_name": "Sketch", "suppressed": True, "document_name": doc.name},
            )

        bridge.call("close_document", {"name": doc.name})

        # Dedicated H1 regression test: Pad -> Pocket (no Fillet!) suppressing Pad must fail loudly.
        doc2 = DocumentSummary.model_validate(
            bridge.call("new_document", {"name": "SuppressBaseNoFillet"})
        )
        b2 = ExtrudeBoxResult.model_validate(
            bridge.call(
                "extrude_box",
                {
                    "length_mm": 40.0,
                    "width_mm": 30.0,
                    "height_mm": 20.0,
                    "plane": "TopXY",
                    "document_name": doc2.name,
                },
            )
        )
        bridge.call(
            "extrude_cylinder",
            {
                "radius_mm": 5.0,
                "height_mm": 20.0,
                "plane": "TopXY",
                "center_mm": [20.0, 15.0],
                "cut": True,
                "reversed": True,
                "body_name": b2.body_name,
                "document_name": doc2.name,
            },
        )
        with pytest.raises(BridgeError, match="Cannot suppress base feature"):
            bridge.call(
                "set_feature_suppressed",
                {"feature_name": b2.feature_name, "suppressed": True, "document_name": doc2.name},
            )
        mass2 = MassPropertiesResult.model_validate(
            bridge.call("get_mass_properties", {"document_name": doc2.name})
        )
        assert mass2.volume_mm3 == pytest.approx(vol_hole, rel=1e-4)
        bridge.call("close_document", {"name": doc2.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_feature_deletion_rewiring_and_guards() -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "DeleteDoc"}))
        pad_name, hole_name, fillet_name = _build_box_with_hole_and_fillet(bridge, doc.name)
        vol_hole = 24000.0 - (math.pi * 25.0 * 20.0)

        # Deleting middle hole while fillet references its edge must fail and roll back.
        with pytest.raises(BridgeError, match=r"Recompute|Invalid"):
            bridge.call(
                "delete_feature",
                {"feature_name": hole_name, "document_name": doc.name},
            )
        feats_check = [
            FeatureSummary.model_validate(f)
            for f in bridge.call("list_features", {"document_name": doc.name})
        ]
        assert hole_name in {f.name for f in feats_check}

        # Deleting tip fillet updates Tip -> hole and restores exact hole volume.
        del_tip = DeleteFeatureResult.model_validate(
            bridge.call(
                "delete_feature",
                {"feature_name": fillet_name, "document_name": doc.name},
            )
        )
        assert del_tip.deleted_features == [fillet_name]
        assert del_tip.new_tip == hole_name
        assert del_tip.body_state is not None
        assert del_tip.body_state.volume_mm3 == pytest.approx(vol_hole, rel=1e-4)

        # Add a second hole so hole1 is now in the middle of Pad -> hole1 -> hole2.
        hole2 = FeatureOperationResult.model_validate(
            bridge.call(
                "extrude_cylinder",
                {
                    "radius_mm": 3.0,
                    "height_mm": 20.0,
                    "plane": "TopXY",
                    "center_mm": [8.0, 15.0],
                    "cut": True,
                    "reversed": True,
                    "document_name": doc.name,
                },
            )
        )
        del_mid = DeleteFeatureResult.model_validate(
            bridge.call(
                "delete_feature",
                {
                    "feature_name": hole_name,
                    "delete_profile_sketch": True,
                    "document_name": doc.name,
                },
            )
        )
        assert hole_name in del_mid.deleted_features
        assert len(del_mid.deleted_features) == 2
        assert del_mid.new_tip == hole2.feature_name
        expected_after_mid = 24000.0 - (math.pi * 9.0 * 20.0)
        assert del_mid.body_state is not None
        assert del_mid.body_state.volume_mm3 == pytest.approx(expected_after_mid, rel=1e-4)

        # Deleting in-use sketch, protected origin plane, or body itself must fail loudly.
        with pytest.raises(BridgeError, match="while referenced by"):
            bridge.call("delete_feature", {"feature_name": "Sketch", "document_name": doc.name})
        with pytest.raises(BridgeError, match="protected origin object"):
            bridge.call("delete_feature", {"feature_name": "XY_Plane", "document_name": doc.name})
        with pytest.raises(BridgeError, match="not a feature inside a body"):
            bridge.call("delete_feature", {"feature_name": "Body", "document_name": doc.name})

        # Deleting a feature referenced by LinearPattern.Originals must fail cleanly (C1 & H2).
        boss = FeatureOperationResult.model_validate(
            bridge.call(
                "extrude_cylinder",
                {
                    "radius_mm": 2.0,
                    "height_mm": 5.0,
                    "plane": "TopXY",
                    "offset_mm": 20.0,
                    "center_mm": [10.0, 5.0],
                    "document_name": doc.name,
                },
            )
        )
        pat = FeatureOperationResult.model_validate(
            bridge.call(
                "linear_pattern",
                {
                    "feature_names": [boss.feature_name],
                    "axis": "X",
                    "length_mm": 20.0,
                    "occurrences": 3,
                    "document_name": doc.name,
                },
            )
        )
        with pytest.raises(BridgeError, match="Originals"):
            bridge.call(
                "delete_feature",
                {"feature_name": boss.feature_name, "document_name": doc.name},
            )
        with pytest.raises(BridgeError, match="active pattern feature"):
            bridge.call(
                "set_feature_suppressed",
                {"feature_name": boss.feature_name, "suppressed": True, "document_name": doc.name},
            )
        assert pat.verification.valid is True
        assert pad_name == "Pad"

        # Deleting the sole remaining BaseFeature on a scaled body must fail loudly (M1).
        sc = BodyTransformResult.model_validate(
            bridge.call(
                "scale_body",
                {
                    "scale_x": 1.5,
                    "body_name": "Body",
                    "new_body_name": "ScaledGuard",
                    "document_name": doc.name,
                },
            )
        )
        scaled_feats = [
            FeatureSummary.model_validate(f)
            for f in bridge.call(
                "list_features", {"body_name": sc.body_name, "document_name": doc.name}
            )
        ]
        fb_name = next(f.name for f in scaled_feats if f.type_id == "PartDesign::FeatureBase")
        with pytest.raises(BridgeError, match="FeatureBase"):
            bridge.call(
                "delete_feature",
                {"feature_name": fb_name, "body_name": sc.body_name, "document_name": doc.name},
            )

        # Multi-body list_features() must not leak internal *_Shape Part::Feature helpers (M2).
        doc_feats = [
            FeatureSummary.model_validate(f)
            for f in bridge.call("list_features", {"document_name": doc.name})
        ]
        assert not any(f.name.endswith("_Shape") for f in doc_feats)

        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_feature_rename() -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "RenameDoc"}))
        box = ExtrudeBoxResult.model_validate(
            bridge.call(
                "extrude_box",
                {"length_mm": 20.0, "width_mm": 10.0, "height_mm": 5.0, "document_name": doc.name},
            )
        )
        ren = RenameFeatureResult.model_validate(
            bridge.call(
                "rename_feature",
                {
                    "feature_name": box.feature_name,
                    "new_label": "MainHousing",
                    "document_name": doc.name,
                },
            )
        )
        assert ren.name == box.feature_name
        assert ren.old_label == box.feature_name
        assert ren.new_label == "MainHousing"
        assert ren.body_name == box.body_name

        feats = [
            FeatureSummary.model_validate(f)
            for f in bridge.call("list_features", {"document_name": doc.name})
        ]
        assert {f.name: f.label for f in feats}[box.feature_name] == "MainHousing"

        with pytest.raises(BridgeError, match="must not be empty"):
            bridge.call(
                "rename_feature",
                {"feature_name": box.feature_name, "new_label": "   ", "document_name": doc.name},
            )

        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_scale_body_uniform_nonuniform_and_persistence(tmp_path: Path) -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "ScaleDoc"}))
        ExtrudeBoxResult.model_validate(
            bridge.call(
                "extrude_box",
                {
                    "length_mm": 40.0,
                    "width_mm": 30.0,
                    "height_mm": 20.0,
                    "document_name": doc.name,
                },
            )
        )

        # Uniform 2x scale about origin -> 8x volume, 2x extents.
        sc_u = BodyTransformResult.model_validate(
            bridge.call(
                "scale_body",
                {
                    "scale_x": 2.0,
                    "body_name": "Body",
                    "new_body_name": "ScaledUniform",
                    "document_name": doc.name,
                },
            )
        )
        assert sc_u.operation == "scale"
        assert sc_u.body_state.volume_mm3 == pytest.approx(24000.0 * 8.0, rel=1e-5)
        assert sc_u.body_state.bounding_box_mm.x_max == pytest.approx(80.0, abs=1e-4)

        # Non-uniform scale about box center [20, 15, 10] -> vol * 1.5, center preserved.
        sc_n = BodyTransformResult.model_validate(
            bridge.call(
                "scale_body",
                {
                    "scale_x": 2.0,
                    "scale_y": 1.5,
                    "scale_z": 0.5,
                    "center_mm": [20.0, 15.0, 10.0],
                    "body_name": "Body",
                    "new_body_name": "ScaledNonUnif",
                    "document_name": doc.name,
                },
            )
        )
        assert sc_n.body_state.volume_mm3 == pytest.approx(24000.0 * 1.5, rel=1e-4)
        bb = sc_n.body_state.bounding_box_mm
        assert (bb.x_min, bb.x_max) == (
            pytest.approx(-20.0, abs=1e-4),
            pytest.approx(60.0, abs=1e-4),
        )
        assert (bb.y_min, bb.y_max) == (
            pytest.approx(-7.5, abs=1e-4),
            pytest.approx(37.5, abs=1e-4),
        )
        assert (bb.z_min, bb.z_max) == (pytest.approx(5.0, abs=1e-4), pytest.approx(15.0, abs=1e-4))

        # Invalid arguments rejected.
        with pytest.raises(BridgeError, match="strictly positive"):
            bridge.call(
                "scale_body",
                {"scale_x": -1.0, "body_name": "Body", "document_name": doc.name},
            )
        with pytest.raises(BridgeError, match="both scale_y and scale_z"):
            bridge.call(
                "scale_body",
                {"scale_x": 2.0, "scale_y": 1.5, "body_name": "Body", "document_name": doc.name},
            )
        with pytest.raises(BridgeError, match="already exists"):
            bridge.call(
                "scale_body",
                {
                    "scale_x": 2.0,
                    "body_name": "Body",
                    "new_body_name": "ScaledUniform",
                    "document_name": doc.name,
                },
            )
        with pytest.raises(BridgeError, match="Invalid new_body_name"):
            bridge.call(
                "scale_body",
                {
                    "scale_x": 2.0,
                    "body_name": "Body",
                    "new_body_name": "Bad Name",
                    "document_name": doc.name,
                },
            )

        fcstd_path = tmp_path / "scaled.FCStd"
        saved = SaveDocumentResult.model_validate(
            bridge.call("save_document", {"file_path": str(fcstd_path), "document_name": doc.name})
        )
        assert saved.size_bytes > 100
        bridge.call("close_document", {"name": doc.name})

        reopened = DocumentSummary.model_validate(
            bridge.call("open_document", {"file_path": str(fcstd_path)})
        )
        mass_r = MassPropertiesResult.model_validate(
            bridge.call(
                "get_mass_properties",
                {"body_name": "ScaledNonUnif", "document_name": reopened.name},
            )
        )
        assert mass_r.volume_mm3 == pytest.approx(24000.0 * 1.5, rel=1e-4)
        bridge.call("close_document", {"name": reopened.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_mirror_body_and_followup_partdesign_cut() -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "MirrorDoc"}))
        ExtrudeBoxResult.model_validate(
            bridge.call(
                "extrude_box",
                {
                    "length_mm": 40.0,
                    "width_mm": 30.0,
                    "height_mm": 20.0,
                    "document_name": doc.name,
                },
            )
        )

        # Mirror across RightYZ (x=0) -> x in [-40, 0].
        m1 = BodyTransformResult.model_validate(
            bridge.call(
                "mirror_body",
                {
                    "plane": "RightYZ",
                    "body_name": "Body",
                    "new_body_name": "MirrorX",
                    "document_name": doc.name,
                },
            )
        )
        assert m1.operation == "mirror"
        assert m1.body_state.volume_mm3 == pytest.approx(24000.0, rel=1e-5)
        assert m1.body_state.bounding_box_mm.x_min == pytest.approx(-40.0, abs=1e-4)
        assert m1.body_state.bounding_box_mm.x_max == pytest.approx(0.0, abs=1e-4)

        # Mirror across FrontXZ offset +30 mm (y=30) -> y in [30, 60].
        m2 = BodyTransformResult.model_validate(
            bridge.call(
                "mirror_body",
                {
                    "plane": "FrontXZ",
                    "offset_mm": 30.0,
                    "body_name": "Body",
                    "new_body_name": "MirrorY",
                    "document_name": doc.name,
                },
            )
        )
        assert m2.body_state.bounding_box_mm.y_min == pytest.approx(30.0, abs=1e-4)
        assert m2.body_state.bounding_box_mm.y_max == pytest.approx(60.0, abs=1e-4)

        # Follow-up PartDesign cut on Mirrored body proves full workbench interoperability.
        cut = FeatureOperationResult.model_validate(
            bridge.call(
                "extrude_cylinder",
                {
                    "radius_mm": 3.0,
                    "height_mm": 20.0,
                    "plane": "TopXY",
                    "center_mm": [-20.0, 15.0],
                    "cut": True,
                    "reversed": True,
                    "body_name": "MirrorX",
                    "document_name": doc.name,
                },
            )
        )
        expected_after_cut = 24000.0 - (math.pi * 9.0 * 20.0)
        assert cut.verification.volume_mm3 == pytest.approx(expected_after_cut, rel=1e-4)

        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_split_body_modes_angled_multisolid_and_miss(tmp_path: Path) -> None:
    _require_freecad()
    inst = discover_freecad_cmd()
    assert inst is not None

    # Prepare a U-bracket FCStd so splitting across x=20 yields 2 disconnected solids.
    u_fcstd = tmp_path / "u_bracket.FCStd"
    setup_script = tmp_path / "setup_u.py"
    setup_script.write_text(
        f"""
import FreeCAD as App, Part, PartDesign
doc = App.newDocument("UBracket")
u1 = Part.makeBox(40, 10, 10, App.Vector(0, 0, 0))
u2 = Part.makeBox(10, 30, 10, App.Vector(0, 0, 0))
u3 = Part.makeBox(40, 10, 10, App.Vector(0, 20, 0))
pf = doc.addObject("Part::Feature", "USrc")
pf.Shape = u1.fuse(u2).fuse(u3)
body = doc.addObject("PartDesign::Body", "Body")
body.BaseFeature = pf
doc.recompute()
doc.saveAs({str(u_fcstd)!r})
App.closeDocument(doc.Name)
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [str(inst.cmd_path), str(setup_script)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"Setup failed: {proc.stdout}\n{proc.stderr}"

    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "SplitDoc"}))
        ExtrudeBoxResult.model_validate(
            bridge.call(
                "extrude_box",
                {
                    "length_mm": 40.0,
                    "width_mm": 30.0,
                    "height_mm": 20.0,
                    "document_name": doc.name,
                },
            )
        )

        # Standard RightYZ split at x=15 -> pos vol=15000, neg vol=9000.
        sp = SplitBodyResult.model_validate(
            bridge.call(
                "split_body",
                {
                    "plane": "RightYZ",
                    "offset_mm": 15.0,
                    "keep": "both",
                    "body_name": "Body",
                    "document_name": doc.name,
                },
            )
        )
        assert sp.keep == "both"
        assert len(sp.created_bodies) == 2
        pos_b, neg_b = sp.created_bodies
        assert pos_b.volume_mm3 == pytest.approx(15000.0, rel=1e-4)
        assert neg_b.volume_mm3 == pytest.approx(9000.0, rel=1e-4)
        assert pos_b.bounding_box_mm.x_min == pytest.approx(15.0, abs=1e-4)
        assert neg_b.bounding_box_mm.x_max == pytest.approx(15.0, abs=1e-4)

        # Export split body to STEP to verify solid interchange.
        step_path = tmp_path / "split_pos.step"
        exp = ExportModelResult.model_validate(
            bridge.call(
                "export_model",
                {
                    "output_path": str(step_path),
                    "format": "step",
                    "object_name": pos_b.body_name,
                    "document_name": doc.name,
                },
            )
        )
        assert exp.size_bytes > 500

        # Helper name collision guard (M4): negative_body_name == f"{positive_body_name}_Shape".
        sp_coll = SplitBodyResult.model_validate(
            bridge.call(
                "split_body",
                {
                    "plane": "RightYZ",
                    "offset_mm": 15.0,
                    "keep": "both",
                    "body_name": "Body",
                    "positive_body_name": "Foo",
                    "negative_body_name": "Foo_Shape",
                    "document_name": doc.name,
                },
            )
        )
        assert [b.body_name for b in sp_coll.created_bodies] == ["Foo", "Foo_Shape"]

        # keep="negative" only returns the negative half.
        sp_neg = SplitBodyResult.model_validate(
            bridge.call(
                "split_body",
                {
                    "plane": "RightYZ",
                    "offset_mm": 15.0,
                    "keep": "negative",
                    "body_name": "Body",
                    "negative_body_name": "NegOnly",
                    "document_name": doc.name,
                },
            )
        )
        assert len(sp_neg.created_bodies) == 1
        assert sp_neg.created_bodies[0].volume_mm3 == pytest.approx(9000.0, rel=1e-4)

        # Diagonal split with keep="positive" through center [20, 15, 0] -> half volume (12000).
        sp_diag = SplitBodyResult.model_validate(
            bridge.call(
                "split_body",
                {
                    "plane_origin_mm": [20.0, 15.0, 0.0],
                    "plane_normal": [1.0, 1.0, 0.0],
                    "keep": "positive",
                    "body_name": "Body",
                    "positive_body_name": "DiagHalf",
                    "document_name": doc.name,
                },
            )
        )
        assert len(sp_diag.created_bodies) == 1
        assert sp_diag.created_bodies[0].volume_mm3 == pytest.approx(12000.0, rel=1e-4)

        # Non-intersecting plane must raise without leaving orphan bodies.
        with pytest.raises(BridgeError, match="does not intersect"):
            bridge.call(
                "split_body",
                {
                    "plane": "RightYZ",
                    "offset_mm": 100.0,
                    "body_name": "Body",
                    "positive_body_name": "MissPos",
                    "negative_body_name": "MissNeg",
                    "document_name": doc.name,
                },
            )
        bridge.call("close_document", {"name": doc.name})

        # Multi-solid split (U-bracket cut at x=20 yields 2 disconnected arms -> AllowCompound).
        u_doc = DocumentSummary.model_validate(
            bridge.call("open_document", {"file_path": str(u_fcstd)})
        )
        sp_u = SplitBodyResult.model_validate(
            bridge.call(
                "split_body",
                {
                    "plane": "RightYZ",
                    "offset_mm": 20.0,
                    "keep": "positive",
                    "body_name": "Body",
                    "positive_body_name": "TwoArms",
                    "document_name": u_doc.name,
                },
            )
        )
        assert len(sp_u.created_bodies) == 1
        assert sp_u.created_bodies[0].valid is True
        assert sp_u.created_bodies[0].volume_mm3 == pytest.approx(4000.0, rel=1e-4)
        bridge.call("close_document", {"name": u_doc.name})
    finally:
        bridge.close()

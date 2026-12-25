"""Live headless FreeCAD integration tests for Phase 4 App::VarSet & expression tools."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from automaton_freecad.bridge import FreeCADBridge
from automaton_freecad.discovery import discover_freecad_cmd
from automaton_freecad.protocol import (
    BindExpressionResult,
    BridgeError,
    DocumentSummary,
    ExtrudeBoxResult,
    ListVariablesResult,
    MassPropertiesResult,
    SaveDocumentResult,
    VariableMutationResult,
)


def _require_freecad() -> None:
    inst = discover_freecad_cmd()
    live_required = os.environ.get("AUTOMATON_FREECAD_LIVE_TESTS") == "1"
    if inst is None:
        if live_required:
            pytest.fail("AUTOMATON_FREECAD_LIVE_TESTS=1 is set, but FreeCADCmd could not be found.")
        pytest.skip("FreeCADCmd not installed (set AUTOMATON_FREECAD_LIVE_TESTS=1 to require).")


@pytest.mark.live_freecad
def test_all_variable_types_list_and_fcstd_persistence(tmp_path: Path) -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "VarSetTypes"}))

        r_len = VariableMutationResult.model_validate(
            bridge.call(
                "add_variable",
                {
                    "name": "Height",
                    "var_type": "length",
                    "value": 30.0,
                    "group": "Dimensions",
                    "description": "Box height",
                    "document_name": doc.name,
                },
            )
        )
        assert r_len.created_varset is True
        assert r_len.variable.var_type == "length"
        assert r_len.variable.unit == "mm"
        assert r_len.variable.value == pytest.approx(30.0)

        r_dist = VariableMutationResult.model_validate(
            bridge.call(
                "add_variable",
                {
                    "name": "ZOffset",
                    "var_type": "distance",
                    "value": -12.5,
                    "document_name": doc.name,
                },
            )
        )
        assert r_dist.created_varset is False
        assert r_dist.variable.value == pytest.approx(-12.5)
        assert r_dist.variable.unit == "mm"

        r_ang = VariableMutationResult.model_validate(
            bridge.call(
                "add_variable",
                {
                    "name": "DraftAngle",
                    "var_type": "angle",
                    "value": 5.0,
                    "document_name": doc.name,
                },
            )
        )
        assert r_ang.variable.value == pytest.approx(5.0)
        assert r_ang.variable.unit == "deg"

        r_float = VariableMutationResult.model_validate(
            bridge.call(
                "add_variable",
                {
                    "name": "ScaleFactor",
                    "var_type": "float",
                    "value": 1.5,
                    "document_name": doc.name,
                },
            )
        )
        assert type(r_float.variable.value) is float
        assert r_float.variable.unit is None

        r_int = VariableMutationResult.model_validate(
            bridge.call(
                "add_variable",
                {
                    "name": "HoleCount",
                    "var_type": "integer",
                    "value": 6,
                    "document_name": doc.name,
                },
            )
        )
        assert type(r_int.variable.value) is int
        assert r_int.variable.value == 6

        r_str = VariableMutationResult.model_validate(
            bridge.call(
                "add_variable",
                {
                    "name": "MaterialNote",
                    "var_type": "string",
                    "value": "6061-T6",
                    "document_name": doc.name,
                },
            )
        )
        assert type(r_str.variable.value) is str
        assert r_str.variable.value == "6061-T6"

        r_bool = VariableMutationResult.model_validate(
            bridge.call(
                "add_variable",
                {
                    "name": "IncludeRibs",
                    "var_type": "bool",
                    "value": True,
                    "document_name": doc.name,
                },
            )
        )
        assert r_bool.variable.value is True

        r_derived = VariableMutationResult.model_validate(
            bridge.call(
                "add_variable",
                {
                    "name": "DoubleHeight",
                    "var_type": "length",
                    "expression": "Height * 2",
                    "group": "Derived",
                    "document_name": doc.name,
                },
            )
        )
        assert r_derived.variable.value == pytest.approx(60.0)
        assert r_derived.variable.unit == "mm"
        assert r_derived.variable.expression == "Height * 2"

        # Second VarSet to verify list_variables(varset_name=...) scoping
        bridge.call(
            "add_variable",
            {
                "name": "OtherVal",
                "var_type": "float",
                "value": 3.25,
                "varset_name": "OtherParams",
                "document_name": doc.name,
            },
        )

        listed = ListVariablesResult.model_validate(
            bridge.call("list_variables", {"varset_name": "Params", "document_name": doc.name})
        )
        assert listed.varsets == ["Params"]
        by_name = {v.name: v for v in listed.variables}
        assert set(by_name) == {
            "Height",
            "ZOffset",
            "DraftAngle",
            "ScaleFactor",
            "HoleCount",
            "MaterialNote",
            "IncludeRibs",
            "DoubleHeight",
        }
        assert by_name["DoubleHeight"].expression == "Height * 2"
        assert by_name["DraftAngle"].unit == "deg"

        fcstd_path = tmp_path / "varset_persist.FCStd"
        saved = SaveDocumentResult.model_validate(
            bridge.call("save_document", {"file_path": str(fcstd_path), "document_name": doc.name})
        )
        assert saved.size_bytes > 100
        bridge.call("close_document", {"name": doc.name})

        reopened = DocumentSummary.model_validate(
            bridge.call("open_document", {"file_path": str(fcstd_path)})
        )
        listed_after = ListVariablesResult.model_validate(
            bridge.call("list_variables", {"varset_name": "Params", "document_name": reopened.name})
        )
        after_map = {v.name: v for v in listed_after.variables}
        assert after_map["Height"].value == pytest.approx(30.0)
        assert after_map["Height"].group == "Dimensions"
        assert after_map["Height"].description == "Box height"
        assert after_map["ZOffset"].value == pytest.approx(-12.5)
        assert after_map["DraftAngle"].value == pytest.approx(5.0)
        assert after_map["DraftAngle"].unit == "deg"
        assert after_map["ScaleFactor"].value == pytest.approx(1.5)
        assert after_map["DoubleHeight"].value == pytest.approx(60.0)
        assert after_map["DoubleHeight"].expression == "Height * 2"
        assert after_map["IncludeRibs"].value is True
        assert after_map["MaterialNote"].value == "6061-T6"
        assert after_map["HoleCount"].value == 6

        bridge.call("close_document", {"name": reopened.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_parametric_resize_varset_filter_and_clear_binding() -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "VarSetResize"}))
        box = ExtrudeBoxResult.model_validate(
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
        )
        assert box.verification.volume_mm3 == pytest.approx(60000.0, rel=1e-5)

        bridge.call(
            "add_variable",
            {"name": "Height", "var_type": "length", "value": 30.0, "document_name": doc.name},
        )
        bridge.call(
            "add_variable",
            {"name": "ZOffset", "var_type": "distance", "value": -10.0, "document_name": doc.name},
        )
        bridge.call(
            "add_variable",
            {
                "name": "Unused",
                "var_type": "float",
                "value": 1.0,
                "varset_name": "Other",
                "document_name": doc.name,
            },
        )

        bound = BindExpressionResult.model_validate(
            bridge.call(
                "bind_expression",
                {
                    "object_name": box.feature_name,
                    "property_path": "Length",
                    "expression": "Params.Height",
                    "document_name": doc.name,
                },
            )
        )
        assert bound.property_path == "Length"
        assert bound.expression == "Params.Height"
        assert bound.evaluated_value == pytest.approx(30.0)
        assert bound.unit == "mm"
        assert len(bound.affected_bodies) == 1
        assert bound.affected_bodies[0].volume_mm3 == pytest.approx(60000.0, rel=1e-5)

        resized = VariableMutationResult.model_validate(
            bridge.call(
                "set_variable",
                {"name": "Height", "value": 60.0, "document_name": doc.name},
            )
        )
        assert len(resized.affected_bodies) == 1
        assert resized.affected_bodies[0].volume_mm3 == pytest.approx(120000.0, rel=1e-5)
        assert resized.affected_bodies[0].bounding_box_mm.z_max == pytest.approx(60.0, abs=1e-4)

        bound_offset = BindExpressionResult.model_validate(
            bridge.call(
                "bind_expression",
                {
                    "object_name": box.sketch_name,
                    "property_path": ".AttachmentOffset.Base.z",
                    "expression": "Params.ZOffset",
                    "document_name": doc.name,
                },
            )
        )
        assert bound_offset.property_path == "AttachmentOffset.Base.z"
        assert bound_offset.expression == "Params.ZOffset"
        assert bound_offset.evaluated_value == pytest.approx(-10.0)
        assert bound_offset.unit == "mm"
        assert bound_offset.affected_bodies[0].bounding_box_mm.z_min == pytest.approx(
            -10.0, abs=1e-4
        )
        assert bound_offset.affected_bodies[0].bounding_box_mm.z_max == pytest.approx(
            50.0, abs=1e-4
        )

        # Filtering by Other must not leak Params bindings
        listed_other = ListVariablesResult.model_validate(
            bridge.call("list_variables", {"varset_name": "Other", "document_name": doc.name})
        )
        assert listed_other.varsets == ["Other"]
        assert listed_other.bound_expressions == []

        listed_bound = ListVariablesResult.model_validate(
            bridge.call("list_variables", {"varset_name": "Params", "document_name": doc.name})
        )
        assert len(listed_bound.bound_expressions) == 2

        cleared = BindExpressionResult.model_validate(
            bridge.call(
                "bind_expression",
                {
                    "object_name": box.feature_name,
                    "property_path": "Length",
                    "expression": None,
                    "document_name": doc.name,
                },
            )
        )
        assert cleared.expression is None
        assert cleared.evaluated_value == pytest.approx(60.0)
        assert cleared.unit == "mm"

        # Mutating Height after clearing must not change Pad volume
        after_clear_resize = VariableMutationResult.model_validate(
            bridge.call(
                "set_variable",
                {"name": "Height", "value": 90.0, "document_name": doc.name},
            )
        )
        assert after_clear_resize.affected_bodies[0].volume_mm3 == pytest.approx(120000.0, rel=1e-5)

        listed_after = ListVariablesResult.model_validate(
            bridge.call("list_variables", {"document_name": doc.name})
        )
        paths_after = {(b.object_name, b.property_path) for b in listed_after.bound_expressions}
        assert (box.feature_name, "Length") not in paths_after
        assert len(listed_after.bound_expressions) == 1

        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_switch_expression_variable_back_to_literal() -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(
            bridge.call("new_document", {"name": "VarSetSwitchLiteral"})
        )
        bridge.call(
            "add_variable",
            {"name": "Height", "var_type": "length", "value": 10.0, "document_name": doc.name},
        )
        added = VariableMutationResult.model_validate(
            bridge.call(
                "add_variable",
                {
                    "name": "DoubleHeight",
                    "var_type": "length",
                    "expression": "Height * 2",
                    "document_name": doc.name,
                },
            )
        )
        assert added.variable.value == pytest.approx(20.0)
        assert added.variable.expression == "Height * 2"

        switched = VariableMutationResult.model_validate(
            bridge.call(
                "set_variable",
                {"name": "DoubleHeight", "value": 77.5, "document_name": doc.name},
            )
        )
        assert switched.variable.expression is None
        assert switched.variable.value == pytest.approx(77.5)

        bridge.call(
            "set_variable",
            {"name": "Height", "value": 25.0, "document_name": doc.name},
        )
        listed = ListVariablesResult.model_validate(
            bridge.call("list_variables", {"document_name": doc.name})
        )
        by_name = {v.name: v for v in listed.variables}
        assert by_name["DoubleHeight"].expression is None
        assert by_name["DoubleHeight"].value == pytest.approx(77.5)

        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_validation_and_atomic_rollback_guarantees() -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(
            bridge.call("new_document", {"name": "VarSetRollback"})
        )
        box = ExtrudeBoxResult.model_validate(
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
        )
        bridge.call(
            "add_variable",
            {"name": "Height", "var_type": "length", "value": 30.0, "document_name": doc.name},
        )
        bridge.call(
            "add_variable",
            {"name": "DraftAngle", "var_type": "angle", "value": 15.0, "document_name": doc.name},
        )
        bridge.call(
            "add_variable",
            {"name": "ScaleFactor", "var_type": "float", "value": 2.5, "document_name": doc.name},
        )
        bridge.call(
            "bind_expression",
            {
                "object_name": box.feature_name,
                "property_path": "Length",
                "expression": "Params.Height",
                "document_name": doc.name,
            },
        )

        # Negative length literal must be rejected (not silently clamped to 0.0).
        with pytest.raises(BridgeError, match="non-negative"):
            bridge.call(
                "add_variable",
                {"name": "NegLen", "var_type": "length", "value": -5.0, "document_name": doc.name},
            )

        # String-to-float coercion must be rejected.
        with pytest.raises(BridgeError, match="finite number"):
            bridge.call(
                "add_variable",
                {
                    "name": "StrLen",
                    "var_type": "length",
                    "value": "10.5",
                    "document_name": doc.name,
                },
            )

        # Invalid identifiers, Python keywords, built-in properties, and object attributes.
        for bad_name, msg in (
            ("123bad", "Invalid variable name"),
            ("Label", "built-in App::VarSet property"),
            ("class", "reserved Python keyword"),
            ("Name", "conflicts with an existing App::VarSet attribute"),
            ("TypeId", "conflicts with an existing App::VarSet attribute"),
            ("PropertiesList", "conflicts with an existing App::VarSet attribute"),
        ):
            with pytest.raises(BridgeError, match=msg):
                bridge.call(
                    "add_variable",
                    {
                        "name": bad_name,
                        "var_type": "float",
                        "value": 1.0,
                        "document_name": doc.name,
                    },
                )

        # VarSet name with spaces must be rejected rather than silently rewritten.
        with pytest.raises(BridgeError, match="Invalid varset_name"):
            bridge.call(
                "add_variable",
                {
                    "name": "X",
                    "var_type": "float",
                    "value": 1.0,
                    "varset_name": "My Vars",
                    "document_name": doc.name,
                },
            )

        # Duplicate variable name must be rejected.
        with pytest.raises(BridgeError, match="already exists"):
            bridge.call(
                "add_variable",
                {"name": "Height", "var_type": "length", "value": 10.0, "document_name": doc.name},
            )

        # Must provide exactly one of value or expression.
        with pytest.raises(BridgeError, match="exactly one"):
            bridge.call(
                "add_variable",
                {
                    "name": "Both",
                    "var_type": "length",
                    "value": 5.0,
                    "expression": "Height",
                    "document_name": doc.name,
                },
            )
        with pytest.raises(BridgeError, match="exactly one"):
            bridge.call(
                "add_variable",
                {"name": "Neither", "var_type": "length", "document_name": doc.name},
            )

        # Cross-type / cross-dimension expressions must be rejected.
        with pytest.raises(BridgeError, match="incompatible unit"):
            bridge.call(
                "add_variable",
                {
                    "name": "UnitlessToLen",
                    "var_type": "length",
                    "expression": "ScaleFactor",
                    "document_name": doc.name,
                },
            )
        with pytest.raises(BridgeError, match="has unit"):
            bridge.call(
                "add_variable",
                {
                    "name": "LenToFloat",
                    "var_type": "float",
                    "expression": "Height",
                    "document_name": doc.name,
                },
            )
        with pytest.raises(BridgeError, match="exact integer"):
            bridge.call(
                "add_variable",
                {
                    "name": "FloatToInt",
                    "var_type": "integer",
                    "expression": "1.9",
                    "document_name": doc.name,
                },
            )
        with pytest.raises(BridgeError, match="must evaluate to a bool"):
            bridge.call(
                "add_variable",
                {
                    "name": "IntToBool",
                    "var_type": "bool",
                    "expression": "2",
                    "document_name": doc.name,
                },
            )

        # Failed add_variable on a brand-new VarSet must not leave an orphan VarSet behind.
        with pytest.raises(BridgeError, match=r"Failed to parse|Unknown"):
            bridge.call(
                "add_variable",
                {
                    "name": "BadExpr",
                    "var_type": "float",
                    "expression": "1 + ???",
                    "varset_name": "OrphanVS",
                    "document_name": doc.name,
                },
            )
        listed_orphan = ListVariablesResult.model_validate(
            bridge.call("list_variables", {"document_name": doc.name})
        )
        assert "OrphanVS" not in listed_orphan.varsets

        # Setting Height=0.0 makes Pad invalid; must raise and roll back Height & volume.
        with pytest.raises(BridgeError, match=r"Cannot create a pad|zero|Recompute"):
            bridge.call(
                "set_variable",
                {"name": "Height", "value": 0.0, "document_name": doc.name},
            )

        listed_after_zero = ListVariablesResult.model_validate(
            bridge.call("list_variables", {"document_name": doc.name})
        )
        by_name = {v.name: v for v in listed_after_zero.variables}
        assert by_name["Height"].value == pytest.approx(30.0)
        mass_after_zero = MassPropertiesResult.model_validate(
            bridge.call("get_mass_properties", {"document_name": doc.name})
        )
        assert mass_after_zero.volume_mm3 == pytest.approx(60000.0, rel=1e-5)

        # Negative length expression via bind_expression must be rejected on VarSet and Pad.
        with pytest.raises(BridgeError, match=r"incompatible unit|negative"):
            bridge.call(
                "bind_expression",
                {
                    "object_name": "Params",
                    "property_path": "Height",
                    "expression": "-5 mm",
                    "document_name": doc.name,
                },
            )
        with pytest.raises(BridgeError, match="negative"):
            bridge.call(
                "bind_expression",
                {
                    "object_name": box.feature_name,
                    "property_path": "Length",
                    "expression": "-10 mm",
                    "document_name": doc.name,
                },
            )

        # Invalid expression syntax must raise and roll back binding.
        with pytest.raises(BridgeError, match="Failed to parse"):
            bridge.call(
                "bind_expression",
                {
                    "object_name": box.feature_name,
                    "property_path": "Length",
                    "expression": "Params.Height + ???",
                    "document_name": doc.name,
                },
            )

        # Missing variable reference must raise on recompute and roll back binding.
        with pytest.raises(BridgeError, match=r"Missing|DoesNotExist|not found|Recompute"):
            bridge.call(
                "bind_expression",
                {
                    "object_name": box.feature_name,
                    "property_path": "Length",
                    "expression": "Params.DoesNotExist",
                    "document_name": doc.name,
                },
            )

        # Cross-dimension mismatch (length <- angle) must raise on Pad and nested Vector subpath.
        with pytest.raises(BridgeError, match="incompatible unit"):
            bridge.call(
                "bind_expression",
                {
                    "object_name": box.feature_name,
                    "property_path": "Length",
                    "expression": "Params.DraftAngle",
                    "document_name": doc.name,
                },
            )
        with pytest.raises(BridgeError, match="incompatible unit"):
            bridge.call(
                "bind_expression",
                {
                    "object_name": box.sketch_name,
                    "property_path": "AttachmentOffset.Base.z",
                    "expression": "Params.DraftAngle",
                    "document_name": doc.name,
                },
            )

        # Prior binding and body geometry must be completely intact.
        listed_final = ListVariablesResult.model_validate(
            bridge.call("list_variables", {"document_name": doc.name})
        )
        bound_map = {
            (b.object_name, b.property_path): b.expression for b in listed_final.bound_expressions
        }
        assert bound_map[(box.feature_name, "Length")] == "Params.Height"

        mass_final = MassPropertiesResult.model_validate(
            bridge.call("get_mass_properties", {"document_name": doc.name})
        )
        assert mass_final.volume_mm3 == pytest.approx(60000.0, rel=1e-5)

        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_cyclic_expression_rollback_and_named_constraint_index(tmp_path: Path) -> None:
    import subprocess

    _require_freecad()
    inst = discover_freecad_cmd()
    assert inst is not None

    # Prepare an FCStd with a named dimensional Sketcher constraint ("Width") at index 0.
    fcstd_path = tmp_path / "named_constraint.FCStd"
    setup_script = tmp_path / "setup_named_constraint.py"
    setup_script.write_text(
        f"""
import FreeCAD as App
import Part, PartDesign, Sketcher
doc = App.newDocument("NamedConstraint")
body = doc.addObject("PartDesign::Body", "Body")
sk = body.newObject("Sketcher::SketchObject", "Sketch")
sk.AttachmentSupport = [(doc.getObject("XY_Plane"), "")]
sk.MapMode = "FlatFace"
g0 = sk.addGeometry(Part.LineSegment(App.Vector(0, 0, 0), App.Vector(20, 0, 0)), False)
c0 = sk.addConstraint(Sketcher.Constraint("DistanceX", g0, 1, g0, 2, 20.0))
sk.renameConstraint(c0, "Width")
doc.recompute()
doc.saveAs({str(fcstd_path)!r})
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
    assert fcstd_path.is_file()

    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "VarSetCyclic"}))
        bridge.call(
            "add_variable",
            {"name": "VarA", "var_type": "float", "value": 2.0, "document_name": doc.name},
        )
        bridge.call(
            "add_variable",
            {"name": "VarB", "var_type": "float", "value": 3.0, "document_name": doc.name},
        )
        bridge.call(
            "set_variable",
            {"name": "VarA", "expression": "VarB + 1", "document_name": doc.name},
        )
        with pytest.raises(BridgeError, match=r"circular|cyclic|Recompute|can not evaluate"):
            bridge.call(
                "set_variable",
                {"name": "VarB", "expression": "VarA + 1", "document_name": doc.name},
            )
        listed = ListVariablesResult.model_validate(
            bridge.call("list_variables", {"document_name": doc.name})
        )
        by_name = {v.name: v for v in listed.variables}
        assert by_name["VarA"].value == pytest.approx(4.0)
        assert by_name["VarB"].value == pytest.approx(3.0)
        assert by_name["VarB"].expression is None
        bridge.call("close_document", {"name": doc.name})

        # Open named-constraint FCStd and bind via index Constraints[0].
        nc_doc = DocumentSummary.model_validate(
            bridge.call("open_document", {"file_path": str(fcstd_path)})
        )
        bridge.call(
            "add_variable",
            {
                "name": "TargetWidth",
                "var_type": "length",
                "value": 42.0,
                "document_name": nc_doc.name,
            },
        )
        bound = BindExpressionResult.model_validate(
            bridge.call(
                "bind_expression",
                {
                    "object_name": "Sketch",
                    "property_path": "Constraints[0]",
                    "expression": "Params.TargetWidth",
                    "document_name": nc_doc.name,
                },
            )
        )
        assert bound.property_path == "Constraints.Width"
        assert bound.expression == "Params.TargetWidth"
        assert bound.evaluated_value == pytest.approx(42.0)
        assert bound.unit == "mm"

        # Clear using Constraints[0] as well.
        cleared = BindExpressionResult.model_validate(
            bridge.call(
                "bind_expression",
                {
                    "object_name": "Sketch",
                    "property_path": "Constraints[0]",
                    "expression": None,
                    "document_name": nc_doc.name,
                },
            )
        )
        assert cleared.expression is None
        listed_nc = ListVariablesResult.model_validate(
            bridge.call("list_variables", {"document_name": nc_doc.name})
        )
        assert listed_nc.bound_expressions == []

        bridge.call("close_document", {"name": nc_doc.name})
    finally:
        bridge.close()

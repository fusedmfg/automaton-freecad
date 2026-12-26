"""Unit tests for FreeCAD 1.0.x vs 26.x assembly compatibility and CI matrix."""

from __future__ import annotations

import ast
import importlib.util
import math
import types
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKER_DIR = ROOT / "src" / "automaton_freecad" / "worker"


class _FakeVector:
    def __init__(self, x: float = 0.0, y: float = 0.0, z: float = 0.0) -> None:
        self.x = float(x)
        self.y = float(y)
        self.z = float(z)


class _FakeRotation:
    def __init__(self, *_args: Any) -> None:
        pass

    def multiply(self, _other: _FakeRotation) -> _FakeRotation:
        return _FakeRotation()


class _FakePlacement:
    def __init__(
        self,
        base: _FakeVector | None = None,
        rotation: _FakeRotation | None = None,
    ) -> None:
        self.Base = base or _FakeVector()
        self.Rotation = rotation or _FakeRotation()


class _FakeShape:
    def isNull(self) -> bool:
        return False


class _FakeComponent:
    def __init__(self, name: str) -> None:
        self.Name = name
        self.Label = name
        self.TypeId = "Part::Feature"
        self.Shape = _FakeShape()
        self.Placement = _FakePlacement()


class _FakeProxy:
    def __init__(self, joint: _RecordingJoint) -> None:
        self._joint = joint

    def updateJCSPlacements(self, j: _RecordingJoint) -> None:
        assert j is self._joint
        object.__setattr__(self._joint, "update_jcs_called", True)


class _RecordingJoint:
    def __init__(self, name: str, ref_prop_type: str, *, has_angle: bool) -> None:
        object.__setattr__(self, "Name", name)
        object.__setattr__(self, "_ref_prop_type", ref_prop_type)
        object.__setattr__(self, "writes", [])
        object.__setattr__(self, "Distance", 0.0)
        object.__setattr__(self, "update_jcs_called", False)
        if has_angle:
            object.__setattr__(self, "Angle", 0.0)
        object.__setattr__(self, "Proxy", _FakeProxy(self))

    def getTypeIdOfProperty(self, prop_name: str) -> str:
        if prop_name in ("Reference1", "Reference2"):
            return str(object.__getattribute__(self, "_ref_prop_type"))
        raise KeyError(prop_name)

    def __setattr__(self, name: str, value: Any) -> None:
        self.writes.append((name, value))
        object.__setattr__(self, name, value)


class _FakeJointGroup:
    def __init__(self, ref_prop_type: str, *, has_angle: bool) -> None:
        self.TypeId = "Assembly::JointGroup"
        self.Name = "Joints"
        self._ref_prop_type = ref_prop_type
        self._has_angle = has_angle
        self.Group: list[_RecordingJoint] = []

    def newObject(self, _type_id: str, name: str) -> _RecordingJoint:
        j = _RecordingJoint(name, self._ref_prop_type, has_angle=self._has_angle)
        self.Group.append(j)
        return j


class _FakeAssembly:
    def __init__(
        self,
        name: str,
        comp1: _FakeComponent,
        comp2: _FakeComponent,
        jgrp: _FakeJointGroup,
    ) -> None:
        self.Name = name
        self.TypeId = "Assembly::AssemblyObject"
        self.Group: list[Any] = [comp1, comp2, jgrp]
        self.solve_calls = 0

    def solve(self) -> int:
        self.solve_calls += 1
        return 0


class _FakeDocument:
    def __init__(self, asm: _FakeAssembly) -> None:
        self.Name = "TestDoc"
        self.Objects = [asm]

    def getObject(self, name: str) -> Any:
        return next((o for o in self.Objects if o.Name == name), None)

    def openTransaction(self, _name: str) -> None:
        pass

    def commitTransaction(self) -> None:
        pass

    def recompute(self) -> None:
        pass


def _load_assembly_module(
    monkeypatch: pytest.MonkeyPatch,
    doc: _FakeDocument,
) -> types.ModuleType:
    fake_freecad = types.ModuleType("FreeCAD")
    fake_freecad.Vector = _FakeVector  # type: ignore[attr-defined]
    fake_freecad.Rotation = _FakeRotation  # type: ignore[attr-defined]
    fake_freecad.Placement = _FakePlacement  # type: ignore[attr-defined]

    fake_joint_obj = types.ModuleType("JointObject")
    fake_joint_obj.Joint = lambda _j, _jt: None  # type: ignore[attr-defined]
    fake_joint_obj.GroundedJoint = lambda _j, _c: None  # type: ignore[attr-defined]

    fake_part = types.ModuleType("Part")

    fake_common = types.ModuleType("common")
    fake_common.abort_transaction_safely = lambda _doc: None  # type: ignore[attr-defined]
    fake_common.bbox_to_dict = lambda _bb: {}  # type: ignore[attr-defined]
    fake_common.collect_state_errors = lambda _obj: []  # type: ignore[attr-defined]
    fake_common.ensure_undo_enabled = lambda _doc: None  # type: ignore[attr-defined]
    fake_common.require_finite = lambda val, _name: (  # type: ignore[attr-defined]
        float(val) if math.isfinite(float(val)) else (_ for _ in ()).throw(ValueError("non-finite"))
    )
    fake_common.require_positive = lambda val, _name: float(val)  # type: ignore[attr-defined]
    fake_common.resolve_document = lambda _name=None: doc  # type: ignore[attr-defined]
    fake_common.vec_to_list = lambda v: [v.x, v.y, v.z]  # type: ignore[attr-defined]

    monkeypatch.setitem(__import__("sys").modules, "FreeCAD", fake_freecad)
    monkeypatch.setitem(__import__("sys").modules, "JointObject", fake_joint_obj)
    monkeypatch.setitem(__import__("sys").modules, "Part", fake_part)
    monkeypatch.setitem(__import__("sys").modules, "common", fake_common)

    spec = importlib.util.spec_from_file_location(
        "_automaton_test_worker_assembly",
        WORKER_DIR / "assembly.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_freecad_1_0_hidden_link_ref_order_and_angle_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    comp1 = _FakeComponent("Base")
    comp2 = _FakeComponent("Arm")
    jgrp = _FakeJointGroup("App::PropertyXLinkSubHidden", has_angle=False)
    asm = _FakeAssembly("Asm", comp1, comp2, jgrp)
    doc = _FakeDocument(asm)
    mod = _load_assembly_module(monkeypatch, doc)

    res = mod.handle_add_joint(
        {
            "component1": "Base",
            "component2": "Arm",
            "joint_type": "Angle",
            "angle_deg": 35.0,
            "assembly_name": "Asm",
            "document_name": "TestDoc",
        }
    )

    assert res["solve_status"] == 0
    joint = jgrp.Group[0]
    order = [name for name, _val in joint.writes]
    assert order.index("Offset1") < order.index("Reference1")
    assert order.index("Offset2") < order.index("Reference1")
    assert order.index("Offset1") < order.index("Reference2")
    assert order.index("Offset2") < order.index("Reference2")
    assert joint.Reference1 == (asm, ["Base.", "Base."])
    assert joint.Reference2 == (asm, ["Arm.", "Arm."])
    assert joint.Distance == pytest.approx(35.0)
    assert not hasattr(joint, "Angle")
    assert joint.update_jcs_called is True


def test_freecad_26_3_xlinksub_refs_and_angle_property(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    comp1 = _FakeComponent("Base")
    comp2 = _FakeComponent("Arm")
    jgrp = _FakeJointGroup("App::PropertyXLinkSub", has_angle=True)
    asm = _FakeAssembly("Asm", comp1, comp2, jgrp)
    doc = _FakeDocument(asm)
    mod = _load_assembly_module(monkeypatch, doc)

    res = mod.handle_add_joint(
        {
            "component1": "Base",
            "component2": "Arm",
            "joint_type": "Angle",
            "angle_deg": 45.0,
            "assembly_name": "Asm",
            "document_name": "TestDoc",
        }
    )

    assert res["solve_status"] == 0
    joint = jgrp.Group[0]
    order = [name for name, _val in joint.writes]
    assert order.index("Offset1") < order.index("Reference1")
    assert order.index("Offset2") < order.index("Reference2")
    assert joint.Reference1 == (comp1, [""])
    assert joint.Reference2 == (comp2, [""])
    assert joint.Angle == pytest.approx(45.0)
    assert joint.Distance == 0.0
    assert "Distance" not in order
    assert joint.update_jcs_called is True


def test_non_angle_joint_does_not_overwrite_distance_without_angle_attr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    comp1 = _FakeComponent("Base")
    comp2 = _FakeComponent("Wheel")
    jgrp = _FakeJointGroup("App::PropertyXLinkSubHidden", has_angle=False)
    asm = _FakeAssembly("Asm", comp1, comp2, jgrp)
    doc = _FakeDocument(asm)
    mod = _load_assembly_module(monkeypatch, doc)

    res = mod.handle_add_joint(
        {
            "component1": "Base",
            "component2": "Wheel",
            "joint_type": "Revolute",
            "angle_deg": 30.0,
            "assembly_name": "Asm",
            "document_name": "TestDoc",
        }
    )

    assert res["solve_status"] == 0
    joint = jgrp.Group[0]
    order = [name for name, _val in joint.writes]
    assert "Distance" not in order
    assert joint.Distance == 0.0


def test_distance_joint_sets_distance(monkeypatch: pytest.MonkeyPatch) -> None:
    comp1 = _FakeComponent("Base")
    comp2 = _FakeComponent("SliderBlock")
    jgrp = _FakeJointGroup("App::PropertyXLinkSub", has_angle=True)
    asm = _FakeAssembly("Asm", comp1, comp2, jgrp)
    doc = _FakeDocument(asm)
    mod = _load_assembly_module(monkeypatch, doc)

    res = mod.handle_add_joint(
        {
            "component1": "Base",
            "component2": "SliderBlock",
            "joint_type": "Distance",
            "distance_mm": 12.5,
            "assembly_name": "Asm",
            "document_name": "TestDoc",
        }
    )

    assert res["solve_status"] == 0
    joint = jgrp.Group[0]
    assert joint.Distance == pytest.approx(12.5)


def test_worker_modules_parse_as_python_3_11() -> None:
    worker_files = sorted(WORKER_DIR.glob("*.py"))
    assert worker_files, f"No worker modules found in {WORKER_DIR}"
    assert (WORKER_DIR / "assembly.py") in worker_files
    for py_file in worker_files:
        src = py_file.read_text(encoding="utf-8")
        ast.parse(src, filename=str(py_file), feature_version=(3, 11))


def test_ci_workflow_matrix_and_gate_job() -> None:
    ci_path = ROOT / ".github" / "workflows" / "ci.yml"
    assert ci_path.is_file(), "Missing .github/workflows/ci.yml"
    text = ci_path.read_text(encoding="utf-8")
    for token in (
        "live-freecad-matrix:",
        "fail-fast: false",
        'freecad_version: "1.0.2"',
        'appimage: "FreeCAD_1.0.2-conda-Linux-x86_64-py311.AppImage"',
        'label: "FreeCAD 1.0.2 Stable"',
        'freecad_version: "26.3"',
        'appimage: "FreeCAD_26.3-Linux-x86_64.AppImage"',
        'label: "FreeCAD 26.3"',
        (
            "https://github.com/FreeCAD/FreeCAD/releases/download/"
            "${{ matrix.freecad_version }}/${{ matrix.appimage }}"
        ),
        "key: freecad-linux-x86_64-${{ matrix.freecad_version }}",
        r"\( -type f -o -type l \)",
        'echo "### ${{ matrix.label }}" >> "$GITHUB_STEP_SUMMARY"',
        "name: benchmark-18-models-freecad-${{ matrix.freecad_version }}",
        "live-freecad:",
        "name: Live Headless FreeCAD Tests (Ubuntu)",
        "needs: [live-freecad-matrix]",
        "if: always()",
        "needs.live-freecad-matrix.result",
        "hygiene-guard:",
        "lint-typecheck-unit:",
    ):
        assert token in text, f"ci.yml missing expected token: {token}"

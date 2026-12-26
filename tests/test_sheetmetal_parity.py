"""Unit tests for SheetMetalCmd addon parity, AST/import guards, and fallback routing."""

from __future__ import annotations

import ast
import sys
import types
from pathlib import Path
from typing import Any

import pytest

WORKER_DIR = Path(__file__).resolve().parent.parent / "src" / "automaton_freecad" / "worker"
if str(WORKER_DIR) not in sys.path:
    sys.path.insert(0, str(WORKER_DIR))

import sheetmetal_addon  # noqa: E402


class _FakeShape:
    def __init__(
        self,
        *,
        volume: float = 15000.0,
        valid: bool = True,
        null: bool = False,
        x_len: float = 120.0,
        y_len: float = 60.0,
    ) -> None:
        self.Volume = volume
        self._valid = valid
        self._null = null
        self.BoundBox = types.SimpleNamespace(XLength=x_len, YLength=y_len)

    def isNull(self) -> bool:
        return self._null

    def isValid(self) -> bool:
        return self._valid

    def exportDxf(self, path: str) -> None:
        Path(path).write_text("0\nSECTION\n2\nHEADER\n0\nENDSEC\n0\nEOF\n", encoding="ascii")


class _FakeBody:
    def __init__(self, name: str = "SheetBody", volume: float = 12000.0) -> None:
        self.Name = name
        self.Shape = _FakeShape(volume=volume)


class _FakeDoc:
    def __init__(self, name: str = "Doc") -> None:
        self.Name = name
        self.recomputed = 0

    def recompute(self) -> None:
        self.recomputed += 1


def _clear_addon_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    for mod_name in sheetmetal_addon.CANDIDATE_MODULES:
        monkeypatch.setitem(sys.modules, mod_name, None)  # type: ignore[arg-type]


def test_worker_sheetmetal_files_are_py311_and_stdlib_clean() -> None:
    for filename in ("sheetmetal.py", "sheetmetal_addon.py"):
        src_path = WORKER_DIR / filename
        source = src_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(src_path), feature_version=(3, 11))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root not in ("mcp", "pydantic"), f"Forbidden import {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                assert root not in ("mcp", "pydantic"), f"Forbidden import from {node.module}"


def test_addon_absent_probe_and_routing(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_addon_modules(monkeypatch)
    caps = sheetmetal_addon.probe_sheetmetal_addon()
    assert caps["addon_installed"] is False
    assert caps["addon_version"] is None
    assert caps["available_modules"] == []
    assert caps["supported_addon_operations"] == []
    assert caps["default_backend"] == "native"
    assert "cutout" in caps["native_operations"]
    assert "jog" in caps["native_operations"]
    assert "bend_relief" in caps["native_operations"]
    assert "multi_flange" in caps["native_operations"]

    assert sheetmetal_addon.resolve_backend("auto", has_spec=True, operation="flange") == "native"
    assert (
        sheetmetal_addon.resolve_backend("native", has_spec=False, operation="flange") == "native"
    )
    with pytest.raises(RuntimeError, match="not installed"):
        sheetmetal_addon.resolve_backend("sheetmetal_addon", has_spec=True, operation="flange")
    with pytest.raises(RuntimeError, match="AutomatonSheetMetalSpec"):
        sheetmetal_addon.resolve_backend(
            "auto", has_spec=False, operation="export_flat_pattern_dxf"
        )
    with pytest.raises(ValueError, match="Unsupported backend"):
        sheetmetal_addon.resolve_backend("bogus", has_spec=True, operation="flange")


def test_mocked_addon_capabilities_and_package_xml_version(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _clear_addon_modules(monkeypatch)
    addon_dir = tmp_path / "SheetMetal"
    addon_dir.mkdir()
    (addon_dir / "package.xml").write_text(
        "<package><name>SheetMetal</name><version>0.7.99</version></package>",
        encoding="utf-8",
    )

    sm_cmd = types.ModuleType("SheetMetalCmd")
    sm_cmd.__file__ = str(addon_dir / "SheetMetalCmd.py")  # type: ignore[assignment]
    sm_cmd.smMakeWall = lambda **kwargs: _FakeShape()  # type: ignore[attr-defined]

    sm_unfolder = types.ModuleType("SheetMetalUnfolder")
    sm_unfolder.getUnfold = lambda body, **kwargs: "0\nEOF\n"  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "SheetMetalCmd", sm_cmd)
    monkeypatch.setitem(sys.modules, "SheetMetalUnfolder", sm_unfolder)

    caps = sheetmetal_addon.probe_sheetmetal_addon()
    assert caps["addon_installed"] is True
    assert caps["addon_version"] == "0.7.99"
    assert caps["available_modules"] == ["SheetMetalCmd", "SheetMetalUnfolder"]
    assert "flange" in caps["supported_addon_operations"]
    assert "hem" in caps["supported_addon_operations"]
    assert "export_flat_pattern_dxf" in caps["supported_addon_operations"]

    # Explicit __version__ wins over package.xml
    sm_cmd.__version__ = "1.2.3"  # type: ignore[attr-defined]
    assert sheetmetal_addon.probe_sheetmetal_addon()["addon_version"] == "1.2.3"

    # Non-manifest body auto-routes to SheetMetalUnfolder
    assert (
        sheetmetal_addon.resolve_backend(
            "auto", has_spec=False, operation="export_flat_pattern_dxf"
        )
        == "sheetmetal_addon"
    )
    # Manifest body still prefers native on auto
    assert (
        sheetmetal_addon.resolve_backend("auto", has_spec=True, operation="export_flat_pattern_dxf")
        == "native"
    )


def test_mocked_addon_bend_forwarding_and_failure_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_addon_modules(monkeypatch)
    recorded: dict[str, Any] = {}

    def _fake_make_wall(**kwargs: Any) -> _FakeShape:
        recorded.update(kwargs)
        return _FakeShape(volume=14500.0)

    sm_cmd = types.ModuleType("SheetMetalCmd")
    sm_cmd.SMMakeWall = _fake_make_wall  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "SheetMetalCmd", sm_cmd)

    doc = _FakeDoc()
    body = _FakeBody(volume=12000.0)
    res_shape = sheetmetal_addon.execute_addon_bend(
        doc,
        body,
        kind="flange",
        edge_side="+X",
        leg_length_mm=25.0,
        bend_angle_deg=90.0,
        bend_radius_mm=2.0,
        direction="+Z",
        start_inset_mm=4.0,
        end_inset_mm=6.0,
        relief_type="round",
        relief_width_mm=2.5,
        relief_depth_mm=4.0,
        vol_before=12000.0,
    )
    assert res_shape.Volume == 14500.0
    assert doc.recomputed == 1
    assert recorded["bendR"] == 2.0
    assert recorded["length"] == 25.0
    assert recorded["angle"] == 90.0
    assert recorded["gap1"] == 4.0
    assert recorded["gap2"] == 6.0
    assert recorded["reliefType"] == "round"
    assert recorded["reliefW"] == 2.5
    assert recorded["reliefD"] == 4.0
    assert recorded["edge_side"] == "+X"
    assert recorded["MainObject"] is body

    # Reject null shape
    sm_cmd.SMMakeWall = lambda **kwargs: _FakeShape(null=True)  # type: ignore[attr-defined]
    with pytest.raises(RuntimeError, match="null shape"):
        sheetmetal_addon.execute_addon_bend(
            doc,
            body,
            kind="flange",
            edge_side="+X",
            leg_length_mm=25.0,
            bend_angle_deg=90.0,
            bend_radius_mm=2.0,
            direction="+Z",
            start_inset_mm=0.0,
            end_inset_mm=0.0,
            relief_type="none",
            relief_width_mm=None,
            relief_depth_mm=None,
            vol_before=12000.0,
        )

    # Reject invalid B-rep shape
    sm_cmd.SMMakeWall = lambda **kwargs: _FakeShape(valid=False)  # type: ignore[attr-defined]
    with pytest.raises(RuntimeError, match="invalid B-rep"):
        sheetmetal_addon.execute_addon_bend(
            doc,
            body,
            kind="flange",
            edge_side="+X",
            leg_length_mm=25.0,
            bend_angle_deg=90.0,
            bend_radius_mm=2.0,
            direction="+Z",
            start_inset_mm=0.0,
            end_inset_mm=0.0,
            relief_type="none",
            relief_width_mm=None,
            relief_depth_mm=None,
            vol_before=12000.0,
        )

    # Propagate mocked addon exceptions
    def _boom(**kwargs: Any) -> Any:
        raise ValueError("addon boom")

    sm_cmd.SMMakeWall = _boom  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="addon boom"):
        sheetmetal_addon.execute_addon_bend(
            doc,
            body,
            kind="flange",
            edge_side="+X",
            leg_length_mm=25.0,
            bend_angle_deg=90.0,
            bend_radius_mm=2.0,
            direction="+Z",
            start_inset_mm=0.0,
            end_inset_mm=0.0,
            relief_type="none",
            relief_width_mm=None,
            relief_depth_mm=None,
            vol_before=12000.0,
        )


def test_mocked_addon_unfold_dxf_modes_and_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _clear_addon_modules(monkeypatch)
    sm_unfold_cmd = types.ModuleType("SheetMetalUnfoldCmd")
    sm_unfold_cmd.SMUnfoldUnattended = lambda body, **kwargs: {  # type: ignore[attr-defined]
        "dxf": "0\nSECTION\n2\nHEADER\n0\nENDSEC\n0\nEOF\n",
        "flat_length_mm": 130.0,
        "flat_width_mm": 60.0,
        "bend_lines": [
            {
                "edge_side": "+X",
                "x1": 102.0,
                "y1": 0.0,
                "x2": 102.0,
                "y2": 60.0,
                "bend_direction": "UP",
                "bend_angle_deg": 90.0,
            }
        ],
    }
    monkeypatch.setitem(sys.modules, "SheetMetalUnfoldCmd", sm_unfold_cmd)

    doc = _FakeDoc()
    body = _FakeBody()
    out_dxf = tmp_path / "unfold_dict.dxf"
    res = sheetmetal_addon.execute_addon_unfold_dxf(doc, body, out_path=out_dxf, k_factor=0.38)
    assert res["backend_used"] == "sheetmetal_addon"
    assert res["flat_length_mm"] == 130.0
    assert res["bend_count"] == 1
    assert res["size_bytes"] > 0
    assert out_dxf.is_file()

    # Shape exportDxf path
    sm_unfold_cmd.SMUnfoldUnattended = lambda body, **kwargs: _FakeShape(x_len=145.0, y_len=65.0)  # type: ignore[attr-defined]
    out_dxf2 = tmp_path / "unfold_shape.dxf"
    res2 = sheetmetal_addon.execute_addon_unfold_dxf(doc, body, out_path=out_dxf2)
    assert res2["backend_used"] == "sheetmetal_addon"
    assert res2["flat_length_mm"] == 145.0
    assert res2["flat_width_mm"] == 65.0
    assert out_dxf2.stat().st_size > 0

    # Empty DXF content must raise
    sm_unfold_cmd.SMUnfoldUnattended = lambda body, **kwargs: "   \n  "  # type: ignore[attr-defined]
    with pytest.raises(RuntimeError, match="empty DXF"):
        sheetmetal_addon.execute_addon_unfold_dxf(doc, body, out_path=tmp_path / "empty.dxf")

    # Missing hook raises actionable error
    _clear_addon_modules(monkeypatch)
    sm_cmd_only = types.ModuleType("SheetMetalCmd")
    sm_cmd_only.smMakeWall = lambda **kwargs: _FakeShape()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "SheetMetalCmd", sm_cmd_only)
    with pytest.raises(RuntimeError, match="does not expose a supported callable hook"):
        sheetmetal_addon.resolve_backend(
            "sheetmetal_addon", has_spec=True, operation="export_flat_pattern_dxf"
        )

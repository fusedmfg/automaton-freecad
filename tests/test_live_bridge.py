"""Live headless FreeCAD integration tests for the Phase 0 loopback bridge."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from automaton_freecad.bridge import FreeCADBridge
from automaton_freecad.discovery import discover_freecad_cmd
from automaton_freecad.protocol import BridgeError, ExtrudeBoxResult


def _require_freecad() -> None:
    inst = discover_freecad_cmd()
    live_required = os.environ.get("AUTOMATON_FREECAD_LIVE_TESTS") == "1"
    if inst is None:
        if live_required:
            pytest.fail("AUTOMATON_FREECAD_LIVE_TESTS=1 is set, but FreeCADCmd could not be found.")
        pytest.skip("FreeCADCmd not installed (set AUTOMATON_FREECAD_LIVE_TESTS=1 to require).")


@pytest.mark.live_freecad
def test_bridge_lifecycle_box_export_and_rollback(tmp_path: Path) -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        hello = bridge.ensure_started()
        assert hello.freecad_version
        assert hello.workbenches.get("Part") is True
        assert hello.workbenches.get("PartDesign") is True
        assert hello.workbenches.get("Sketcher") is True
        assert bridge.call("ping") == {"pong": True}

        status = bridge.call("get_status")
        assert status["documents"] == []

        doc = bridge.call("new_document", {"name": "LiveBoxDoc"})
        doc_name = doc["name"]
        assert doc["active"] is True

        raw_box = bridge.call(
            "extrude_box",
            {
                "length_mm": 50.0,
                "width_mm": 40.0,
                "height_mm": 30.0,
                "plane": "TopXY",
                "origin_mm": [0.0, 0.0, 0.0],
                "document_name": doc_name,
            },
        )
        box = ExtrudeBoxResult.model_validate(raw_box)
        assert box.verification.valid is True
        assert box.verification.recompute_errors == []
        assert box.verification.volume_mm3 == pytest.approx(60000.0, rel=1e-5)
        assert box.verification.surface_area_mm2 == pytest.approx(9400.0, rel=1e-5)
        assert box.verification.bounding_box_mm is not None
        bb = box.verification.bounding_box_mm
        assert (bb.x_max - bb.x_min) == pytest.approx(50.0, rel=1e-5)
        assert (bb.y_max - bb.y_min) == pytest.approx(40.0, rel=1e-5)
        assert (bb.z_max - bb.z_min) == pytest.approx(30.0, rel=1e-5)

        step_path = tmp_path / "box.step"
        exported = bridge.call(
            "export_model",
            {"output_path": str(step_path), "document_name": doc_name},
        )
        assert exported["format"] == "step"
        assert step_path.is_file()
        assert step_path.stat().st_size > 100
        assert "ISO-10303-21" in step_path.read_text(encoding="utf-8", errors="ignore")[:200]

        docs_before = bridge.call("list_documents")
        obj_count_before = next(d["object_count"] for d in docs_before if d["name"] == doc_name)

        with pytest.raises(BridgeError):
            bridge.call(
                "extrude_box",
                {
                    "length_mm": -10.0,
                    "width_mm": 20.0,
                    "height_mm": 30.0,
                    "document_name": doc_name,
                },
            )

        docs_after = bridge.call("list_documents")
        obj_count_after = next(d["object_count"] for d in docs_after if d["name"] == doc_name)
        assert obj_count_after == obj_count_before

        closed = bridge.call("close_document", {"name": doc_name})
        assert closed["closed"] == doc_name
    finally:
        bridge.close()
    assert bridge.worker_pid is None


@pytest.mark.live_freecad
def test_bridge_recovers_after_worker_crash() -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        bridge.ensure_started()
        first_pid = bridge.worker_pid
        assert first_pid is not None
        assert bridge._proc is not None
        bridge._proc.kill()
        bridge._proc.wait(timeout=5.0)

        # Next call detects the dead worker, respawns transparently, and succeeds.
        assert bridge.call("ping") == {"pong": True}
        second_pid = bridge.worker_pid
        assert second_pid is not None
        assert second_pid != first_pid
    finally:
        bridge.close()
    assert bridge.worker_pid is None

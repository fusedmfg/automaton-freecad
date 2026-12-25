"""Headless unit tests validating the 18-model benchmark catalog and reporters."""

from __future__ import annotations

import json
from pathlib import Path

from benchmark import (
    BENCHMARK_MODELS,
    ModelRunResult,
    render_summary_markdown,
    write_summary_json,
)

EXPECTED_IDS = [
    "01_iso_spur_gear",
    "02_ansi_helical_pinion",
    "03_gear_reduction_plate",
    "04_iso_m12_hex_bolt",
    "05_ansi_quarter20_nut",
    "06_stepped_drive_shaft",
    "07_nema17_mount_plate",
    "08_gusseted_l_bracket",
    "09_electronics_enclosure",
    "10_six_bolt_pipe_flange",
    "11_manifold_block",
    "12_bearing_pillow_block",
    "13_lofted_transition_duct",
    "14_swept_hydraulic_tube",
    "15_molded_housing_draft_ribs",
    "16_spline_cam_pattern_mirror",
    "17_sheet_metal_chassis",
    "18_gearbox_assembly_and_draft",
]


def test_benchmark_catalog_matches_plan_matrix() -> None:
    assert len(BENCHMARK_MODELS) == 18
    assert [m.model_id for m in BENCHMARK_MODELS] == EXPECTED_IDS
    for spec in BENCHMARK_MODELS:
        assert spec.domain.strip()
        assert spec.title.strip()
        assert "step" in spec.expected_formats
        assert "png" in spec.expected_formats
        assert callable(spec.builder)


def test_benchmark_summary_markdown_and_json(tmp_path: Path) -> None:
    sample = [
        ModelRunResult(
            model_id="01_iso_spur_gear",
            domain="Power Transmission",
            title="ISO 53 Spur Gear",
            status="PASS",
            duration_s=1.25,
            tool_calls=6,
            unique_tools=["cad_create_gear", "cad_export_model"],
            volume_mm3=12345.6,
            size_mm=[52.0, 52.0, 12.0],
            artifacts=[str(tmp_path / "01.step"), str(tmp_path / "01.png")],
        ),
        ModelRunResult(
            model_id="02_ansi_helical_pinion",
            domain="Power Transmission",
            title="ANSI Helical Pinion",
            status="FAIL",
            duration_s=0.45,
            tool_calls=2,
            unique_tools=["cad_create_gear"],
            error="RuntimeError: boom",
        ),
    ]
    md = render_summary_markdown(sample)
    assert "(1/2 PASS)" in md
    assert "`01_iso_spur_gear`" in md
    assert "RuntimeError: boom" in md

    json_path = tmp_path / "summary.json"
    write_summary_json(sample, json_path)
    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["total_models"] == 2
    assert data["passed"] == 1
    assert data["failed"] == 1
    assert data["unique_tools_exercised"] == 2

"""Live headless FreeCAD tests executing all 18 engineering benchmark models."""

from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path

import pytest

from automaton_freecad.bridge import FreeCADBridge
from automaton_freecad.discovery import discover_freecad_cmd
from benchmark import (
    BENCHMARK_MODELS,
    BenchmarkModelSpec,
    McpToolClient,
    ModelRunResult,
    render_summary_markdown,
    run_single_model,
    write_summary_json,
)


def _require_freecad() -> None:
    inst = discover_freecad_cmd()
    live_required = os.environ.get("AUTOMATON_FREECAD_LIVE_TESTS") == "1"
    if inst is None:
        if live_required:
            pytest.fail("AUTOMATON_FREECAD_LIVE_TESTS=1 is set, but FreeCADCmd could not be found.")
        pytest.skip("FreeCADCmd not installed (set AUTOMATON_FREECAD_LIVE_TESTS=1 to require).")


@pytest.fixture(scope="module")
def benchmark_env(
    tmp_path_factory: pytest.TempPathFactory,
) -> Generator[tuple[McpToolClient, Path, list[ModelRunResult]], None, None]:
    _require_freecad()
    out_env = os.environ.get("AUTOMATON_FREECAD_BENCHMARK_OUT")
    out_dir = Path(out_env).resolve() if out_env else tmp_path_factory.mktemp("benchmark_18")
    out_dir.mkdir(parents=True, exist_ok=True)
    bridge = FreeCADBridge()
    client = McpToolClient(bridge)
    results: list[ModelRunResult] = []
    try:
        yield client, out_dir, results
    finally:
        if results:
            write_summary_json(results, out_dir / "summary.json")
            (out_dir / "summary.md").write_text(render_summary_markdown(results), encoding="utf-8")
        client.close()
        bridge.close()


@pytest.mark.live_freecad
@pytest.mark.parametrize("spec", BENCHMARK_MODELS, ids=[m.model_id for m in BENCHMARK_MODELS])
def test_live_benchmark_model(
    spec: BenchmarkModelSpec,
    benchmark_env: tuple[McpToolClient, Path, list[ModelRunResult]],
) -> None:
    client, out_dir, results = benchmark_env
    res = run_single_model(client, spec, out_dir, png_width=480, png_height=360)
    results.append(res)
    assert res.status == "PASS", f"Benchmark model '{spec.model_id}' failed: {res.error}"
    assert res.volume_mm3 > 0.0
    got_exts = {Path(a).suffix.lstrip(".").lower() for a in res.artifacts}
    assert set(spec.expected_formats).issubset(got_exts), (
        f"Model '{spec.model_id}' missing formats: "
        f"expected={spec.expected_formats}, got={sorted(got_exts)}"
    )

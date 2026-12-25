"""18-model engineering benchmark suite exercising Automaton-FreeCAD MCP tools live."""

from __future__ import annotations

from .models import BENCHMARK_MODELS
from .runner import (
    BenchmarkModelSpec,
    McpToolClient,
    ModelRunResult,
    render_summary_markdown,
    run_benchmark,
    run_single_model,
    write_summary_json,
)

__all__ = [
    "BENCHMARK_MODELS",
    "BenchmarkModelSpec",
    "McpToolClient",
    "ModelRunResult",
    "render_summary_markdown",
    "run_benchmark",
    "run_single_model",
    "write_summary_json",
]

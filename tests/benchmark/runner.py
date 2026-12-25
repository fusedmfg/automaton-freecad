"""MCP benchmark runner, independent artifact verifiers, and Markdown/JSON reporting."""

from __future__ import annotations

import asyncio
import json
import struct
import time
import warnings
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from automaton_freecad.bridge import FreeCADBridge
from automaton_freecad.server import create_server


class McpToolClient:
    """Thin synchronous wrapper over MCPServer.call_tool backed by a real FreeCADBridge."""

    def __init__(self, bridge: FreeCADBridge, server: MCPServer | None = None) -> None:
        self._bridge = bridge
        self._server = server if server is not None else create_server(bridge=bridge)
        self._loop = asyncio.new_event_loop()
        self.called_tools: list[str] = []
        self._open_docs: list[str] = []

    def close(self) -> None:
        try:
            self._loop.run_until_complete(self._loop.shutdown_asyncgens())
        finally:
            self._loop.close()

    def reset_tracking(self) -> None:
        self.called_tools.clear()
        self._open_docs.clear()

    def open_documents(self) -> list[str]:
        return list(self._open_docs)

    def _invoke(self, tool_name: str, kwargs: dict[str, Any]) -> Any:
        result = self._loop.run_until_complete(self._server.call_tool(tool_name, kwargs))
        self.called_tools.append(tool_name)
        if result.is_error:
            err_parts = [str(getattr(c, "text", c)) for c in (result.content or ())]
            detail = " | ".join(err_parts) or "unknown MCP tool error"
            raise RuntimeError(f"MCP tool '{tool_name}' failed: {detail}")
        if result.structured_content is None:
            raise RuntimeError(f"MCP tool '{tool_name}' returned no structured_content.")
        return result.structured_content

    def call(self, tool_name: str, **kwargs: Any) -> dict[str, Any]:
        payload = self._invoke(tool_name, kwargs)
        if not isinstance(payload, dict):
            raise RuntimeError(
                f"Expected dict structured_content from '{tool_name}', got {type(payload)}."
            )
        if tool_name in ("cad_new_document", "cad_open_document"):
            name = payload.get("name")
            if isinstance(name, str) and name not in self._open_docs:
                self._open_docs.append(name)
        elif tool_name == "cad_close_document":
            closed = payload.get("closed")
            if isinstance(closed, str) and closed in self._open_docs:
                self._open_docs.remove(closed)
        return dict(payload)

    def call_list(self, tool_name: str, **kwargs: Any) -> list[Any]:
        payload = self._invoke(tool_name, kwargs)
        if (
            isinstance(payload, dict)
            and "result" in payload
            and isinstance(payload["result"], list)
        ):
            return list(payload["result"])
        if isinstance(payload, list):
            return list(payload)
        raise RuntimeError(
            f"Expected list structured_content from '{tool_name}', got {type(payload)}."
        )


def verify_png_shaded(
    png_path: Path, bg_rgb: tuple[int, int, int] = (245, 247, 250)
) -> dict[str, Any]:
    """Decode PNG IHDR/IDAT and verify shaded non-background geometry coverage."""
    data = png_path.read_bytes()
    assert len(data) > 500, f"PNG too small ({len(data)} bytes): {png_path}"
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"Invalid PNG signature: {png_path}"
    pos = 8
    width = 0
    height = 0
    bit_depth = 0
    color_type = 0
    idat = bytearray()
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        tag = data[pos + 4 : pos + 8]
        end = pos + 8 + length
        assert end + 4 <= len(data), f"Truncated PNG chunk {tag!r}: {png_path}"
        payload = data[pos + 8 : end]
        expected_crc = struct.unpack(">I", data[end : end + 4])[0]
        actual_crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        assert expected_crc == actual_crc, f"PNG CRC mismatch in chunk {tag!r}: {png_path}"
        pos = end + 4
        if tag == b"IHDR":
            width, height, bit_depth, color_type = struct.unpack(">IIBB", payload[:10])
        elif tag == b"IDAT":
            idat.extend(payload)
        elif tag == b"IEND":
            break
    assert width >= 32 and height >= 32, f"Unexpected PNG dimensions {width}x{height}"
    assert bit_depth == 8 and color_type == 2, (
        f"Expected 8-bit RGB PNG, got depth={bit_depth}, color_type={color_type}"
    )
    raw = zlib.decompress(bytes(idat))
    stride = width * 3 + 1
    assert len(raw) == stride * height, "Decoded PNG buffer length mismatch"
    non_bg = 0
    distinct_colors: set[tuple[int, int, int]] = set()
    for y in range(height):
        assert raw[y * stride] == 0, f"Unexpected PNG filter byte {raw[y * stride]} on row {y}"
        row = raw[y * stride + 1 : (y + 1) * stride]
        for x in range(0, len(row), 3):
            px = (row[x], row[x + 1], row[x + 2])
            if px != bg_rgb:
                non_bg += 1
                distinct_colors.add(px)
    frac = non_bg / (width * height)
    assert 0.03 < frac < 0.96, f"Unexpected foreground coverage {frac:.3f} in {png_path}"
    assert len(distinct_colors) >= 3, (
        f"Expected shaded geometry (>=3 colors), got {len(distinct_colors)} in {png_path}"
    )
    return {
        "width": width,
        "height": height,
        "coverage": round(frac, 4),
        "colors": len(distinct_colors),
    }


def verify_step_file(step_path: Path) -> None:
    assert step_path.is_file(), f"Missing STEP file: {step_path}"
    size = step_path.stat().st_size
    assert size > 500, f"STEP file too small ({size} bytes): {step_path}"
    text = step_path.read_text(encoding="utf-8", errors="ignore")
    for token in ("ISO-10303-21", "MANIFOLD_SOLID_BREP", "END-ISO-10303-21"):
        assert token in text, f"STEP missing required token '{token}': {step_path}"


def verify_brep_file(brep_path: Path) -> None:
    assert brep_path.is_file(), f"Missing BREP file: {brep_path}"
    size = brep_path.stat().st_size
    assert size > 200, f"BREP file too small ({size} bytes): {brep_path}"
    text = brep_path.read_text(encoding="utf-8", errors="ignore")
    assert "DBRep_DrawableShape" in text, f"Missing DBRep_DrawableShape marker in {brep_path}"


def verify_3mf_file(path: Path) -> None:
    assert path.is_file(), f"Missing 3MF file: {path}"
    size = path.stat().st_size
    assert size > 500, f"3MF file too small ({size} bytes): {path}"
    assert path.read_bytes()[:4] == b"PK\x03\x04", f"3MF missing ZIP magic header: {path}"
    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        assert "3D/3dmodel.model" in names, f"3MF missing 3D/3dmodel.model: {path}"


def verify_dxf_r12_file(path: Path) -> None:
    assert path.is_file(), f"Missing DXF file: {path}"
    size = path.stat().st_size
    assert size > 500, f"DXF file too small ({size} bytes): {path}"
    text = path.read_text(encoding="ascii")
    for token in ("AC1009", "LTYPE", "OUTER", "BEND_LINES", "POLYLINE", "VERTEX", "SEQEND", "EOF"):
        assert token in text, f"DXF missing required token '{token}': {path}"


def verify_pdf_file(path: Path) -> None:
    assert path.is_file(), f"Missing PDF file: {path}"
    data = path.read_bytes()
    assert len(data) > 1000, f"PDF file too small ({len(data)} bytes): {path}"
    assert data.startswith(b"%PDF-1.4"), f"PDF missing %PDF-1.4 header: {path}"
    assert b"/Type /Page" in data, f"PDF missing /Type /Page object: {path}"
    assert data.rstrip().endswith(b"%%EOF"), f"PDF missing %%EOF trailer: {path}"


def verify_svg_file(path: Path) -> None:
    assert path.is_file(), f"Missing SVG file: {path}"
    size = path.stat().st_size
    assert size > 500, f"SVG file too small ({size} bytes): {path}"
    text = path.read_text(encoding="utf-8")
    assert "<svg" in text and "</svg>" in text, f"Invalid SVG structure: {path}"
    assert "<polyline" in text or "<path" in text or "<line" in text, f"SVG has no geometry: {path}"


@dataclass(frozen=True)
class ModelBuildOutput:
    """Metrics and artifact paths returned by an individual benchmark recipe."""

    volume_mm3: float
    size_mm: list[float]
    artifacts: list[str]
    notes: str = ""


@dataclass(frozen=True)
class BenchmarkModelSpec:
    """Definition of one benchmark model in the 18-model engineering matrix."""

    model_id: str
    domain: str
    title: str
    expected_formats: tuple[str, ...]
    builder: Callable[[McpToolClient, Path, int, int], ModelBuildOutput]


@dataclass
class ModelRunResult:
    """Recorded execution result and verification metrics for one benchmark model."""

    model_id: str
    domain: str
    title: str
    status: str
    duration_s: float
    tool_calls: int
    unique_tools: list[str] = field(default_factory=list)
    volume_mm3: float = 0.0
    size_mm: list[float] = field(default_factory=list)
    artifacts: list[str] = field(default_factory=list)
    notes: str = ""
    error: str | None = None


def run_single_model(
    client: McpToolClient,
    spec: BenchmarkModelSpec,
    out_dir: Path,
    *,
    png_width: int = 480,
    png_height: int = 360,
) -> ModelRunResult:
    """Execute one benchmark model recipe and guarantee document cleanup."""
    model_dir = out_dir / spec.model_id
    model_dir.mkdir(parents=True, exist_ok=True)
    client.reset_tracking()
    t0 = time.perf_counter()
    try:
        out = spec.builder(client, model_dir, png_width, png_height)
        elapsed = time.perf_counter() - t0
        called = list(client.called_tools)
        unique_tools = sorted(set(called))
        return ModelRunResult(
            model_id=spec.model_id,
            domain=spec.domain,
            title=spec.title,
            status="PASS",
            duration_s=round(elapsed, 3),
            tool_calls=len(called),
            unique_tools=unique_tools,
            volume_mm3=round(out.volume_mm3, 2),
            size_mm=[round(v, 2) for v in out.size_mm],
            artifacts=list(out.artifacts),
            notes=out.notes,
        )
    except Exception as exc:
        elapsed = time.perf_counter() - t0
        called = list(client.called_tools)
        unique_tools = sorted(set(called))
        return ModelRunResult(
            model_id=spec.model_id,
            domain=spec.domain,
            title=spec.title,
            status="FAIL",
            duration_s=round(elapsed, 3),
            tool_calls=len(called),
            unique_tools=unique_tools,
            error=f"{exc.__class__.__name__}: {exc}",
        )
    finally:
        for doc_name in client.open_documents():
            try:
                client.call("cad_close_document", name=doc_name)
            except Exception as close_exc:
                warnings.warn(
                    f"Failed to close benchmark document '{doc_name}' for '{spec.model_id}': "
                    f"{close_exc}",
                    stacklevel=2,
                )


def run_benchmark(
    specs: list[BenchmarkModelSpec],
    out_dir: Path,
    *,
    bridge: FreeCADBridge | None = None,
    png_width: int = 480,
    png_height: int = 360,
) -> list[ModelRunResult]:
    """Execute a sequence of benchmark model specs over a shared persistent FreeCADBridge."""
    owns_bridge = bridge is None
    active_bridge = bridge if bridge is not None else FreeCADBridge()
    client = McpToolClient(active_bridge)
    results: list[ModelRunResult] = []
    try:
        for spec in specs:
            results.append(
                run_single_model(
                    client,
                    spec,
                    out_dir,
                    png_width=png_width,
                    png_height=png_height,
                )
            )
    finally:
        client.close()
        if owns_bridge:
            active_bridge.close()
    return results


def write_summary_json(results: list[ModelRunResult], path: Path) -> None:
    """Persist structured benchmark summary metrics to JSON."""
    all_tools = sorted({t for r in results for t in r.unique_tools})
    passed = sum(1 for r in results if r.status == "PASS")
    payload = {
        "total_models": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "total_duration_s": round(sum(r.duration_s for r in results), 3),
        "total_tool_calls": sum(r.tool_calls for r in results),
        "unique_tools_exercised": len(all_tools),
        "tools_exercised": all_tools,
        "models": [asdict(r) for r in results],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def render_summary_markdown(results: list[ModelRunResult]) -> str:
    """Render a concise Markdown summary table suitable for GitHub Actions job summaries."""
    passed = sum(1 for r in results if r.status == "PASS")
    total_s = sum(r.duration_s for r in results)
    all_tools = sorted({t for r in results for t in r.unique_tools})
    lines = [
        f"## 18-Model Live FreeCAD Benchmark ({passed}/{len(results)} PASS)",
        "",
        f"- **Total runtime:** {total_s:.2f} s",
        f"- **Unique MCP tools exercised:** {len(all_tools)}",
        f"- **Total tool invocations:** {sum(r.tool_calls for r in results)}",
        "",
        (
            "| ID | Domain | Model | Status | Tools | Volume (mm³) | Size (mm) | "
            "Time (s) | Artifacts |"
        ),
        "| :--- | :--- | :--- | :---: | :---: | ---: | :---: | ---: | :--- |",
    ]
    for r in results:
        size_str = " x ".join(f"{v:.1f}" for v in r.size_mm) if r.size_mm else "-"
        vol_str = f"{r.volume_mm3:,.1f}" if r.volume_mm3 > 0 else "—"
        exts = ", ".join(Path(a).suffix.lstrip(".").upper() for a in r.artifacts) or "—"
        status_cell = "PASS" if r.status == "PASS" else "FAIL"
        lines.append(
            f"| `{r.model_id}` | {r.domain} | {r.title} | {status_cell} "
            f"| {r.tool_calls} | {vol_str} | {size_str} | {r.duration_s:.2f} | {exts} |"
        )
        if r.error:
            lines.append(f"|  |  | *Error: {r.error}* |  |  |  |  |  |  |")
    lines.append("")
    return "\n".join(lines)

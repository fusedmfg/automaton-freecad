"""MCP stdio server exposing typed, closed-loop FreeCAD tools."""

from __future__ import annotations

import logging
import sys
from typing import Any

from mcp.server.mcpserver import MCPServer

from automaton_freecad import __version__
from automaton_freecad.bridge import FreeCADBridge
from automaton_freecad.protocol import (
    DocumentSummary,
    ExportFormat,
    ExportModelResult,
    ExtrudeBoxResult,
    PlaneName,
    StatusResult,
)

# Stdio MCP servers must never write log text to stdout.
logging.basicConfig(stream=sys.stderr, level=logging.INFO)

_BRIDGE: FreeCADBridge | None = None


def get_bridge() -> FreeCADBridge:
    global _BRIDGE
    if _BRIDGE is None:
        _BRIDGE = FreeCADBridge()
    return _BRIDGE


def create_server(bridge: FreeCADBridge | None = None) -> MCPServer:
    """Create and configure the Automaton-FreeCAD MCPServer instance."""
    mcp = MCPServer("automaton-freecad", version=__version__)

    def _active_bridge() -> FreeCADBridge:
        return bridge if bridge is not None else get_bridge()

    @mcp.tool()
    def cad_status() -> StatusResult:
        """Report FreeCAD version, worker health, available workbenches, and open documents."""
        b = _active_bridge()
        data: dict[str, Any] = b.call("get_status")
        inst = b.installation
        return StatusResult(
            server_version=__version__,
            freecad_cmd_path=str(inst.cmd_path) if inst is not None else "",
            freecad_version=str(data["freecad_version"]),
            worker_python_version=str(data["worker_python_version"]),
            worker_pid=b.worker_pid,
            workbenches={str(k): bool(v) for k, v in data["workbenches"].items()},
            documents=[DocumentSummary.model_validate(d) for d in data["documents"]],
        )

    @mcp.tool()
    def cad_new_document(name: str = "Model") -> DocumentSummary:
        """Create and activate a new headless FreeCAD document."""
        data = _active_bridge().call("new_document", {"name": name})
        return DocumentSummary.model_validate(data)

    @mcp.tool()
    def cad_list_documents() -> list[DocumentSummary]:
        """List all currently open FreeCAD documents."""
        data = _active_bridge().call("list_documents")
        return [DocumentSummary.model_validate(d) for d in data]

    @mcp.tool()
    def cad_close_document(name: str | None = None) -> dict[str, str]:
        """Close the named FreeCAD document, or the active document if omitted."""
        data: dict[str, Any] = _active_bridge().call("close_document", {"name": name})
        return {"closed": str(data["closed"])}

    @mcp.tool()
    def cad_extrude_box(
        length_mm: float,
        width_mm: float,
        height_mm: float,
        plane: PlaneName = "TopXY",
        origin_mm: list[float] | None = None,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> ExtrudeBoxResult:
        """Create a parametric PartDesign box via Sketch + Pad with closed-loop verification."""
        params: dict[str, Any] = {
            "length_mm": length_mm,
            "width_mm": width_mm,
            "height_mm": height_mm,
            "plane": plane,
            "origin_mm": origin_mm if origin_mm is not None else [0.0, 0.0, 0.0],
            "body_name": body_name,
            "document_name": document_name,
        }
        data = _active_bridge().call("extrude_box", params)
        return ExtrudeBoxResult.model_validate(data)

    @mcp.tool()
    def cad_export_model(
        output_path: str,
        format: ExportFormat | None = None,
        document_name: str | None = None,
        object_name: str | None = None,
    ) -> ExportModelResult:
        """Export document solids to STEP, BREP, or STL and verify a non-empty output file."""
        params: dict[str, Any] = {
            "output_path": output_path,
            "format": format,
            "document_name": document_name,
            "object_name": object_name,
        }
        data = _active_bridge().call("export_model", params)
        return ExportModelResult.model_validate(data)

    return mcp


def run_stdio_server() -> None:
    """Run the MCP server over stdio."""
    server = create_server()
    server.run(transport="stdio")

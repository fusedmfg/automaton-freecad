"""MCP stdio server exposing typed, closed-loop FreeCAD tools."""

from __future__ import annotations

import logging
import sys
from typing import Any

from mcp.server.mcpserver import MCPServer

from automaton_freecad import __version__
from automaton_freecad.bridge import FreeCADBridge
from automaton_freecad.protocol import (
    BoundingBoxResult,
    CreateSketchResult,
    DatumPlaneResult,
    DocumentSummary,
    EdgeInfo,
    ExportFormat,
    ExportModelResult,
    ExtrudeBoxResult,
    FaceInfo,
    FeatureSummary,
    GeometryCheckResult,
    MassPropertiesResult,
    NormalAxis,
    RotationAxis,
    SaveDocumentResult,
    SketchShape,
    SketchSummary,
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
    def cad_open_document(file_path: str) -> DocumentSummary:
        """Open an existing FreeCAD (.FCStd) document and make it active."""
        data = _active_bridge().call("open_document", {"file_path": file_path})
        return DocumentSummary.model_validate(data)

    @mcp.tool()
    def cad_save_document(
        file_path: str | None = None,
        document_name: str | None = None,
    ) -> SaveDocumentResult:
        """Save a FreeCAD document to disk (.FCStd) and verify a non-empty file."""
        data = _active_bridge().call(
            "save_document",
            {"file_path": file_path, "document_name": document_name},
        )
        return SaveDocumentResult.model_validate(data)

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
    def cad_create_datum_plane(
        base_plane: str = "TopXY",
        offset_mm: float = 0.0,
        angle_deg: float = 0.0,
        rotation_axis: RotationAxis = "X",
        plane_name: str = "DatumPlane",
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> DatumPlaneResult:
        """Create an offset and/or angled PartDesign::Plane attached to a reference plane."""
        data = _active_bridge().call(
            "create_datum_plane",
            {
                "base_plane": base_plane,
                "offset_mm": offset_mm,
                "angle_deg": angle_deg,
                "rotation_axis": rotation_axis,
                "plane_name": plane_name,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return DatumPlaneResult.model_validate(data)

    @mcp.tool()
    def cad_create_sketch(
        shapes: list[SketchShape],
        plane: str = "TopXY",
        offset_mm: float = 0.0,
        sketch_name: str = "Sketch",
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> CreateSketchResult:
        """Create a Sketcher::SketchObject with one or more 2D primitives (multi-loop supported).

        Supported kinds: rectangle, circle, ellipse, polygon, slot, spline, polyline.
        """
        data = _active_bridge().call(
            "create_sketch",
            {
                "shapes": [s.model_dump() for s in shapes],
                "plane": plane,
                "offset_mm": offset_mm,
                "sketch_name": sketch_name,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return CreateSketchResult.model_validate(data)

    @mcp.tool()
    def cad_list_sketches(
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> list[SketchSummary]:
        """List Sketcher::SketchObject instances in the document or target body."""
        data = _active_bridge().call(
            "list_sketches",
            {"body_name": body_name, "document_name": document_name},
        )
        return [SketchSummary.model_validate(s) for s in data]

    @mcp.tool()
    def cad_extrude_box(
        length_mm: float,
        width_mm: float,
        height_mm: float,
        plane: str = "TopXY",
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

    @mcp.tool()
    def cad_list_features(
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> list[FeatureSummary]:
        """List features inside the target body (or all document objects if multiple bodies)."""
        data = _active_bridge().call(
            "list_features",
            {"body_name": body_name, "document_name": document_name},
        )
        return [FeatureSummary.model_validate(f) for f in data]

    @mcp.tool()
    def cad_query_faces(
        body_name: str | None = None,
        document_name: str | None = None,
        surface_type: str | None = None,
        normal_axis: NormalAxis | None = None,
        min_area_mm2: float | None = None,
    ) -> list[FaceInfo]:
        """Inspect B-rep faces (1-based FaceN names) with optional surface/normal/area filters."""
        data = _active_bridge().call(
            "query_faces",
            {
                "body_name": body_name,
                "document_name": document_name,
                "surface_type": surface_type,
                "normal_axis": normal_axis,
                "min_area_mm2": min_area_mm2,
            },
        )
        return [FaceInfo.model_validate(f) for f in data]

    @mcp.tool()
    def cad_query_edges(
        body_name: str | None = None,
        document_name: str | None = None,
        curve_type: str | None = None,
        min_length_mm: float | None = None,
        max_length_mm: float | None = None,
        z_mm: float | None = None,
        z_tolerance_mm: float = 0.05,
    ) -> list[EdgeInfo]:
        """Inspect B-rep edges (1-based EdgeN names) with optional curve/length/Z filters."""
        data = _active_bridge().call(
            "query_edges",
            {
                "body_name": body_name,
                "document_name": document_name,
                "curve_type": curve_type,
                "min_length_mm": min_length_mm,
                "max_length_mm": max_length_mm,
                "z_mm": z_mm,
                "z_tolerance_mm": z_tolerance_mm,
            },
        )
        return [EdgeInfo.model_validate(e) for e in data]

    @mcp.tool()
    def cad_get_mass_properties(
        body_name: str | None = None,
        document_name: str | None = None,
        density_g_cm3: float | None = None,
    ) -> MassPropertiesResult:
        """Compute volume, surface area, center of mass, principal moments, and optional mass."""
        data = _active_bridge().call(
            "get_mass_properties",
            {
                "body_name": body_name,
                "document_name": document_name,
                "density_g_cm3": density_g_cm3,
            },
        )
        return MassPropertiesResult.model_validate(data)

    @mcp.tool()
    def cad_get_bounding_box(
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> BoundingBoxResult:
        """Return axis-aligned bounding box and overall X/Y/Z extents in millimeters."""
        data = _active_bridge().call(
            "get_bounding_box",
            {"body_name": body_name, "document_name": document_name},
        )
        return BoundingBoxResult.model_validate(data)

    @mcp.tool()
    def cad_check_geometry(
        body_name: str | None = None,
        document_name: str | None = None,
        run_bop_check: bool = True,
    ) -> GeometryCheckResult:
        """Run OpenCASCADE B-rep validity + optional BOP check and report topology counts."""
        data = _active_bridge().call(
            "check_geometry",
            {
                "body_name": body_name,
                "document_name": document_name,
                "run_bop_check": run_bop_check,
            },
        )
        return GeometryCheckResult.model_validate(data)

    return mcp


def run_stdio_server() -> None:
    """Run the MCP server over stdio."""
    server = create_server()
    server.run(transport="stdio")

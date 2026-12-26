"""MCP stdio server exposing typed, closed-loop FreeCAD tools."""

from __future__ import annotations

import logging
import sys
from dataclasses import asdict
from typing import Any

from mcp.server.mcpserver import MCPServer

from automaton_freecad import __version__
from automaton_freecad.bridge import FreeCADBridge
from automaton_freecad.engineering import (
    calculate_gear,
    generate_helical_cut_profile_mm,
    generate_involute_profile_mm,
    list_standard_threads,
    resolve_thread,
)
from automaton_freecad.protocol import (
    AddComponentResult,
    AssemblyResult,
    BendDirection,
    BindExpressionResult,
    BodyTransformResult,
    BomResult,
    BooleanOp,
    BoundingBoxResult,
    CenterLineOrientation,
    ComponentSummary,
    CreateGearResult,
    CreateSketchResult,
    CreateThreadResult,
    CutoutShape,
    CutoutTargetWall,
    DatumPlaneResult,
    DeleteFeatureResult,
    DetailViewResult,
    DocumentSummary,
    DrawingBomTableResult,
    DrawingCenterLineResult,
    DrawingCenterMarkResult,
    DrawingDimensionResult,
    DrawingFormat,
    DrawingGdtResult,
    DrawingResult,
    DrawingSurfaceFinishResult,
    DrawingTemplateName,
    DrawingViewsResult,
    DrawingViewType,
    EdgeInfo,
    EdgeSide,
    ExportDrawingResult,
    ExportFormat,
    ExportModelResult,
    ExtentType,
    ExtrudeBoxResult,
    FaceInfo,
    FeatureOperationResult,
    FeatureSummary,
    FlatPatternDxfResult,
    GdtCharacteristic,
    GearSpecResult,
    GearStandardName,
    GeometryCheckResult,
    GroundResult,
    HoleCutType,
    ImportFormat,
    ImportModelResult,
    InterferenceCheckResult,
    JointResult,
    JointType,
    ListVariablesResult,
    MassPropertiesResult,
    MaterialCondition,
    NormalAxis,
    ReliefCorners,
    ReliefKind,
    ReliefType,
    RenameFeatureResult,
    RevolveAxis,
    RotationAxis,
    SaveDocumentResult,
    SectionPlaneName,
    SectionViewResult,
    SheetMetalBackend,
    SheetMetalCapabilitiesResult,
    SheetMetalResult,
    ShellJoinType,
    SketchShape,
    SketchSummary,
    SplitBodyResult,
    SplitKeepMode,
    StatusResult,
    SuppressFeatureResult,
    SurfaceFinishType,
    SurfaceLaySymbol,
    SurfaceRoughnessParam,
    SweepMode,
    ThreadFilter,
    ThreadSpecResult,
    VariableMutationResult,
    VariableType,
    VariableValue,
    ViewportCaptureResult,
    ViewportView,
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
    def cad_extrude_cylinder(
        radius_mm: float,
        height_mm: float,
        plane: str = "TopXY",
        center_mm: list[float] | None = None,
        offset_mm: float = 0.0,
        cut: bool = False,
        symmetric: bool = False,
        reversed: bool = False,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> FeatureOperationResult:
        """Create a cylindrical PartDesign Pad (or Pocket cut) with closed-loop verification."""
        data = _active_bridge().call(
            "extrude_cylinder",
            {
                "radius_mm": radius_mm,
                "height_mm": height_mm,
                "plane": plane,
                "center_mm": center_mm if center_mm is not None else [0.0, 0.0],
                "offset_mm": offset_mm,
                "cut": cut,
                "symmetric": symmetric,
                "reversed": reversed,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return FeatureOperationResult.model_validate(data)

    @mcp.tool()
    def cad_extrude_from_sketch(
        sketch_name: str,
        length_mm: float | None = None,
        cut: bool = False,
        extent_type: ExtentType = "Length",
        symmetric: bool = False,
        reversed: bool = False,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> FeatureOperationResult:
        """Extrude (Pad) or cut (Pocket) an existing Sketcher::SketchObject."""
        data = _active_bridge().call(
            "extrude_from_sketch",
            {
                "sketch_name": sketch_name,
                "length_mm": length_mm,
                "cut": cut,
                "extent_type": extent_type,
                "symmetric": symmetric,
                "reversed": reversed,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return FeatureOperationResult.model_validate(data)

    @mcp.tool()
    def cad_revolve_profile(
        sketch_name: str,
        axis: RevolveAxis = "Z",
        angle_deg: float = 360.0,
        cut: bool = False,
        symmetric: bool = False,
        reversed: bool = False,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> FeatureOperationResult:
        """Revolve (Revolution) or groove-cut (Groove) a sketch around an axis."""
        data = _active_bridge().call(
            "revolve_profile",
            {
                "sketch_name": sketch_name,
                "axis": axis,
                "angle_deg": angle_deg,
                "cut": cut,
                "symmetric": symmetric,
                "reversed": reversed,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return FeatureOperationResult.model_validate(data)

    @mcp.tool()
    def cad_loft_profiles(
        sketch_names: list[str],
        ruled: bool = False,
        closed: bool = False,
        cut: bool = False,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> FeatureOperationResult:
        """Loft between 2 or more sketches in the same body (additive or subtractive)."""
        data = _active_bridge().call(
            "loft_profiles",
            {
                "sketch_names": sketch_names,
                "ruled": ruled,
                "closed": closed,
                "cut": cut,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return FeatureOperationResult.model_validate(data)

    @mcp.tool()
    def cad_sweep_profile(
        profile_sketch: str,
        path_sketch: str,
        mode: SweepMode = "Standard",
        cut: bool = False,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> FeatureOperationResult:
        """Sweep a profile sketch along a path sketch (AdditivePipe or SubtractivePipe)."""
        data = _active_bridge().call(
            "sweep_profile",
            {
                "profile_sketch": profile_sketch,
                "path_sketch": path_sketch,
                "mode": mode,
                "cut": cut,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return FeatureOperationResult.model_validate(data)

    @mcp.tool()
    def cad_create_hole(
        diameter_mm: float,
        through_all: bool = True,
        depth_mm: float | None = None,
        cut_type: HoleCutType = "None",
        cut_diameter_mm: float | None = None,
        cut_depth_mm: float | None = None,
        countersink_angle_deg: float = 90.0,
        reversed: bool = False,
        sketch_name: str | None = None,
        plane: str = "TopXY",
        center_mm: list[float] | None = None,
        offset_mm: float = 0.0,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> FeatureOperationResult:
        """Create a PartDesign::Hole (plain, counterbore, countersink, or counterdrill)."""
        data = _active_bridge().call(
            "create_hole",
            {
                "diameter_mm": diameter_mm,
                "through_all": through_all,
                "depth_mm": depth_mm,
                "cut_type": cut_type,
                "cut_diameter_mm": cut_diameter_mm,
                "cut_depth_mm": cut_depth_mm,
                "countersink_angle_deg": countersink_angle_deg,
                "reversed": reversed,
                "sketch_name": sketch_name,
                "plane": plane,
                "center_mm": center_mm,
                "offset_mm": offset_mm,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return FeatureOperationResult.model_validate(data)

    @mcp.tool()
    def cad_fillet_edges(
        radius_mm: float,
        edge_names: list[str] | None = None,
        all_edges: bool = False,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> FeatureOperationResult:
        """Apply a constant-radius PartDesign::Fillet to selected or all body edges."""
        data = _active_bridge().call(
            "fillet_edges",
            {
                "radius_mm": radius_mm,
                "edge_names": edge_names,
                "all_edges": all_edges,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return FeatureOperationResult.model_validate(data)

    @mcp.tool()
    def cad_chamfer_edges(
        size_mm: float,
        edge_names: list[str] | None = None,
        all_edges: bool = False,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> FeatureOperationResult:
        """Apply an equal-distance PartDesign::Chamfer to selected or all body edges."""
        data = _active_bridge().call(
            "chamfer_edges",
            {
                "size_mm": size_mm,
                "edge_names": edge_names,
                "all_edges": all_edges,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return FeatureOperationResult.model_validate(data)

    @mcp.tool()
    def cad_shell_body(
        thickness_mm: float,
        face_names: list[str],
        inward: bool = True,
        join_type: ShellJoinType = "Arc",
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> FeatureOperationResult:
        """Hollow out a body with PartDesign::Thickness by removing specified open faces."""
        data = _active_bridge().call(
            "shell_body",
            {
                "thickness_mm": thickness_mm,
                "face_names": face_names,
                "inward": inward,
                "join_type": join_type,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return FeatureOperationResult.model_validate(data)

    @mcp.tool()
    def cad_add_draft(
        angle_deg: float,
        face_names: list[str],
        neutral_plane_face: str,
        reversed: bool = False,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> FeatureOperationResult:
        """Apply a draft angle to specified faces relative to a neutral plane face."""
        data = _active_bridge().call(
            "add_draft",
            {
                "angle_deg": angle_deg,
                "face_names": face_names,
                "neutral_plane_face": neutral_plane_face,
                "reversed": reversed,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return FeatureOperationResult.model_validate(data)

    @mcp.tool()
    def cad_circular_pattern(
        occurrences: int,
        axis: RotationAxis = "Z",
        angle_deg: float = 360.0,
        feature_names: list[str] | None = None,
        reversed: bool = False,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> FeatureOperationResult:
        """Pattern features radially around an origin axis (PartDesign::PolarPattern)."""
        data = _active_bridge().call(
            "circular_pattern",
            {
                "occurrences": occurrences,
                "axis": axis,
                "angle_deg": angle_deg,
                "feature_names": feature_names,
                "reversed": reversed,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return FeatureOperationResult.model_validate(data)

    @mcp.tool()
    def cad_linear_pattern(
        occurrences: int,
        length_mm: float,
        axis: RotationAxis = "X",
        feature_names: list[str] | None = None,
        reversed: bool = False,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> FeatureOperationResult:
        """Pattern features linearly along an origin axis (PartDesign::LinearPattern)."""
        data = _active_bridge().call(
            "linear_pattern",
            {
                "occurrences": occurrences,
                "length_mm": length_mm,
                "axis": axis,
                "feature_names": feature_names,
                "reversed": reversed,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return FeatureOperationResult.model_validate(data)

    @mcp.tool()
    def cad_mirror_features(
        mirror_plane: str = "RightYZ",
        feature_names: list[str] | None = None,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> FeatureOperationResult:
        """Mirror features across a standard or datum plane (PartDesign::Mirrored)."""
        data = _active_bridge().call(
            "mirror_features",
            {
                "mirror_plane": mirror_plane,
                "feature_names": feature_names,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return FeatureOperationResult.model_validate(data)

    @mcp.tool()
    def cad_boolean_bodies(
        base_body: str,
        tool_bodies: list[str],
        operation: BooleanOp = "Fuse",
        document_name: str | None = None,
    ) -> FeatureOperationResult:
        """Perform a Fuse, Cut, or Common boolean between PartDesign bodies."""
        data = _active_bridge().call(
            "boolean_bodies",
            {
                "base_body": base_body,
                "tool_bodies": tool_bodies,
                "operation": operation,
                "document_name": document_name,
            },
        )
        return FeatureOperationResult.model_validate(data)

    @mcp.tool()
    def cad_calculate_thread(designation: str) -> ThreadSpecResult:
        """Calculate ISO 68-1/261 Metric or ANSI/ASME B1.1 Unified screw thread geometry."""
        spec = resolve_thread(designation)
        return ThreadSpecResult.model_validate(asdict(spec))

    @mcp.tool()
    def cad_list_standard_threads(standard: ThreadFilter = "all") -> list[str]:
        """List standard ISO Metric and/or ANSI Unified screw thread designations."""
        return list_standard_threads(standard)

    @mcp.tool()
    def cad_create_thread(
        designation: str,
        thread_length_mm: float,
        internal: bool = False,
        axial_start_mm: float = 0.0,
        left_handed: bool = False,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> CreateThreadResult:
        """Cut a physical 3D helical ISO/ANSI thread onto a cylindrical shaft or bore."""
        spec = resolve_thread(designation)
        profile = generate_helical_cut_profile_mm(
            spec,
            internal=internal,
            axial_start_mm=axial_start_mm,
        )
        data = _active_bridge().call(
            "create_thread",
            {
                "designation": spec.designation,
                "profile_rz_mm": [[r, z] for r, z in profile],
                "pitch_mm": spec.pitch_mm,
                "thread_length_mm": thread_length_mm,
                "left_handed": left_handed,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return CreateThreadResult(
            document_name=str(data["document_name"]),
            body_name=str(data["body_name"]),
            feature_name=str(data["feature_name"]),
            spec=ThreadSpecResult.model_validate(asdict(spec)),
            verification=data["verification"],
        )

    @mcp.tool()
    def cad_calculate_gear(
        teeth: int,
        module_or_dp: float,
        face_width_mm: float = 10.0,
        standard: GearStandardName = "ISO",
        pressure_angle_deg: float = 20.0,
        helix_angle_deg: float = 0.0,
        left_hand_helix: bool = False,
        profile_shift: float = 0.0,
        backlash_mm: float = 0.0,
        bore_diameter_mm: float | None = None,
        include_keyway: bool = False,
        mating_teeth: int | None = None,
    ) -> GearSpecResult:
        """Calculate ISO 53 / DIN 3960 or ANSI / AGMA 2001 spur or helical gear geometry."""
        spec = calculate_gear(
            teeth=teeth,
            module_or_dp=module_or_dp,
            face_width_mm=face_width_mm,
            standard=standard,
            pressure_angle_deg=pressure_angle_deg,
            helix_angle_deg=helix_angle_deg,
            left_hand_helix=left_hand_helix,
            profile_shift=profile_shift,
            backlash_mm=backlash_mm,
            bore_diameter_mm=bore_diameter_mm,
            include_keyway=include_keyway,
            mating_teeth=mating_teeth,
        )
        return GearSpecResult.model_validate(asdict(spec))

    @mcp.tool()
    def cad_create_gear(
        teeth: int,
        module_or_dp: float,
        face_width_mm: float = 10.0,
        standard: GearStandardName = "ISO",
        pressure_angle_deg: float = 20.0,
        helix_angle_deg: float = 0.0,
        left_hand_helix: bool = False,
        profile_shift: float = 0.0,
        backlash_mm: float = 0.0,
        bore_diameter_mm: float | None = None,
        include_keyway: bool = False,
        mating_teeth: int | None = None,
        points_per_flank: int = 6,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> CreateGearResult:
        """Build a 3D involute spur or helical gear with optional bore and DIN 6885 keyway."""
        spec = calculate_gear(
            teeth=teeth,
            module_or_dp=module_or_dp,
            face_width_mm=face_width_mm,
            standard=standard,
            pressure_angle_deg=pressure_angle_deg,
            helix_angle_deg=helix_angle_deg,
            left_hand_helix=left_hand_helix,
            profile_shift=profile_shift,
            backlash_mm=backlash_mm,
            bore_diameter_mm=bore_diameter_mm,
            include_keyway=include_keyway,
            mating_teeth=mating_teeth,
        )
        perimeter = generate_involute_profile_mm(spec, points_per_flank=points_per_flank)
        data = _active_bridge().call(
            "create_gear",
            {
                "perimeter_xy_mm": [[x, y] for x, y in perimeter],
                "face_width_mm": spec.face_width_mm,
                "helical_lead_mm": spec.helical_lead_mm,
                "left_hand_helix": spec.left_hand_helix,
                "bore_diameter_mm": spec.bore_diameter_mm,
                "keyway_width_mm": spec.keyway_width_mm,
                "keyway_depth_mm": spec.keyway_depth_mm,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return CreateGearResult(
            document_name=str(data["document_name"]),
            body_name=str(data["body_name"]),
            feature_name=str(data["feature_name"]),
            spec=GearSpecResult.model_validate(asdict(spec)),
            verification=data["verification"],
        )

    @mcp.tool()
    def cad_new_assembly(
        name: str = "Assembly",
        document_name: str | None = None,
    ) -> AssemblyResult:
        """Create a native FreeCAD 1.x / 26.x Assembly::AssemblyObject with a JointGroup."""
        data = _active_bridge().call(
            "new_assembly",
            {"name": name, "document_name": document_name},
        )
        return AssemblyResult.model_validate(data)

    @mcp.tool()
    def cad_add_component(
        source_object: str | None = None,
        file_path: str | None = None,
        component_name: str | None = None,
        use_link: bool = False,
        position_mm: list[float] | None = None,
        rotation_deg: list[float] | None = None,
        assembly_name: str | None = None,
        document_name: str | None = None,
    ) -> AddComponentResult:
        """Add an in-document object (or App::Link) or external STEP/BREP file to an assembly."""
        data = _active_bridge().call(
            "add_component",
            {
                "source_object": source_object,
                "file_path": file_path,
                "component_name": component_name,
                "use_link": use_link,
                "position_mm": position_mm,
                "rotation_deg": rotation_deg,
                "assembly_name": assembly_name,
                "document_name": document_name,
            },
        )
        return AddComponentResult.model_validate(data)

    @mcp.tool()
    def cad_set_component_transform(
        component_name: str,
        position_mm: list[float] | None = None,
        rotation_deg: list[float] | None = None,
        assembly_name: str | None = None,
        document_name: str | None = None,
    ) -> ComponentSummary:
        """Update an assembly component's world position and XYZ Euler rotation."""
        data = _active_bridge().call(
            "set_component_transform",
            {
                "component_name": component_name,
                "position_mm": position_mm,
                "rotation_deg": rotation_deg,
                "assembly_name": assembly_name,
                "document_name": document_name,
            },
        )
        return ComponentSummary.model_validate(data)

    @mcp.tool()
    def cad_ground_component(
        component_name: str,
        assembly_name: str | None = None,
        document_name: str | None = None,
    ) -> GroundResult:
        """Fix an assembly component in space via a native GroundedJoint."""
        data = _active_bridge().call(
            "ground_component",
            {
                "component_name": component_name,
                "assembly_name": assembly_name,
                "document_name": document_name,
            },
        )
        return GroundResult.model_validate(data)

    @mcp.tool()
    def cad_add_joint(
        component1: str,
        component2: str,
        element1: str = "",
        element2: str = "",
        joint_type: JointType = "Fixed",
        flip: bool = False,
        distance_mm: float = 0.0,
        angle_deg: float = 0.0,
        joint_name: str | None = None,
        assembly_name: str | None = None,
        document_name: str | None = None,
    ) -> JointResult:
        """Constrain two assembly components using a native FreeCAD Assembly joint and solve."""
        data = _active_bridge().call(
            "add_joint",
            {
                "component1": component1,
                "component2": component2,
                "element1": element1,
                "element2": element2,
                "joint_type": joint_type,
                "flip": flip,
                "distance_mm": distance_mm,
                "angle_deg": angle_deg,
                "joint_name": joint_name,
                "assembly_name": assembly_name,
                "document_name": document_name,
            },
        )
        return JointResult.model_validate(data)

    @mcp.tool()
    def cad_list_components(
        assembly_name: str | None = None,
        document_name: str | None = None,
    ) -> list[ComponentSummary]:
        """List all solid components in an assembly with ground state and world transforms."""
        data = _active_bridge().call(
            "list_components",
            {"assembly_name": assembly_name, "document_name": document_name},
        )
        return [ComponentSummary.model_validate(c) for c in data]

    @mcp.tool()
    def cad_check_interference(
        clearance_tolerance_mm3: float = 1e-3,
        assembly_name: str | None = None,
        document_name: str | None = None,
    ) -> InterferenceCheckResult:
        """Check every component pair in an assembly for volumetric interference."""
        data = _active_bridge().call(
            "check_interference",
            {
                "clearance_tolerance_mm3": clearance_tolerance_mm3,
                "assembly_name": assembly_name,
                "document_name": document_name,
            },
        )
        return InterferenceCheckResult.model_validate(data)

    @mcp.tool()
    def cad_extract_bom(
        density_g_cm3: float | None = None,
        assembly_name: str | None = None,
        document_name: str | None = None,
    ) -> BomResult:
        """Extract a grouped bill of materials with quantities, volumes, and optional mass."""
        data = _active_bridge().call(
            "extract_bom",
            {
                "density_g_cm3": density_g_cm3,
                "assembly_name": assembly_name,
                "document_name": document_name,
            },
        )
        return BomResult.model_validate(data)

    @mcp.tool()
    def cad_sheet_metal_base_wall(
        length_mm: float,
        width_mm: float,
        thickness_mm: float,
        bend_radius_mm: float | None = None,
        k_factor: float = 0.40,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> SheetMetalResult:
        """Create a parametric sheet-metal base wall with bend radius and K-factor metadata."""
        data = _active_bridge().call(
            "sheet_metal_base_wall",
            {
                "length_mm": length_mm,
                "width_mm": width_mm,
                "thickness_mm": thickness_mm,
                "bend_radius_mm": bend_radius_mm,
                "k_factor": k_factor,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return SheetMetalResult.model_validate(data)

    @mcp.tool()
    def cad_sheet_metal_flange(
        edge_side: EdgeSide,
        flange_length_mm: float,
        bend_angle_deg: float = 90.0,
        bend_radius_mm: float | None = None,
        direction: BendDirection = "+Z",
        start_inset_mm: float = 0.0,
        end_inset_mm: float = 0.0,
        relief_type: ReliefType = "none",
        relief_width_mm: float | None = None,
        relief_depth_mm: float | None = None,
        backend: SheetMetalBackend = "auto",
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> SheetMetalResult:
        """Add a bent flange along +X, -X, +Y, or -Y edge with K-factor bend allowance."""
        data = _active_bridge().call(
            "sheet_metal_flange",
            {
                "edge_side": edge_side,
                "flange_length_mm": flange_length_mm,
                "bend_angle_deg": bend_angle_deg,
                "bend_radius_mm": bend_radius_mm,
                "direction": direction,
                "start_inset_mm": start_inset_mm,
                "end_inset_mm": end_inset_mm,
                "relief_type": relief_type,
                "relief_width_mm": relief_width_mm,
                "relief_depth_mm": relief_depth_mm,
                "backend": backend,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return SheetMetalResult.model_validate(data)

    @mcp.tool()
    def cad_sheet_metal_hem(
        edge_side: EdgeSide,
        hem_length_mm: float,
        bend_radius_mm: float | None = None,
        direction: BendDirection = "+Z",
        start_inset_mm: float = 0.0,
        end_inset_mm: float = 0.0,
        relief_type: ReliefType = "none",
        relief_width_mm: float | None = None,
        relief_depth_mm: float | None = None,
        backend: SheetMetalBackend = "auto",
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> SheetMetalResult:
        """Add a 180-degree return safety hem along +X, -X, +Y, or -Y edge."""
        data = _active_bridge().call(
            "sheet_metal_hem",
            {
                "edge_side": edge_side,
                "hem_length_mm": hem_length_mm,
                "bend_radius_mm": bend_radius_mm,
                "direction": direction,
                "start_inset_mm": start_inset_mm,
                "end_inset_mm": end_inset_mm,
                "relief_type": relief_type,
                "relief_width_mm": relief_width_mm,
                "relief_depth_mm": relief_depth_mm,
                "backend": backend,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return SheetMetalResult.model_validate(data)

    @mcp.tool()
    def cad_sheet_metal_cutout(
        shape: CutoutShape,
        center_u_mm: float,
        center_v_mm: float,
        target_wall: CutoutTargetWall = "base",
        width_mm: float | None = None,
        height_mm: float | None = None,
        diameter_mm: float | None = None,
        slot_length_mm: float | None = None,
        slot_width_mm: float | None = None,
        corner_radius_mm: float = 0.0,
        angle_deg: float = 0.0,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> SheetMetalResult:
        """Cut a normal rectangle, circle, or slot hole through a sheet-metal wall."""
        data = _active_bridge().call(
            "sheet_metal_cutout",
            {
                "shape": shape,
                "center_u_mm": center_u_mm,
                "center_v_mm": center_v_mm,
                "target_wall": target_wall,
                "width_mm": width_mm,
                "height_mm": height_mm,
                "diameter_mm": diameter_mm,
                "slot_length_mm": slot_length_mm,
                "slot_width_mm": slot_width_mm,
                "corner_radius_mm": corner_radius_mm,
                "angle_deg": angle_deg,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return SheetMetalResult.model_validate(data)

    @mcp.tool()
    def cad_sheet_metal_jog(
        edge_side: EdgeSide,
        jog_height_mm: float,
        jog_length_mm: float,
        bend_angle_deg: float = 90.0,
        bend_radius_mm: float | None = None,
        direction: BendDirection = "+Z",
        start_inset_mm: float = 0.0,
        end_inset_mm: float = 0.0,
        relief_type: ReliefType = "none",
        relief_width_mm: float | None = None,
        relief_depth_mm: float | None = None,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> SheetMetalResult:
        """Add a double-bend Z-offset jog along +X, -X, +Y, or -Y edge."""
        data = _active_bridge().call(
            "sheet_metal_jog",
            {
                "edge_side": edge_side,
                "jog_height_mm": jog_height_mm,
                "jog_length_mm": jog_length_mm,
                "bend_angle_deg": bend_angle_deg,
                "bend_radius_mm": bend_radius_mm,
                "direction": direction,
                "start_inset_mm": start_inset_mm,
                "end_inset_mm": end_inset_mm,
                "relief_type": relief_type,
                "relief_width_mm": relief_width_mm,
                "relief_depth_mm": relief_depth_mm,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return SheetMetalResult.model_validate(data)

    @mcp.tool()
    def cad_sheet_metal_bend_relief(
        relief_type: ReliefKind,
        edge_side: EdgeSide | None = None,
        relief_width_mm: float | None = None,
        relief_depth_mm: float | None = None,
        corners: ReliefCorners = "both",
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> SheetMetalResult:
        """Apply rectangular, round, obround, or tear bend/corner reliefs to existing bends."""
        data = _active_bridge().call(
            "sheet_metal_bend_relief",
            {
                "relief_type": relief_type,
                "edge_side": edge_side,
                "relief_width_mm": relief_width_mm,
                "relief_depth_mm": relief_depth_mm,
                "corners": corners,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return SheetMetalResult.model_validate(data)

    @mcp.tool()
    def cad_sheet_metal_multi_flange(
        edge_sides: list[EdgeSide],
        flange_length_mm: float,
        bend_angle_deg: float = 90.0,
        bend_radius_mm: float | None = None,
        direction: BendDirection = "+Z",
        corner_gap_mm: float | None = None,
        relief_type: ReliefType = "none",
        relief_width_mm: float | None = None,
        relief_depth_mm: float | None = None,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> SheetMetalResult:
        """Add synchronized bent flanges on 2 to 4 unique edges with shared-corner clearance."""
        data = _active_bridge().call(
            "sheet_metal_multi_flange",
            {
                "edge_sides": edge_sides,
                "flange_length_mm": flange_length_mm,
                "bend_angle_deg": bend_angle_deg,
                "bend_radius_mm": bend_radius_mm,
                "direction": direction,
                "corner_gap_mm": corner_gap_mm,
                "relief_type": relief_type,
                "relief_width_mm": relief_width_mm,
                "relief_depth_mm": relief_depth_mm,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return SheetMetalResult.model_validate(data)

    @mcp.tool()
    def cad_sheet_metal_capabilities() -> SheetMetalCapabilitiesResult:
        """Report native and optional FreeCAD SheetMetal addon (SheetMetalCmd) capabilities."""
        data = _active_bridge().call("sheet_metal_capabilities", {})
        return SheetMetalCapabilitiesResult.model_validate(data)

    @mcp.tool()
    def cad_export_flat_pattern_dxf(
        output_path: str,
        backend: SheetMetalBackend = "auto",
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> FlatPatternDxfResult:
        """Unfold a sheet-metal body using its K-factor and export an ASCII flat-pattern DXF."""
        data = _active_bridge().call(
            "export_flat_pattern_dxf",
            {
                "output_path": output_path,
                "backend": backend,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return FlatPatternDxfResult.model_validate(data)

    @mcp.tool()
    def cad_new_drawing(
        template: DrawingTemplateName = "A4_Landscape",
        title: str = "Engineering Drawing",
        author: str = "Automaton-FreeCAD",
        page_name: str = "DrawingPage",
        document_name: str | None = None,
    ) -> DrawingResult:
        """Create a TechDraw::DrawPage with a built-in SVG sheet template."""
        data = _active_bridge().call(
            "new_drawing",
            {
                "template": template,
                "title": title,
                "author": author,
                "page_name": page_name,
                "document_name": document_name,
            },
        )
        return DrawingResult.model_validate(data)

    @mcp.tool()
    def cad_add_drawing_views(
        source_objects: list[str],
        views: list[DrawingViewType] | None = None,
        scale: float | None = None,
        page_name: str | None = None,
        document_name: str | None = None,
    ) -> DrawingViewsResult:
        """Add orthographic and/or isometric TechDraw views with auto-fit scaling."""
        data = _active_bridge().call(
            "add_drawing_views",
            {
                "source_objects": source_objects,
                "views": views,
                "scale": scale,
                "page_name": page_name,
                "document_name": document_name,
            },
        )
        return DrawingViewsResult.model_validate(data)

    @mcp.tool()
    def cad_add_section_view(
        source_objects: list[str] | None = None,
        plane: SectionPlaneName | None = None,
        offset_mm: float = 0.0,
        plane_origin_mm: list[float] | None = None,
        plane_normal: list[float] | None = None,
        flip_direction: bool = False,
        label: str = "A",
        parent_view_name: str | None = None,
        hatch_spacing_mm: float = 2.5,
        hatch_angle_deg: float = 45.0,
        scale: float | None = None,
        x_mm: float | None = None,
        y_mm: float | None = None,
        page_name: str | None = None,
        document_name: str | None = None,
    ) -> SectionViewResult:
        """Add a true B-rep cross-section view with scanline hatching and optional cut line."""
        data = _active_bridge().call(
            "add_section_view",
            {
                "source_objects": source_objects,
                "plane": plane,
                "offset_mm": offset_mm,
                "plane_origin_mm": plane_origin_mm,
                "plane_normal": plane_normal,
                "flip_direction": flip_direction,
                "label": label,
                "parent_view_name": parent_view_name,
                "hatch_spacing_mm": hatch_spacing_mm,
                "hatch_angle_deg": hatch_angle_deg,
                "scale": scale,
                "x_mm": x_mm,
                "y_mm": y_mm,
                "page_name": page_name,
                "document_name": document_name,
            },
        )
        return SectionViewResult.model_validate(data)

    @mcp.tool()
    def cad_add_detail_view(
        parent_view_name: str,
        radius_mm: float,
        center_x_mm: float = 0.0,
        center_y_mm: float = 0.0,
        magnification: float = 2.0,
        label: str = "B",
        x_mm: float | None = None,
        y_mm: float | None = None,
        page_name: str | None = None,
        document_name: str | None = None,
    ) -> DetailViewResult:
        """Add a magnified circular detail view clipped analytically from a parent view."""
        data = _active_bridge().call(
            "add_detail_view",
            {
                "parent_view_name": parent_view_name,
                "radius_mm": radius_mm,
                "center_x_mm": center_x_mm,
                "center_y_mm": center_y_mm,
                "magnification": magnification,
                "label": label,
                "x_mm": x_mm,
                "y_mm": y_mm,
                "page_name": page_name,
                "document_name": document_name,
            },
        )
        return DetailViewResult.model_validate(data)

    @mcp.tool()
    def cad_add_drawing_center_mark(
        view_name: str | None = None,
        x_mm: float | None = None,
        y_mm: float | None = None,
        radius_mm: float | None = None,
        extension_mm: float = 2.0,
        cross_size_mm: float = 2.5,
        gap_mm: float = 1.0,
        min_radius_mm: float = 0.5,
        page_name: str | None = None,
        document_name: str | None = None,
    ) -> DrawingCenterMarkResult:
        """Add center marks from circular edges on a view or at explicit (x_mm, y_mm)."""
        data = _active_bridge().call(
            "add_drawing_center_mark",
            {
                "view_name": view_name,
                "x_mm": x_mm,
                "y_mm": y_mm,
                "radius_mm": radius_mm,
                "extension_mm": extension_mm,
                "cross_size_mm": cross_size_mm,
                "gap_mm": gap_mm,
                "min_radius_mm": min_radius_mm,
                "page_name": page_name,
                "document_name": document_name,
            },
        )
        return DrawingCenterMarkResult.model_validate(data)

    @mcp.tool()
    def cad_add_drawing_center_line(
        start_mm: list[float] | None = None,
        end_mm: list[float] | None = None,
        view_name: str | None = None,
        orientation: CenterLineOrientation = "both",
        extension_mm: float = 4.0,
        page_name: str | None = None,
        document_name: str | None = None,
    ) -> DrawingCenterLineResult:
        """Add dash-dot centerlines explicitly or through a view's projected bounding-box center."""
        data = _active_bridge().call(
            "add_drawing_center_line",
            {
                "start_mm": start_mm,
                "end_mm": end_mm,
                "view_name": view_name,
                "orientation": orientation,
                "extension_mm": extension_mm,
                "page_name": page_name,
                "document_name": document_name,
            },
        )
        return DrawingCenterLineResult.model_validate(data)

    @mcp.tool()
    def cad_add_drawing_gdt(
        characteristic: GdtCharacteristic,
        tolerance_mm: float,
        target_x_mm: float,
        target_y_mm: float,
        diameter_zone: bool = False,
        material_condition: MaterialCondition = "RFS",
        datums: list[str] | None = None,
        datum_modifiers: list[MaterialCondition] | None = None,
        datum_feature_label: str | None = None,
        x_mm: float | None = None,
        y_mm: float | None = None,
        page_name: str | None = None,
        document_name: str | None = None,
    ) -> DrawingGdtResult:
        """Add a vector GD&T feature control frame with leader arrow and optional datum symbol."""
        data = _active_bridge().call(
            "add_drawing_gdt",
            {
                "characteristic": characteristic,
                "tolerance_mm": tolerance_mm,
                "target_x_mm": target_x_mm,
                "target_y_mm": target_y_mm,
                "diameter_zone": diameter_zone,
                "material_condition": material_condition,
                "datums": datums,
                "datum_modifiers": datum_modifiers,
                "datum_feature_label": datum_feature_label,
                "x_mm": x_mm,
                "y_mm": y_mm,
                "page_name": page_name,
                "document_name": document_name,
            },
        )
        return DrawingGdtResult.model_validate(data)

    @mcp.tool()
    def cad_add_drawing_surface_finish(
        value_um: float,
        x_mm: float,
        y_mm: float,
        symbol_type: SurfaceFinishType = "material_removal_required",
        parameter: SurfaceRoughnessParam = "Ra",
        upper_value_um: float | None = None,
        process_note: str | None = None,
        lay: SurfaceLaySymbol | None = None,
        leader_target_mm: list[float] | None = None,
        page_name: str | None = None,
        document_name: str | None = None,
    ) -> DrawingSurfaceFinishResult:
        """Add an ISO 1302 surface finish symbol with optional lay, process note, and leader."""
        data = _active_bridge().call(
            "add_drawing_surface_finish",
            {
                "value_um": value_um,
                "x_mm": x_mm,
                "y_mm": y_mm,
                "symbol_type": symbol_type,
                "parameter": parameter,
                "upper_value_um": upper_value_um,
                "process_note": process_note,
                "lay": lay,
                "leader_target_mm": leader_target_mm,
                "page_name": page_name,
                "document_name": document_name,
            },
        )
        return DrawingSurfaceFinishResult.model_validate(data)

    @mcp.tool()
    def cad_add_drawing_dimension(
        label: str,
        value_mm: float,
        view_name: str | None = None,
        page_name: str | None = None,
        document_name: str | None = None,
    ) -> DrawingDimensionResult:
        """Add a dimension callout annotation to a TechDraw page."""
        data = _active_bridge().call(
            "add_drawing_dimension",
            {
                "label": label,
                "value_mm": value_mm,
                "view_name": view_name,
                "page_name": page_name,
                "document_name": document_name,
            },
        )
        return DrawingDimensionResult.model_validate(data)

    @mcp.tool()
    def cad_add_bom_table(
        assembly_name: str | None = None,
        density_g_cm3: float | None = None,
        page_name: str | None = None,
        document_name: str | None = None,
    ) -> DrawingBomTableResult:
        """Insert a grouped assembly bill-of-materials table onto a TechDraw page."""
        data = _active_bridge().call(
            "add_bom_table",
            {
                "assembly_name": assembly_name,
                "density_g_cm3": density_g_cm3,
                "page_name": page_name,
                "document_name": document_name,
            },
        )
        return DrawingBomTableResult.model_validate(data)

    @mcp.tool()
    def cad_export_drawing(
        output_path: str,
        format: DrawingFormat | None = None,
        page_name: str | None = None,
        document_name: str | None = None,
    ) -> ExportDrawingResult:
        """Export a TechDraw page to vector PDF 1.4, SVG, or DXF with HLR hidden lines."""
        data = _active_bridge().call(
            "export_drawing",
            {
                "output_path": output_path,
                "format": format,
                "page_name": page_name,
                "document_name": document_name,
            },
        )
        return ExportDrawingResult.model_validate(data)

    @mcp.tool()
    def cad_export_model(
        output_path: str,
        format: ExportFormat | None = None,
        document_name: str | None = None,
        object_name: str | None = None,
    ) -> ExportModelResult:
        """Export document solids or an Assembly::AssemblyObject to STEP, BREP, STL, or 3MF."""
        params: dict[str, Any] = {
            "output_path": output_path,
            "format": format,
            "document_name": document_name,
            "object_name": object_name,
        }
        data = _active_bridge().call("export_model", params)
        return ExportModelResult.model_validate(data)

    @mcp.tool()
    def cad_capture_viewport(
        output_path: str,
        view: ViewportView = "isometric",
        width: int = 640,
        height: int = 480,
        deflection: float = 0.25,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> ViewportCaptureResult:
        """Render a shaded headless orthographic PNG of a body or assembly via z-buffering."""
        data = _active_bridge().call(
            "capture_viewport",
            {
                "output_path": output_path,
                "view": view,
                "width": width,
                "height": height,
                "deflection": deflection,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return ViewportCaptureResult.model_validate(data)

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

    @mcp.tool()
    def cad_add_variable(
        name: str,
        var_type: VariableType = "length",
        value: VariableValue | None = None,
        expression: str | None = None,
        varset_name: str = "Params",
        group: str = "Parameters",
        description: str = "",
        document_name: str | None = None,
    ) -> VariableMutationResult:
        """Add a typed parameter to an App::VarSet (creating the VarSet if needed).

        Provide exactly one of ``value`` or ``expression``. For signed lengths, use
        ``var_type="distance"`` because ``length`` rejects negative values.
        """
        data = _active_bridge().call(
            "add_variable",
            {
                "name": name,
                "var_type": var_type,
                "value": value,
                "expression": expression,
                "varset_name": varset_name,
                "group": group,
                "description": description,
                "document_name": document_name,
            },
        )
        return VariableMutationResult.model_validate(data)

    @mcp.tool()
    def cad_set_variable(
        name: str,
        value: VariableValue | None = None,
        expression: str | None = None,
        varset_name: str = "Params",
        document_name: str | None = None,
    ) -> VariableMutationResult:
        """Update an existing App::VarSet variable's value or expression and recompute.

        Provide exactly one of ``value`` or ``expression``. Setting a literal ``value``
        clears any prior expression binding so recompute cannot overwrite it.
        """
        data = _active_bridge().call(
            "set_variable",
            {
                "name": name,
                "value": value,
                "expression": expression,
                "varset_name": varset_name,
                "document_name": document_name,
            },
        )
        return VariableMutationResult.model_validate(data)

    @mcp.tool()
    def cad_list_variables(
        varset_name: str | None = None,
        document_name: str | None = None,
    ) -> ListVariablesResult:
        """List App::VarSet variables and object expression bindings in the document."""
        data = _active_bridge().call(
            "list_variables",
            {"varset_name": varset_name, "document_name": document_name},
        )
        return ListVariablesResult.model_validate(data)

    @mcp.tool()
    def cad_bind_expression(
        object_name: str,
        property_path: str,
        expression: str | None = None,
        document_name: str | None = None,
    ) -> BindExpressionResult:
        """Bind or clear (expression=None) a FreeCAD expression on an object property.

        Verifies recompute health across the document, unit compatibility against the
        property's original physical unit, and B-rep validity of all non-empty bodies.
        """
        data = _active_bridge().call(
            "bind_expression",
            {
                "object_name": object_name,
                "property_path": property_path,
                "expression": expression,
                "document_name": document_name,
            },
        )
        return BindExpressionResult.model_validate(data)

    @mcp.tool()
    def cad_delete_feature(
        feature_name: str,
        body_name: str | None = None,
        delete_profile_sketch: bool = False,
        document_name: str | None = None,
    ) -> DeleteFeatureResult:
        """Delete a PartDesign feature, rewiring downstream BaseFeature links and Body.Tip.

        Rolls back automatically if removing the feature breaks downstream dependent features
        (such as fillets referencing its edges). Protected origin objects cannot be deleted.
        """
        data = _active_bridge().call(
            "delete_feature",
            {
                "feature_name": feature_name,
                "body_name": body_name,
                "delete_profile_sketch": delete_profile_sketch,
                "document_name": document_name,
            },
        )
        return DeleteFeatureResult.model_validate(data)

    @mcp.tool()
    def cad_set_feature_suppressed(
        feature_name: str,
        suppressed: bool,
        body_name: str | None = None,
        document_name: str | None = None,
    ) -> SuppressFeatureResult:
        """Suppress or unsuppress a PartDesign feature and verify body state after recompute."""
        data = _active_bridge().call(
            "set_feature_suppressed",
            {
                "feature_name": feature_name,
                "suppressed": suppressed,
                "body_name": body_name,
                "document_name": document_name,
            },
        )
        return SuppressFeatureResult.model_validate(data)

    @mcp.tool()
    def cad_rename_feature(
        feature_name: str,
        new_label: str,
        document_name: str | None = None,
    ) -> RenameFeatureResult:
        """Update an object's human-readable Label without breaking internal Name references."""
        data = _active_bridge().call(
            "rename_feature",
            {
                "feature_name": feature_name,
                "new_label": new_label,
                "document_name": document_name,
            },
        )
        return RenameFeatureResult.model_validate(data)

    @mcp.tool()
    def cad_scale_body(
        scale_x: float,
        scale_y: float | None = None,
        scale_z: float | None = None,
        center_mm: list[float] | None = None,
        body_name: str | None = None,
        new_body_name: str | None = None,
        document_name: str | None = None,
    ) -> BodyTransformResult:
        """Create a new PartDesign::Body scaled uniformly or non-uniformly about center_mm.

        Omit both ``scale_y`` and ``scale_z`` for uniform scaling (exact analytical surfaces).
        Non-uniform scaling converts curved analytical surfaces to B-splines, which may report
        ``BOPAlgo GeomAbs_C0`` warnings under strict ``cad_check_geometry(run_bop_check=True)``.
        """
        data = _active_bridge().call(
            "scale_body",
            {
                "scale_x": scale_x,
                "scale_y": scale_y,
                "scale_z": scale_z,
                "center_mm": center_mm,
                "body_name": body_name,
                "new_body_name": new_body_name,
                "document_name": document_name,
            },
        )
        return BodyTransformResult.model_validate(data)

    @mcp.tool()
    def cad_mirror_body(
        plane: str = "RightYZ",
        offset_mm: float = 0.0,
        plane_origin_mm: list[float] | None = None,
        plane_normal: list[float] | None = None,
        body_name: str | None = None,
        new_body_name: str | None = None,
        document_name: str | None = None,
    ) -> BodyTransformResult:
        """Mirror a PartDesign::Body across a standard, datum, or custom plane into a new body."""
        data = _active_bridge().call(
            "mirror_body",
            {
                "plane": plane,
                "offset_mm": offset_mm,
                "plane_origin_mm": plane_origin_mm,
                "plane_normal": plane_normal,
                "body_name": body_name,
                "new_body_name": new_body_name,
                "document_name": document_name,
            },
        )
        return BodyTransformResult.model_validate(data)

    @mcp.tool()
    def cad_split_body(
        plane: str = "RightYZ",
        offset_mm: float = 0.0,
        plane_origin_mm: list[float] | None = None,
        plane_normal: list[float] | None = None,
        keep: SplitKeepMode = "both",
        body_name: str | None = None,
        positive_body_name: str | None = None,
        negative_body_name: str | None = None,
        document_name: str | None = None,
    ) -> SplitBodyResult:
        """Split a PartDesign::Body across a plane into valid positive/negative PartDesign bodies.

        Supports standard planes (TopXY/FrontXZ/RightYZ), datum planes, or custom plane_normal
        (+ optional plane_origin_mm). Multi-solid halves automatically enable AllowCompound.
        """
        data = _active_bridge().call(
            "split_body",
            {
                "plane": plane,
                "offset_mm": offset_mm,
                "plane_origin_mm": plane_origin_mm,
                "plane_normal": plane_normal,
                "keep": keep,
                "body_name": body_name,
                "positive_body_name": positive_body_name,
                "negative_body_name": negative_body_name,
                "document_name": document_name,
            },
        )
        return SplitBodyResult.model_validate(data)

    @mcp.tool()
    def cad_import_model(
        file_path: str,
        format: ImportFormat | None = None,
        object_name: str | None = None,
        as_body: bool | None = None,
        convert_mesh_to_solid: bool = False,
        mesh_tolerance_mm: float = 0.1,
        document_name: str | None = None,
    ) -> ImportModelResult:
        """Import a STEP, BREP, STL, or 3MF file into the active/named FreeCAD document.

        Enforces an explicit extension allowlist, rejects empty/corrupt files, validates
        B-rep or mesh topology, and reports world bounding-box and volume metrics.
        STEP/BREP solids wrap into a PartDesign::Body by default (pass ``as_body=False``
        for surface/shell imports). Watertight STL/3MF meshes can optionally be converted
        to a solid with ``convert_mesh_to_solid=True``.
        """
        data = _active_bridge().call(
            "import_model",
            {
                "file_path": file_path,
                "format": format,
                "object_name": object_name,
                "as_body": as_body,
                "convert_mesh_to_solid": convert_mesh_to_solid,
                "mesh_tolerance_mm": mesh_tolerance_mm,
                "document_name": document_name,
            },
        )
        return ImportModelResult.model_validate(data)

    return mcp


def run_stdio_server() -> None:
    """Run the MCP server over stdio."""
    server = create_server()
    server.run(transport="stdio")

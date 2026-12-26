"""Typed Pydantic v2 contracts for IPC and MCP closed-loop kernel verification."""

from __future__ import annotations

from typing import Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    model_validator,
)

PlaneName = Literal["TopXY", "FrontXZ", "RightYZ"]
RotationAxis = Literal["X", "Y", "Z"]
NormalAxis = Literal["+X", "-X", "+Y", "-Y", "+Z", "-Z"]
ExportFormat = Literal["step", "brep", "stl", "3mf"]
ImportFormat = Literal["step", "brep", "stl", "3mf"]
ExtentType = Literal["Length", "ThroughAll", "UpToFirst", "UpToLast"]
RevolveAxis = Literal["X", "Y", "Z", "H_Axis", "V_Axis"]
SweepMode = Literal["Standard", "Fixed", "Frenet"]
HoleCutType = Literal["None", "Counterbore", "Countersink", "Counterdrill"]
ShellJoinType = Literal["Arc", "Intersection"]
BooleanOp = Literal["Fuse", "Cut", "Common"]
ViewportView = Literal["isometric", "front", "back", "top", "bottom", "left", "right"]
ThreadStandardName = Literal["iso_metric", "ansi_unified"]
ThreadFilter = Literal["all", "iso_metric", "ansi_unified"]
GearStandardName = Literal["ISO", "Metric", "DIN", "ANSI", "AGMA", "DP"]
JointType = Literal[
    "Fixed",
    "Revolute",
    "Cylindrical",
    "Slider",
    "Ball",
    "Distance",
    "Parallel",
    "Perpendicular",
    "Angle",
]
EdgeSide = Literal["+X", "-X", "+Y", "-Y"]
BendDirection = Literal["+Z", "-Z"]
SheetMetalOperation = Literal[
    "base_wall",
    "flange",
    "hem",
    "cutout",
    "jog",
    "bend_relief",
    "multi_flange",
]
ReliefType = Literal["none", "rectangular", "round", "obround", "tear"]
ReliefKind = Literal["rectangular", "round", "obround", "tear"]
ReliefCorners = Literal["both", "start", "end"]
CutoutShape = Literal["rectangle", "circle", "slot"]
CutoutTargetWall = Literal[
    "base",
    "+X",
    "-X",
    "+Y",
    "-Y",
    "jog:+X",
    "jog:-X",
    "jog:+Y",
    "jog:-Y",
]
SheetMetalBackend = Literal["auto", "native", "sheetmetal_addon"]
SheetMetalBackendUsed = Literal["native", "sheetmetal_addon"]
DrawingTemplateName = Literal[
    "A4_Landscape",
    "A3_Landscape",
    "ANSI_A_Landscape",
    "ANSI_B_Landscape",
]
DrawingFormat = Literal["pdf", "svg", "dxf"]
DrawingViewType = Literal["front", "back", "top", "bottom", "right", "left", "isometric"]
SectionPlaneName = Literal["XY", "XZ", "YZ", "TopXY", "FrontXZ", "RightYZ"]
CenterLineOrientation = Literal["horizontal", "vertical", "both"]
GdtCharacteristic = Literal[
    "flatness",
    "straightness",
    "circularity",
    "cylindricity",
    "profile_line",
    "profile_surface",
    "perpendicularity",
    "angularity",
    "parallelism",
    "position",
    "concentricity",
    "symmetry",
    "circular_runout",
    "total_runout",
]
MaterialCondition = Literal["RFS", "MMC", "LMC"]
SurfaceFinishType = Literal[
    "basic",
    "material_removal_required",
    "material_removal_prohibited",
]
SurfaceRoughnessParam = Literal["Ra", "Rz", "Rmax", "Rt", "Rq"]
SurfaceLaySymbol = Literal["=", "perp", "X", "M", "C", "R", "P"]
SketchShapeKind = Literal[
    "rectangle",
    "circle",
    "ellipse",
    "polygon",
    "slot",
    "spline",
    "polyline",
]
VariableType = Literal["length", "distance", "angle", "float", "integer", "string", "bool"]
VariableValue = StrictBool | StrictInt | StrictFloat | StrictStr
SplitKeepMode = Literal["both", "positive", "negative"]
BodyTransformOp = Literal["scale", "mirror"]


class BridgeError(RuntimeError):
    """Raised when the FreeCAD worker bridge fails to start, communicate, or execute an RPC."""

    def __init__(
        self,
        message: str,
        *,
        error_type: str | None = None,
        remote_traceback: str | None = None,
    ) -> None:
        super().__init__(message)
        self.error_type = error_type
        self.remote_traceback = remote_traceback


class BoundingBoxMm(BaseModel):
    """Axis-aligned bounding box in millimeters."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    x_min: float
    y_min: float
    z_min: float
    x_max: float
    y_max: float
    z_max: float


class KernelVerification(BaseModel):
    """Closed-loop OpenCASCADE post-condition report returned by mutating CAD tools."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    valid: bool
    feature_name: str | None = None
    feature_state: list[str] = Field(default_factory=list)
    volume_mm3: float = 0.0
    surface_area_mm2: float = 0.0
    bounding_box_mm: BoundingBoxMm | None = None
    recompute_errors: list[str] = Field(default_factory=list)


class WorkerHello(BaseModel):
    """Initial handshake sent by the FreeCADCmd worker upon TCP connection."""

    model_config = ConfigDict(extra="ignore")

    type: Literal["hello"]
    token: str
    freecad_version: str
    python_version: str
    workbenches: dict[str, bool] = Field(default_factory=dict)


class RpcRequest(BaseModel):
    """Newline-delimited JSON-RPC request frame."""

    model_config = ConfigDict(extra="forbid")

    id: int
    method: str
    params: dict[str, Any] = Field(default_factory=dict)


class RpcError(BaseModel):
    """Error payload inside a worker RPC response."""

    model_config = ConfigDict(extra="ignore")

    type: str = "Error"
    message: str
    traceback: str | None = None


class RpcResponse(BaseModel):
    """Newline-delimited JSON-RPC response frame."""

    model_config = ConfigDict(extra="ignore")

    id: int
    result: Any | None = None
    error: RpcError | None = None


class DocumentSummary(BaseModel):
    """Summary of an open FreeCAD document."""

    model_config = ConfigDict(extra="forbid")

    name: str
    label: str
    object_count: int
    active: bool


class SaveDocumentResult(BaseModel):
    """Result payload returned by ``cad_save_document``."""

    model_config = ConfigDict(extra="forbid")

    document_name: str
    file_path: str
    size_bytes: int


class DatumPlaneResult(BaseModel):
    """Result payload returned by ``cad_create_datum_plane``."""

    model_config = ConfigDict(extra="forbid")

    document_name: str
    body_name: str
    plane_name: str
    base_plane: str
    offset_mm: float
    angle_deg: float
    rotation_axis: RotationAxis
    placement_origin_mm: list[float]
    normal: list[float]


class SketchShape(BaseModel):
    """Typed 2D sketch primitive specification for ``cad_create_sketch``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    kind: SketchShapeKind
    center_mm: list[float] = Field(default_factory=lambda: [0.0, 0.0])
    width_mm: float | None = None
    height_mm: float | None = None
    centered: bool = True
    radius_mm: float | None = None
    major_radius_mm: float | None = None
    minor_radius_mm: float | None = None
    sides: int | None = None
    rotation_deg: float = 0.0
    length_mm: float | None = None
    angle_deg: float = 0.0
    points_mm: list[list[float]] | None = None
    closed: bool = True

    @model_validator(mode="after")
    def _validate_kind_fields(self) -> Self:
        if len(self.center_mm) != 2:
            raise ValueError("center_mm must contain exactly 2 coordinates [x, y].")

        allowed_by_kind: dict[str, set[str]] = {
            "rectangle": {"center_mm", "width_mm", "height_mm", "centered"},
            "circle": {"center_mm", "radius_mm"},
            "ellipse": {"center_mm", "major_radius_mm", "minor_radius_mm", "angle_deg"},
            "polygon": {"center_mm", "sides", "radius_mm", "rotation_deg"},
            "slot": {"center_mm", "length_mm", "width_mm", "angle_deg"},
            "spline": {"points_mm", "closed"},
            "polyline": {"points_mm", "closed"},
        }
        allowed = allowed_by_kind[self.kind] | {"kind"}
        unexpected = sorted(f for f in self.model_fields_set if f not in allowed)
        if unexpected:
            raise ValueError(
                f"Sketch shape kind '{self.kind}' does not accept field(s): "
                f"{', '.join(unexpected)}."
            )

        if self.kind == "rectangle":
            if self.width_mm is None or self.width_mm <= 0.0:
                raise ValueError("rectangle requires positive width_mm.")
            if self.height_mm is None or self.height_mm <= 0.0:
                raise ValueError("rectangle requires positive height_mm.")
        elif self.kind == "circle":
            if self.radius_mm is None or self.radius_mm <= 0.0:
                raise ValueError("circle requires positive radius_mm.")
        elif self.kind == "ellipse":
            if self.major_radius_mm is None or self.major_radius_mm <= 0.0:
                raise ValueError("ellipse requires positive major_radius_mm.")
            if self.minor_radius_mm is None or self.minor_radius_mm <= 0.0:
                raise ValueError("ellipse requires positive minor_radius_mm.")
        elif self.kind == "polygon":
            if self.sides is None or self.sides < 3:
                raise ValueError("polygon requires sides >= 3.")
            if self.radius_mm is None or self.radius_mm <= 0.0:
                raise ValueError("polygon requires positive radius_mm.")
        elif self.kind == "slot":
            if self.width_mm is None or self.width_mm <= 0.0:
                raise ValueError("slot requires positive width_mm.")
            if self.length_mm is None or self.length_mm <= self.width_mm:
                raise ValueError("slot requires length_mm > width_mm.")
        elif self.kind in ("spline", "polyline"):
            min_pts = 3 if self.closed else 2
            if not self.points_mm or len(self.points_mm) < min_pts:
                raise ValueError(
                    f"{self.kind} requires at least {min_pts} points when closed={self.closed}."
                )
            for pt in self.points_mm:
                if len(pt) != 2:
                    raise ValueError(f"{self.kind} points must each have 2 coordinates [x, y].")
        return self


class CreateSketchResult(BaseModel):
    """Result payload returned by ``cad_create_sketch``."""

    model_config = ConfigDict(extra="forbid")

    document_name: str
    body_name: str
    sketch_name: str
    plane: str
    geometry_count: int
    wire_count: int
    closed_wire_count: int
    all_wires_closed: bool
    state: list[str]


class SketchSummary(BaseModel):
    """Summary of a sketch object returned by ``cad_list_sketches``."""

    model_config = ConfigDict(extra="forbid")

    name: str
    label: str
    body_name: str
    geometry_count: int
    wire_count: int
    all_wires_closed: bool
    state: list[str]


class ExtrudeBoxResult(BaseModel):
    """Result payload returned by ``cad_extrude_box``."""

    model_config = ConfigDict(extra="forbid")

    document_name: str
    body_name: str
    sketch_name: str
    feature_name: str
    plane: str
    verification: KernelVerification


class FeatureOperationResult(BaseModel):
    """Result payload returned by PartDesign solid/dress-up/pattern/boolean tools."""

    model_config = ConfigDict(extra="forbid")

    document_name: str
    body_name: str
    feature_name: str
    operation: str
    verification: KernelVerification


class ViewportCaptureResult(BaseModel):
    """Result payload returned by ``cad_capture_viewport``."""

    model_config = ConfigDict(extra="forbid")

    document_name: str
    body_name: str
    view: ViewportView
    width: int
    height: int
    triangle_count: int
    output_path: str
    size_bytes: int


class ThreadSpecResult(BaseModel):
    """Calculated ISO 68-1 / ASME B1.1 thread specification."""

    model_config = ConfigDict(extra="forbid")

    designation: str
    standard: ThreadStandardName
    series: str
    major_diameter_mm: float
    pitch_mm: float
    threads_per_inch: float | None = None
    fundamental_triangle_height_mm: float
    pitch_diameter_mm: float
    external_minor_diameter_mm: float
    internal_minor_diameter_mm: float
    thread_depth_external_mm: float
    thread_depth_internal_mm: float
    recommended_tap_drill_mm: float
    clearance_hole_close_mm: float
    clearance_hole_normal_mm: float
    clearance_hole_loose_mm: float
    flank_angle_deg: float


class CreateThreadResult(BaseModel):
    """Result payload returned by ``cad_create_thread``."""

    model_config = ConfigDict(extra="forbid")

    document_name: str
    body_name: str
    feature_name: str
    spec: ThreadSpecResult
    verification: KernelVerification


class GearSpecResult(BaseModel):
    """Calculated ISO 53 / ANSI AGMA 2001 gear specification."""

    model_config = ConfigDict(extra="forbid")

    standard: Literal["iso_metric_module", "ansi_agma_dp"]
    teeth: int
    normal_module_mm: float
    transverse_module_mm: float
    diametral_pitch: float
    pressure_angle_normal_deg: float
    pressure_angle_transverse_deg: float
    helix_angle_deg: float
    left_hand_helix: bool
    profile_shift: float
    backlash_mm: float
    pitch_diameter_mm: float
    base_diameter_mm: float
    tip_diameter_mm: float
    root_diameter_mm: float
    addendum_mm: float
    dedendum_mm: float
    whole_depth_mm: float
    circular_pitch_mm: float
    tooth_thickness_at_pitch_mm: float
    face_width_mm: float
    helical_lead_mm: float | None = None
    bore_diameter_mm: float | None = None
    keyway_width_mm: float | None = None
    keyway_depth_mm: float | None = None
    mating_center_distance_mm: float | None = None


class CreateGearResult(BaseModel):
    """Result payload returned by ``cad_create_gear``."""

    model_config = ConfigDict(extra="forbid")

    document_name: str
    body_name: str
    feature_name: str
    spec: GearSpecResult
    verification: KernelVerification


class AssemblyResult(BaseModel):
    """Result payload returned by ``cad_new_assembly``."""

    model_config = ConfigDict(extra="forbid")

    document_name: str
    assembly_name: str
    joint_group_name: str


class AddComponentResult(BaseModel):
    """Result payload returned by ``cad_add_component``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    assembly_name: str
    component_name: str
    source_label: str
    position_mm: list[float]
    bounding_box_mm: BoundingBoxMm


class ComponentSummary(BaseModel):
    """Summary of an assembly component."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    name: str
    label: str
    type_id: str
    grounded: bool
    position_mm: list[float]
    volume_mm3: float
    bounding_box_mm: BoundingBoxMm


class GroundResult(BaseModel):
    """Result payload returned by ``cad_ground_component``."""

    model_config = ConfigDict(extra="forbid")

    document_name: str
    assembly_name: str
    joint_name: str
    component_name: str
    grounded: bool


class JointResult(BaseModel):
    """Result payload returned by ``cad_add_joint``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    assembly_name: str
    joint_name: str
    joint_type: JointType
    component1: str
    component2: str
    solve_status: int
    component1_position_mm: list[float]
    component2_position_mm: list[float]


class InterferencePair(BaseModel):
    """Detected volumetric interference between two assembly components."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    component1: str
    component2: str
    overlap_volume_mm3: float
    overlap_bbox_mm: BoundingBoxMm


class InterferenceCheckResult(BaseModel):
    """Result payload returned by ``cad_check_interference``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    assembly_name: str
    component_count: int
    pair_count: int
    has_interference: bool
    interferences: list[InterferencePair]


class BomItem(BaseModel):
    """Grouped bill-of-materials line item."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    part_name: str
    quantity: int
    unit_volume_mm3: float
    unit_mass_grams: float | None = None
    size_mm: list[float]


class BomResult(BaseModel):
    """Result payload returned by ``cad_extract_bom``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    assembly_name: str
    total_components: int
    unique_parts: int
    items: list[BomItem]


class SheetMetalResult(BaseModel):
    """Result payload returned by sheet-metal feature operations."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    body_name: str
    operation: SheetMetalOperation
    bend_allowance_mm: float
    bend_count: int
    cutout_count: int = 0
    relief_count: int = 0
    backend_used: SheetMetalBackendUsed = "native"
    verification: KernelVerification


class BendLine(BaseModel):
    """2D bend centerline in the unfolded flat-pattern DXF."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    edge_side: EdgeSide
    x1: float
    y1: float
    x2: float
    y2: float
    bend_direction: Literal["UP", "DOWN"] = "UP"
    bend_angle_deg: float | None = None


class FlatPatternDxfResult(BaseModel):
    """Result payload returned by ``cad_export_flat_pattern_dxf``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    body_name: str
    output_path: str
    size_bytes: int
    flat_length_mm: float
    flat_width_mm: float
    bend_count: int
    cutout_count: int = 0
    relief_count: int = 0
    backend_used: SheetMetalBackendUsed = "native"
    bend_lines: list[BendLine]


class SheetMetalCapabilitiesResult(BaseModel):
    """Availability snapshot for native and optional SheetMetal addon backends."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    addon_installed: bool
    addon_version: str | None = None
    available_modules: list[str] = Field(default_factory=list)
    supported_addon_operations: list[str] = Field(default_factory=list)
    native_operations: list[str] = Field(default_factory=list)
    default_backend: SheetMetalBackendUsed = "native"


class DrawingResult(BaseModel):
    """Result payload returned by ``cad_new_drawing``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    page_name: str
    template: DrawingTemplateName
    width_mm: float
    height_mm: float
    title: str


class DrawingViewPlacement(BaseModel):
    """Placed view summary inside a TechDraw drawing page."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    name: str
    view_type: DrawingViewType
    x_mm: float
    y_mm: float


class DrawingViewsResult(BaseModel):
    """Result payload returned by ``cad_add_drawing_views``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    page_name: str
    scale: float
    views_added: list[DrawingViewPlacement]


class DrawingDimensionResult(BaseModel):
    """Result payload returned by ``cad_add_drawing_dimension``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    page_name: str
    annotation_name: str
    label: str
    value_mm: float
    dimension_count: int


class DrawingBomTableResult(BaseModel):
    """Result payload returned by ``cad_add_bom_table``."""

    model_config = ConfigDict(extra="forbid")

    document_name: str
    page_name: str
    annotation_name: str
    row_count: int
    total_components: int


class ExportDrawingResult(BaseModel):
    """Result payload returned by ``cad_export_drawing``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    page_name: str
    format: DrawingFormat
    output_path: str
    size_bytes: int
    view_count: int
    visible_edge_count: int
    hidden_edge_count: int
    hatch_line_count: int = 0
    annotation_count: int = 0


class SectionViewResult(BaseModel):
    """Result payload returned by ``cad_add_section_view``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    page_name: str
    view_name: str
    label: str
    x_mm: float
    y_mm: float
    scale: float
    plane_origin_mm: list[float]
    view_normal: list[float]
    parent_view_name: str | None = None
    cut_face_count: int
    hatch_line_count: int


class DetailViewResult(BaseModel):
    """Result payload returned by ``cad_add_detail_view``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    page_name: str
    view_name: str
    parent_view_name: str
    label: str
    x_mm: float
    y_mm: float
    scale: float
    magnification: float
    callout_center_sheet_mm: list[float]
    callout_radius_mm: float
    detail_radius_mm: float
    clipped_segment_count: int


class CenterMarkPlacement(BaseModel):
    """Single placed center mark in sheet millimeter coordinates."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    x_mm: float
    y_mm: float
    radius_mm: float


class DrawingCenterMarkResult(BaseModel):
    """Result payload returned by ``cad_add_drawing_center_mark``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    page_name: str
    annotation_name: str
    view_name: str | None = None
    marks_added: list[CenterMarkPlacement]
    total_center_marks: int


class CenterLineSegment(BaseModel):
    """Single dash-dot centerline segment in sheet millimeter coordinates."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    start_mm: list[float]
    end_mm: list[float]


class DrawingCenterLineResult(BaseModel):
    """Result payload returned by ``cad_add_drawing_center_line``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    page_name: str
    annotation_name: str
    view_name: str | None = None
    lines_added: list[CenterLineSegment]
    total_center_lines: int


class DrawingGdtResult(BaseModel):
    """Result payload returned by ``cad_add_drawing_gdt``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    page_name: str
    annotation_name: str
    characteristic: GdtCharacteristic
    tolerance_mm: float
    diameter_zone: bool
    material_condition: MaterialCondition
    datums: list[str]
    datum_feature_label: str | None = None
    x_mm: float
    y_mm: float
    gdt_count: int


class DrawingSurfaceFinishResult(BaseModel):
    """Result payload returned by ``cad_add_drawing_surface_finish``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    page_name: str
    annotation_name: str
    symbol_type: SurfaceFinishType
    parameter: SurfaceRoughnessParam
    value_um: float
    upper_value_um: float | None = None
    x_mm: float
    y_mm: float
    surface_finish_count: int


class ExportModelResult(BaseModel):
    """Result payload returned by ``cad_export_model``."""

    model_config = ConfigDict(extra="forbid")

    document_name: str
    object_names: list[str]
    format: ExportFormat
    output_path: str
    size_bytes: int


class FeatureSummary(BaseModel):
    """Summary of a body feature returned by ``cad_list_features``."""

    model_config = ConfigDict(extra="forbid")

    name: str
    label: str
    type_id: str
    state: list[str]
    is_tip: bool
    has_valid_shape: bool
    suppressed: bool = False


class FaceInfo(BaseModel):
    """Topological and geometric metadata for a single B-rep face."""

    model_config = ConfigDict(extra="forbid")

    name: str
    index: int
    surface_type: str
    area_mm2: float
    centroid_mm: list[float]
    normal: list[float]
    bounding_box_mm: BoundingBoxMm


class EdgeInfo(BaseModel):
    """Topological and geometric metadata for a single B-rep edge."""

    model_config = ConfigDict(extra="forbid")

    name: str
    index: int
    curve_type: str
    length_mm: float
    midpoint_mm: list[float]
    start_mm: list[float]
    end_mm: list[float]
    is_closed: bool
    bounding_box_mm: BoundingBoxMm


class MassPropertiesResult(BaseModel):
    """Mass properties report returned by ``cad_get_mass_properties``."""

    model_config = ConfigDict(extra="forbid")

    body_name: str
    volume_mm3: float
    surface_area_mm2: float
    center_of_mass_mm: list[float]
    principal_moments_mm5: list[float]
    density_g_cm3: float | None = None
    mass_grams: float | None = None
    bounding_box_mm: BoundingBoxMm


class BoundingBoxResult(BaseModel):
    """Bounding box report returned by ``cad_get_bounding_box``."""

    model_config = ConfigDict(extra="forbid")

    body_name: str
    bounding_box_mm: BoundingBoxMm
    size_mm: list[float]


class GeometryCheckResult(BaseModel):
    """B-rep validity and BOP check report returned by ``cad_check_geometry``."""

    model_config = ConfigDict(extra="forbid")

    body_name: str
    valid: bool
    solid_count: int
    shell_count: int
    face_count: int
    edge_count: int
    vertex_count: int
    volume_mm3: float
    bop_errors: list[str]
    feature_errors: list[str]


class StatusResult(BaseModel):
    """Status snapshot returned by ``cad_status``."""

    model_config = ConfigDict(extra="forbid")

    server_version: str
    freecad_cmd_path: str
    freecad_version: str
    worker_python_version: str
    worker_pid: int | None
    workbenches: dict[str, bool]
    documents: list[DocumentSummary]


class BodyStateSummary(BaseModel):
    """Post-recompute geometric summary of a PartDesign::Body."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    body_name: str
    valid: bool
    volume_mm3: float
    surface_area_mm2: float
    bounding_box_mm: BoundingBoxMm


class VariableInfo(BaseModel):
    """Metadata and evaluated value for a single App::VarSet variable."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    varset_name: str
    name: str
    var_type: str
    freecad_type: str
    group: str
    description: str
    value: VariableValue
    unit: str | None = None
    expression: str | None = None


class VariableMutationResult(BaseModel):
    """Result payload returned by ``cad_add_variable`` and ``cad_set_variable``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    varset_name: str
    created_varset: bool
    variable: VariableInfo
    affected_bodies: list[BodyStateSummary] = Field(default_factory=list)


class BoundExpressionInfo(BaseModel):
    """Active expression binding on a document object property."""

    model_config = ConfigDict(extra="forbid")

    object_name: str
    property_path: str
    expression: str


class ListVariablesResult(BaseModel):
    """Result payload returned by ``cad_list_variables``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    varsets: list[str]
    variables: list[VariableInfo]
    bound_expressions: list[BoundExpressionInfo]


class BindExpressionResult(BaseModel):
    """Result payload returned by ``cad_bind_expression``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    object_name: str
    property_path: str
    expression: str | None
    evaluated_value: VariableValue | None = None
    unit: str | None = None
    affected_bodies: list[BodyStateSummary] = Field(default_factory=list)


class DeleteFeatureResult(BaseModel):
    """Result payload returned by ``cad_delete_feature``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    body_name: str
    deleted_features: list[str]
    new_tip: str | None
    body_state: BodyStateSummary | None


class SuppressFeatureResult(BaseModel):
    """Result payload returned by ``cad_set_feature_suppressed``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    body_name: str
    feature_name: str
    suppressed: bool
    body_state: BodyStateSummary


class RenameFeatureResult(BaseModel):
    """Result payload returned by ``cad_rename_feature``."""

    model_config = ConfigDict(extra="forbid")

    document_name: str
    body_name: str | None
    name: str
    old_label: str
    new_label: str
    type_id: str


class BodyTransformResult(BaseModel):
    """Result payload returned by ``cad_scale_body`` and ``cad_mirror_body``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    source_body_name: str
    body_name: str
    operation: BodyTransformOp
    body_state: BodyStateSummary


class SplitBodyResult(BaseModel):
    """Result payload returned by ``cad_split_body``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    source_body_name: str
    keep: SplitKeepMode
    plane_origin_mm: list[float]
    plane_normal: list[float]
    original_volume_mm3: float
    created_bodies: list[BodyStateSummary]


class ImportModelResult(BaseModel):
    """Result payload returned by ``cad_import_model``."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    document_name: str
    object_name: str
    object_type: str
    format: ImportFormat
    file_path: str
    size_bytes: int = Field(ge=1)
    valid: bool
    solid_count: int = Field(ge=0)
    face_count: int = Field(ge=0)
    facet_count: int | None = None
    point_count: int | None = None
    is_watertight: bool | None = None
    volume_mm3: float
    surface_area_mm2: float
    bounding_box_mm: BoundingBoxMm
    size_mm: list[float] = Field(min_length=3, max_length=3)

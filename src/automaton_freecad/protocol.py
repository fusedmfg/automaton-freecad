"""Typed Pydantic v2 contracts for IPC and MCP closed-loop kernel verification."""

from __future__ import annotations

from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

PlaneName = Literal["TopXY", "FrontXZ", "RightYZ"]
RotationAxis = Literal["X", "Y", "Z"]
NormalAxis = Literal["+X", "-X", "+Y", "-Y", "+Z", "-Z"]
ExportFormat = Literal["step", "brep", "stl", "3mf"]
ExtentType = Literal["Length", "ThroughAll", "UpToFirst", "UpToLast"]
RevolveAxis = Literal["X", "Y", "Z", "H_Axis", "V_Axis"]
SweepMode = Literal["Standard", "Fixed", "Frenet"]
HoleCutType = Literal["None", "Counterbore", "Countersink", "Counterdrill"]
ShellJoinType = Literal["Arc", "Intersection"]
BooleanOp = Literal["Fuse", "Cut", "Common"]
ViewportView = Literal["isometric", "front", "back", "top", "bottom", "left", "right"]
SketchShapeKind = Literal[
    "rectangle",
    "circle",
    "ellipse",
    "polygon",
    "slot",
    "spline",
    "polyline",
]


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

    model_config = ConfigDict(extra="forbid")

    x_min: float
    y_min: float
    z_min: float
    x_max: float
    y_max: float
    z_max: float


class KernelVerification(BaseModel):
    """Closed-loop OpenCASCADE post-condition report returned by mutating CAD tools."""

    model_config = ConfigDict(extra="forbid")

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

    model_config = ConfigDict(extra="forbid")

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

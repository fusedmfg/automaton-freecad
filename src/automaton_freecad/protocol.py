"""Typed Pydantic v2 contracts for IPC and MCP closed-loop kernel verification."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

PlaneName = Literal["TopXY", "FrontXZ", "RightYZ"]
ExportFormat = Literal["step", "brep", "stl"]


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


class ExtrudeBoxResult(BaseModel):
    """Result payload returned by ``cad_extrude_box``."""

    model_config = ConfigDict(extra="forbid")

    document_name: str
    body_name: str
    sketch_name: str
    feature_name: str
    plane: PlaneName
    verification: KernelVerification


class ExportModelResult(BaseModel):
    """Result payload returned by ``cad_export_model``."""

    model_config = ConfigDict(extra="forbid")

    document_name: str
    object_names: list[str]
    format: ExportFormat
    output_path: str
    size_bytes: int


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

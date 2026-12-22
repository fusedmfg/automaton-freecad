"""Parametric sheet metal (base wall, bent flange, 180° hem) & flat-pattern DXF handlers.

Pure stdlib + native FreeCAD Part/PartDesign (works headless on Windows & Linux CI
without requiring the optional external SheetMetal addon).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import FreeCAD
import Part
from common import (
    abort_transaction_safely,
    body_shape_metrics,
    ensure_undo_enabled,
    require_finite,
    require_positive,
    resolve_body,
    resolve_document,
    verify_feature,
)

SPEC_PROP = "AutomatonSheetMetalSpec"
EDGE_SIDES = ("+X", "-X", "+Y", "-Y")


def _load_spec(body: Any) -> dict[str, Any]:
    if not hasattr(body, SPEC_PROP):
        raise ValueError(
            f"Body '{body.Name}' is not a sheet-metal body created with cad_sheet_metal_base_wall."
        )
    raw = str(getattr(body, SPEC_PROP))
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Corrupt sheet-metal specification JSON on body '{body.Name}': {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise ValueError(f"Sheet-metal specification on body '{body.Name}' must be a JSON object.")
    return dict(data)


def _save_spec(body: Any, spec: dict[str, Any]) -> None:
    if not hasattr(body, SPEC_PROP):
        body.addProperty(
            "App::PropertyString",
            SPEC_PROP,
            "Automaton",
            "Parametric sheet metal state manifest (JSON)",
        )
    setattr(body, SPEC_PROP, json.dumps(spec))


def _edge_frame(
    length_mm: float,
    width_mm: float,
    side: str,
) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float], float]:
    """Return (origin_xy, outward_u, tangent_v, edge_len) for a right-handed edge frame."""
    if side == "+X":
        return ((length_mm, 0.0), (1.0, 0.0), (0.0, 1.0), width_mm)
    if side == "-X":
        return ((0.0, width_mm), (-1.0, 0.0), (0.0, -1.0), width_mm)
    if side == "+Y":
        return ((length_mm, width_mm), (0.0, 1.0), (-1.0, 0.0), length_mm)
    if side == "-Y":
        return ((0.0, 0.0), (0.0, -1.0), (1.0, 0.0), length_mm)
    raise ValueError(f"Unsupported edge_side '{side}'. Expected one of: {', '.join(EDGE_SIDES)}.")


def _map_pt(
    origin_xy: tuple[float, float],
    u_vec: tuple[float, float],
    v_vec: tuple[float, float],
    u: float,
    v: float,
    z: float,
    *,
    mirror_z: bool,
    thickness_mm: float,
) -> Any:
    wx = origin_xy[0] + u * u_vec[0] + v * v_vec[0]
    wy = origin_xy[1] + u * u_vec[1] + v * v_vec[1]
    wz = (thickness_mm - z) if mirror_z else z
    return FreeCAD.Vector(wx, wy, wz)


def _build_bend_and_leg_solid(
    *,
    length_mm: float,
    width_mm: float,
    thickness_mm: float,
    edge_side: str,
    bend_radius_mm: float,
    bend_angle_deg: float,
    leg_length_mm: float,
    direction: str,
) -> Any:
    origin_xy, u_vec, v_vec, edge_len = _edge_frame(length_mm, width_mm, edge_side)
    mirror_z = direction == "-Z"
    ang_rad = math.radians(bend_angle_deg)
    r_in = bend_radius_mm
    r_out = bend_radius_mm + thickness_mm
    cz = thickness_mm + r_in

    n_seg = max(8, math.ceil(bend_angle_deg / 5.0))
    pts_outer = [
        _map_pt(
            origin_xy,
            u_vec,
            v_vec,
            r_out * math.sin(ang_rad * i / n_seg),
            0.0,
            cz - r_out * math.cos(ang_rad * i / n_seg),
            mirror_z=mirror_z,
            thickness_mm=thickness_mm,
        )
        for i in range(n_seg + 1)
    ]
    pts_inner = [
        _map_pt(
            origin_xy,
            u_vec,
            v_vec,
            r_in * math.sin(ang_rad * i / n_seg),
            0.0,
            cz - r_in * math.cos(ang_rad * i / n_seg),
            mirror_z=mirror_z,
            thickness_mm=thickness_mm,
        )
        for i in range(n_seg, -1, -1)
    ]

    # Tangent direction of the straight flange leg at the end of the bend arc
    tu = math.cos(ang_rad)
    tz = math.sin(ang_rad)
    end_out_u = r_out * math.sin(ang_rad)
    end_out_z = cz - r_out * math.cos(ang_rad)
    end_in_u = r_in * math.sin(ang_rad)
    end_in_z = cz - r_in * math.cos(ang_rad)

    leg_out_end = _map_pt(
        origin_xy,
        u_vec,
        v_vec,
        end_out_u + leg_length_mm * tu,
        0.0,
        end_out_z + leg_length_mm * tz,
        mirror_z=mirror_z,
        thickness_mm=thickness_mm,
    )
    leg_in_end = _map_pt(
        origin_xy,
        u_vec,
        v_vec,
        end_in_u + leg_length_mm * tu,
        0.0,
        end_in_z + leg_length_mm * tz,
        mirror_z=mirror_z,
        thickness_mm=thickness_mm,
    )

    profile_pts = [*pts_outer, leg_out_end, leg_in_end, *pts_inner]
    profile_pts.append(profile_pts[0])
    wire = Part.makePolygon(profile_pts)
    face = Part.Face(wire)
    extrude_vec = FreeCAD.Vector(v_vec[0] * edge_len, v_vec[1] * edge_len, 0.0)
    return face.extrude(extrude_vec)


def _simplify_closed_polygon(
    pts: list[tuple[float, float]], eps: float = 1e-6
) -> list[tuple[float, float]]:
    """Remove duplicate adjacent and collinear vertices from a closed 2D polygon."""
    dedup: list[tuple[float, float]] = []
    for p in pts:
        if not dedup or math.hypot(p[0] - dedup[-1][0], p[1] - dedup[-1][1]) > eps:
            dedup.append(p)
    if len(dedup) > 1 and math.hypot(dedup[0][0] - dedup[-1][0], dedup[0][1] - dedup[-1][1]) <= eps:
        dedup.pop()
    if len(dedup) <= 3:
        return dedup

    out: list[tuple[float, float]] = []
    n = len(dedup)
    for i in range(n):
        prev_p = dedup[(i - 1) % n]
        cur_p = dedup[i]
        next_p = dedup[(i + 1) % n]
        cross = (cur_p[0] - prev_p[0]) * (next_p[1] - cur_p[1]) - (cur_p[1] - prev_p[1]) * (
            next_p[0] - cur_p[0]
        )
        if abs(cross) > eps:
            out.append(cur_p)
    return out


def _build_flat_contour(
    length_mm: float,
    width_mm: float,
    extents: dict[str, float],
) -> list[tuple[float, float]]:
    """Build exact notched unfolded outer contour preserving 90° corner reliefs."""
    pos_x = extents.get("+X", 0.0)
    neg_x = extents.get("-X", 0.0)
    pos_y = extents.get("+Y", 0.0)
    neg_y = extents.get("-Y", 0.0)

    pts: list[tuple[float, float]] = []
    # Bottom edge (-Y)
    pts.append((0.0, 0.0))
    if neg_y > 0.0:
        pts.extend([(0.0, -neg_y), (length_mm, -neg_y), (length_mm, 0.0)])
    else:
        pts.append((length_mm, 0.0))
    # Right edge (+X)
    if pos_x > 0.0:
        pts.extend([(length_mm + pos_x, 0.0), (length_mm + pos_x, width_mm), (length_mm, width_mm)])
    else:
        pts.append((length_mm, width_mm))
    # Top edge (+Y)
    if pos_y > 0.0:
        pts.extend([(length_mm, width_mm + pos_y), (0.0, width_mm + pos_y), (0.0, width_mm)])
    else:
        pts.append((0.0, width_mm))
    # Left edge (-X)
    if neg_x > 0.0:
        pts.extend([(-neg_x, width_mm), (-neg_x, 0.0)])

    return _simplify_closed_polygon(pts)


def _format_dxf_flat_pattern(
    contour_pts: list[tuple[float, float]],
    bend_lines: list[dict[str, float | str]],
) -> str:
    lines: list[str] = [
        "0",
        "SECTION",
        "2",
        "HEADER",
        "9",
        "$ACADVER",
        "1",
        "AC1009",  # DXF R12 (universal CAD/CAM compatibility with POLYLINE/VERTEX/SEQEND)
        "9",
        "$INSUNITS",
        "70",
        "4",  # millimeters
        "0",
        "ENDSEC",
        "0",
        "SECTION",
        "2",
        "TABLES",
        "0",
        "TABLE",
        "2",
        "LTYPE",
        "70",
        "2",
        "0",
        "LTYPE",
        "2",
        "CONTINUOUS",
        "70",
        "0",
        "3",
        "Solid line",
        "72",
        "65",
        "73",
        "0",
        "40",
        "0.0",
        "0",
        "LTYPE",
        "2",
        "DASHED",
        "70",
        "0",
        "3",
        "Dashed __ __ __",
        "72",
        "65",
        "73",
        "2",
        "40",
        "6.0",
        "49",
        "4.0",
        "49",
        "-2.0",
        "0",
        "ENDTAB",
        "0",
        "TABLE",
        "2",
        "LAYER",
        "70",
        "2",
        "0",
        "LAYER",
        "2",
        "OUTER",
        "70",
        "0",
        "62",
        "7",
        "6",
        "CONTINUOUS",
        "0",
        "LAYER",
        "2",
        "BEND_LINES",
        "70",
        "0",
        "62",
        "1",
        "6",
        "DASHED",
        "0",
        "ENDTAB",
        "0",
        "ENDSEC",
        "0",
        "SECTION",
        "2",
        "ENTITIES",
        # Closed outer perimeter DXF R12 POLYLINE/VERTEX/SEQEND
        "0",
        "POLYLINE",
        "8",
        "OUTER",
        "66",
        "1",
        "70",
        "1",
        "10",
        "0.0",
        "20",
        "0.0",
        "30",
        "0.0",
    ]
    for px, py in contour_pts:
        lines.extend(
            [
                "0",
                "VERTEX",
                "8",
                "OUTER",
                "10",
                f"{px:.4f}",
                "20",
                f"{py:.4f}",
                "30",
                "0.0",
            ]
        )
    lines.extend(["0", "SEQEND", "8", "OUTER"])
    for bl in bend_lines:
        lines.extend(
            [
                "0",
                "LINE",
                "8",
                "BEND_LINES",
                "10",
                f"{float(bl['x1']):.4f}",
                "20",
                f"{float(bl['y1']):.4f}",
                "30",
                "0.0",
                "11",
                f"{float(bl['x2']):.4f}",
                "21",
                f"{float(bl['y2']):.4f}",
                "31",
                "0.0",
            ]
        )
    lines.extend(["0", "ENDSEC", "0", "EOF", ""])
    return "\n".join(lines)


def handle_sheet_metal_base_wall(params: dict[str, Any]) -> dict[str, Any]:
    length_mm = require_positive(params["length_mm"], "length_mm")
    width_mm = require_positive(params["width_mm"], "width_mm")
    thickness_mm = require_positive(params["thickness_mm"], "thickness_mm")
    br_raw = params.get("bend_radius_mm")
    bend_radius_mm = (
        require_positive(br_raw, "bend_radius_mm") if br_raw is not None else thickness_mm
    )
    k_factor = require_finite(params.get("k_factor", 0.40), "k_factor")
    if k_factor <= 0.0 or k_factor >= 1.0:
        raise ValueError("k_factor must be strictly between 0 and 1.")

    body_name = str(params.get("body_name") or "SheetMetalBody").strip()
    if not body_name:
        raise ValueError("body_name must not be empty.")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    if params.get("body_name") and doc.getObject(body_name) is not None:
        raise ValueError(f"Object '{body_name}' already exists in document '{doc.Name}'.")
    ensure_undo_enabled(doc)

    doc.openTransaction("SheetMetalBaseWall")
    tx_open = True
    try:
        solid = Part.makeBox(length_mm, width_mm, thickness_mm)
        base_feat = doc.addObject("Part::Feature", f"{body_name}Shape")
        base_feat.Shape = solid
        body = doc.addObject("PartDesign::Body", body_name)
        body.BaseFeature = base_feat
        spec: dict[str, Any] = {
            "length_mm": length_mm,
            "width_mm": width_mm,
            "thickness_mm": thickness_mm,
            "bend_radius_mm": bend_radius_mm,
            "k_factor": k_factor,
            "bends": [],
        }
        _save_spec(body, spec)
        doc.recompute()

        tip = getattr(body, "Tip", None)
        if tip is None:
            raise RuntimeError("Sheet metal body did not expose BaseFeature tip.")
        verification = verify_feature(doc, body, tip)
        if not verification["valid"]:
            raise RuntimeError(
                f"Sheet metal base wall failed: {'; '.join(verification['recompute_errors'])}"
            )
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "body_name": str(body.Name),
            "operation": "base_wall",
            "bend_allowance_mm": 0.0,
            "bend_count": 0,
            "verification": verification,
        }
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def _apply_bend_feature(
    params: dict[str, Any],
    *,
    kind: str,
    bend_angle_deg: float,
    leg_length_mm: float,
    default_radius_factor: float,
) -> dict[str, Any]:
    edge_side = str(params["edge_side"]).strip().upper()
    if edge_side not in EDGE_SIDES:
        raise ValueError(
            f"Unsupported edge_side '{edge_side}'. Expected one of: {', '.join(EDGE_SIDES)}."
        )
    direction = str(params.get("direction") or "+Z").strip().upper()
    if direction not in ("+Z", "-Z"):
        raise ValueError("direction must be '+Z' or '-Z'.")
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction(f"SheetMetal_{kind}")
    tx_open = True
    try:
        body = resolve_body(doc, str(body_name) if body_name else None, create_if_missing=False)
        spec = _load_spec(body)
        if any(b["edge_side"] == edge_side for b in spec["bends"]):
            raise ValueError(f"Edge '{edge_side}' already has a bend feature on '{body.Name}'.")

        thickness_mm = float(spec["thickness_mm"])
        br_raw = params.get("bend_radius_mm")
        bend_radius_mm = (
            require_positive(br_raw, "bend_radius_mm")
            if br_raw is not None
            else float(spec["bend_radius_mm"]) * default_radius_factor
        )
        k_factor = float(spec["k_factor"])

        vol_before, area_before = body_shape_metrics(body)
        addition = _build_bend_and_leg_solid(
            length_mm=float(spec["length_mm"]),
            width_mm=float(spec["width_mm"]),
            thickness_mm=thickness_mm,
            edge_side=edge_side,
            bend_radius_mm=bend_radius_mm,
            bend_angle_deg=bend_angle_deg,
            leg_length_mm=leg_length_mm,
            direction=direction,
        )
        base_feat = body.BaseFeature
        fused = base_feat.Shape.fuse(addition)
        if fused.isNull() or len(getattr(fused, "Solids", ())) != 1:
            raise RuntimeError(
                f"Sheet metal {kind} on edge '{edge_side}' did not produce a single solid "
                f"(got {len(getattr(fused, 'Solids', ()))} solids)."
            )
        base_feat.Shape = fused

        bend_allowance = math.radians(bend_angle_deg) * (bend_radius_mm + k_factor * thickness_mm)
        spec["bends"].append(
            {
                "edge_side": edge_side,
                "kind": kind,
                "leg_length_mm": leg_length_mm,
                "bend_angle_deg": bend_angle_deg,
                "bend_radius_mm": bend_radius_mm,
                "bend_allowance_mm": bend_allowance,
                "direction": direction,
            }
        )
        _save_spec(body, spec)
        doc.recompute()

        tip = getattr(body, "Tip", None)
        if tip is None:
            raise RuntimeError("Sheet metal body has no tip feature.")
        verification = verify_feature(
            doc,
            body,
            tip,
            expected_delta="increase",
            vol_before=vol_before,
            area_before=area_before,
        )
        if not verification["valid"]:
            raise RuntimeError(
                f"Sheet metal {kind} failed: {'; '.join(verification['recompute_errors'])}"
            )
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "body_name": str(body.Name),
            "operation": kind,
            "bend_allowance_mm": bend_allowance,
            "bend_count": len(spec["bends"]),
            "verification": verification,
        }
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_sheet_metal_flange(params: dict[str, Any]) -> dict[str, Any]:
    flange_length_mm = require_positive(params["flange_length_mm"], "flange_length_mm")
    bend_angle_deg = require_positive(params.get("bend_angle_deg", 90.0), "bend_angle_deg")
    if bend_angle_deg > 180.0:
        raise ValueError("bend_angle_deg must be in (0, 180].")
    return _apply_bend_feature(
        params,
        kind="flange",
        bend_angle_deg=bend_angle_deg,
        leg_length_mm=flange_length_mm,
        default_radius_factor=1.0,
    )


def handle_sheet_metal_hem(params: dict[str, Any]) -> dict[str, Any]:
    hem_length_mm = require_positive(params["hem_length_mm"], "hem_length_mm")
    return _apply_bend_feature(
        params,
        kind="hem",
        bend_angle_deg=180.0,
        leg_length_mm=hem_length_mm,
        default_radius_factor=0.5,
    )


def handle_export_flat_pattern_dxf(params: dict[str, Any]) -> dict[str, Any]:
    raw_path = str(params["output_path"]).strip()
    if not raw_path:
        raise ValueError("output_path must not be empty.")
    out_path = Path(raw_path).expanduser().resolve()
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    body = resolve_body(doc, str(body_name) if body_name else None, create_if_missing=False)
    spec = _load_spec(body)

    length_mm = float(spec["length_mm"])
    width_mm = float(spec["width_mm"])
    extents: dict[str, float] = {}
    bend_lines: list[dict[str, float | str]] = []

    for b in spec["bends"]:
        side = str(b["edge_side"])
        ba = float(b["bend_allowance_mm"])
        leg = float(b["leg_length_mm"])
        extents[side] = ba + leg
        if side == "+X":
            bx = length_mm + 0.5 * ba
            bend_lines.append({"edge_side": side, "x1": bx, "y1": 0.0, "x2": bx, "y2": width_mm})
        elif side == "-X":
            bx = -0.5 * ba
            bend_lines.append({"edge_side": side, "x1": bx, "y1": 0.0, "x2": bx, "y2": width_mm})
        elif side == "+Y":
            by = width_mm + 0.5 * ba
            bend_lines.append({"edge_side": side, "x1": 0.0, "y1": by, "x2": length_mm, "y2": by})
        elif side == "-Y":
            by = -0.5 * ba
            bend_lines.append({"edge_side": side, "x1": 0.0, "y1": by, "x2": length_mm, "y2": by})

    x_min = -extents.get("-X", 0.0)
    x_max = length_mm + extents.get("+X", 0.0)
    y_min = -extents.get("-Y", 0.0)
    y_max = width_mm + extents.get("+Y", 0.0)

    contour_pts = _build_flat_contour(length_mm, width_mm, extents)
    dxf_text = _format_dxf_flat_pattern(contour_pts, bend_lines)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        out_path.unlink()
    out_path.write_text(dxf_text, encoding="ascii")

    if not out_path.is_file() or out_path.stat().st_size <= 0:
        raise RuntimeError(f"Flat pattern DXF export produced empty file: {out_path}")

    return {
        "document_name": str(doc.Name),
        "body_name": str(body.Name),
        "output_path": str(out_path),
        "size_bytes": int(out_path.stat().st_size),
        "flat_length_mm": float(x_max - x_min),
        "flat_width_mm": float(y_max - y_min),
        "bend_count": len(bend_lines),
        "bend_lines": bend_lines,
    }

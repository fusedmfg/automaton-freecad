"""Parametric sheet metal & flat-pattern DXF handlers.

Supports base walls, partial/full flanges, 180-degree hems, double-bend jogs,
multi-edge flanges, bend/corner reliefs (rectangular, round, obround, tear),
normal cutouts (rectangle, circle, slot) on base/flange/hem/jog walls,
DXF R12 export with OUTER/BEND_LINES/CUTOUTS layers, and optional SheetMetalCmd
addon parity via ``sheetmetal_addon.py``.

Pure stdlib + native FreeCAD Part/PartDesign (works headless on Windows & Linux CI).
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
from sheetmetal_addon import (
    execute_addon_bend,
    execute_addon_unfold_dxf,
    probe_sheetmetal_addon,
    resolve_backend,
)

SPEC_PROP = "AutomatonSheetMetalSpec"
EDGE_SIDES = ("+X", "-X", "+Y", "-Y")
CCW_EDGES = ("-Y", "+X", "+Y", "-X")
RELIEF_TYPES = ("none", "rectangular", "round", "obround", "tear")
RELIEF_KINDS = ("rectangular", "round", "obround", "tear")
RELIEF_CORNERS = ("both", "start", "end")
CUTOUT_SHAPES = ("rectangle", "circle", "slot")
CUTOUT_WALLS = ("base", "+X", "-X", "+Y", "-Y", "jog:+X", "jog:-X", "jog:+Y", "jog:-Y")

# Shared corner pairing: (side_a, corner_a, side_b, corner_b)
CORNER_SPECS: tuple[tuple[str, str, str, str], ...] = (
    ("+X", "start", "-Y", "end"),  # (L, 0)
    ("+X", "end", "+Y", "start"),  # (L, W)
    ("-X", "start", "+Y", "end"),  # (0, W)
    ("-X", "end", "-Y", "start"),  # (0, 0)
)

QUARTER_ARC_BULGE = math.tan(math.pi / 8.0)  # sqrt(2) - 1 ≈ 0.41421356
EPS = 1e-6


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
    spec = dict(data)
    spec.setdefault("bends", [])
    spec.setdefault("reliefs", [])
    spec.setdefault("cutouts", [])
    return spec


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


def _validate_edge_side(raw: Any) -> str:
    side = str(raw).strip().upper()
    if side not in EDGE_SIDES:
        raise ValueError(
            f"Unsupported edge_side '{side}'. Expected one of: {', '.join(EDGE_SIDES)}."
        )
    return side


def _validate_direction(raw: Any) -> str:
    direction = str(raw if raw is not None else "+Z").strip().upper()
    if direction not in ("+Z", "-Z"):
        raise ValueError("direction must be '+Z' or '-Z'.")
    return direction


def _validate_relief_type(raw: Any, *, allow_none: bool = True) -> str:
    rt = str(raw if raw is not None else "none").strip().lower()
    allowed = RELIEF_TYPES if allow_none else RELIEF_KINDS
    if rt not in allowed:
        raise ValueError(f"Unsupported relief_type '{rt}'. Expected one of: {', '.join(allowed)}.")
    return rt


def _validate_non_negative(value: Any, name: str) -> float:
    val = require_finite(value, name)
    if val < 0.0:
        raise ValueError(f"{name} must be >= 0 (got {val}).")
    return val


def _resolve_relief_dims(
    *,
    relief_type: str,
    thickness_mm: float,
    bend_radius_mm: float,
    length_mm: float,
    width_mm: float,
    relief_width_mm: float | None,
    relief_depth_mm: float | None,
) -> tuple[float, float]:
    w_r = (
        require_positive(relief_width_mm, "relief_width_mm")
        if relief_width_mm is not None
        else max(thickness_mm, 1.0)
    )
    if relief_type == "tear":
        w_r = min(w_r, max(0.2, 0.25 * thickness_mm))
    d_r = (
        require_positive(relief_depth_mm, "relief_depth_mm")
        if relief_depth_mm is not None
        else (bend_radius_mm + thickness_mm)
    )
    max_depth = 0.5 * min(length_mm, width_mm)
    if d_r >= max_depth:
        raise ValueError(
            f"relief_depth_mm ({d_r:.4f}) must be < min(length_mm, width_mm) / 2 ({max_depth:.4f})."
        )
    return (w_r, d_r)


def _compute_overhang(
    bend_radius_mm: float,
    thickness_mm: float,
    bend_angle_deg: float,
    leg_length_mm: float,
) -> float:
    ang_rad = math.radians(bend_angle_deg)
    r_out = bend_radius_mm + thickness_mm
    return max(0.0, -(r_out * math.sin(ang_rad) + leg_length_mm * math.cos(ang_rad)))


def _compute_jog_web(
    *,
    jog_height_mm: float,
    bend_angle_deg: float,
    bend_radius_mm: float,
    thickness_mm: float,
) -> float:
    if bend_angle_deg <= 0.0 or bend_angle_deg > 90.0:
        raise ValueError(f"jog bend_angle_deg must be in (0, 90] (got {bend_angle_deg}).")
    ang_rad = math.radians(bend_angle_deg)
    h_min = (2.0 * bend_radius_mm + thickness_mm) * (1.0 - math.cos(ang_rad))
    if jog_height_mm < h_min - 1e-9:
        raise ValueError(
            f"jog_height_mm ({jog_height_mm:.4f}) is below minimum feasible height "
            f"H_min={h_min:.4f} mm for bend_angle_deg={bend_angle_deg}, "
            f"bend_radius_mm={bend_radius_mm}, thickness_mm={thickness_mm}."
        )
    diff = jog_height_mm - h_min
    if diff <= 1e-9:
        return 0.0
    return diff / math.sin(ang_rad)


def _dedup_vectors(pts: list[Any], eps: float = EPS) -> list[Any]:
    out: list[Any] = []
    for p in pts:
        if not out or (p - out[-1]).Length > eps:
            out.append(p)
    if len(out) > 1 and (out[0] - out[-1]).Length <= eps:
        out.pop()
    return out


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
    v_start: float = 0.0,
    v_end: float | None = None,
) -> Any:
    origin_xy, u_vec, v_vec, edge_len = _edge_frame(length_mm, width_mm, edge_side)
    ve = edge_len if v_end is None else v_end
    span = ve - v_start
    if span <= EPS:
        raise ValueError(
            f"Effective bend span on edge '{edge_side}' is non-positive "
            f"(v_start={v_start:.4f}, v_end={ve:.4f})."
        )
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
            v_start,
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
            v_start,
            cz - r_in * math.cos(ang_rad * i / n_seg),
            mirror_z=mirror_z,
            thickness_mm=thickness_mm,
        )
        for i in range(n_seg, -1, -1)
    ]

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
        v_start,
        end_out_z + leg_length_mm * tz,
        mirror_z=mirror_z,
        thickness_mm=thickness_mm,
    )
    leg_in_end = _map_pt(
        origin_xy,
        u_vec,
        v_vec,
        end_in_u + leg_length_mm * tu,
        v_start,
        end_in_z + leg_length_mm * tz,
        mirror_z=mirror_z,
        thickness_mm=thickness_mm,
    )

    profile_pts = _dedup_vectors([*pts_outer, leg_out_end, leg_in_end, *pts_inner])
    profile_pts.append(profile_pts[0])
    wire = Part.makePolygon(profile_pts)
    face = Part.Face(wire)
    extrude_vec = FreeCAD.Vector(v_vec[0] * span, v_vec[1] * span, 0.0)
    return face.extrude(extrude_vec)


def _jog_bend2_center(
    *,
    bend_radius_mm: float,
    thickness_mm: float,
    bend_angle_deg: float,
    web_length_mm: float,
) -> tuple[float, float]:
    ang_rad = math.radians(bend_angle_deg)
    c2_u = (2.0 * bend_radius_mm + thickness_mm) * math.sin(ang_rad) + web_length_mm * math.cos(
        ang_rad
    )
    c2_z = (
        (bend_radius_mm + thickness_mm)
        - (2.0 * bend_radius_mm + thickness_mm) * math.cos(ang_rad)
        + web_length_mm * math.sin(ang_rad)
    )
    return (c2_u, c2_z)


def _build_jog_solid(
    *,
    length_mm: float,
    width_mm: float,
    thickness_mm: float,
    edge_side: str,
    bend_radius_mm: float,
    bend_angle_deg: float,
    jog_height_mm: float,
    jog_length_mm: float,
    web_length_mm: float,
    direction: str,
    v_start: float = 0.0,
    v_end: float | None = None,
) -> Any:
    origin_xy, u_vec, v_vec, edge_len = _edge_frame(length_mm, width_mm, edge_side)
    ve = edge_len if v_end is None else v_end
    span = ve - v_start
    if span <= EPS:
        raise ValueError(
            f"Effective jog span on edge '{edge_side}' is non-positive "
            f"(v_start={v_start:.4f}, v_end={ve:.4f})."
        )
    mirror_z = direction == "-Z"
    ang_rad = math.radians(bend_angle_deg)
    r_in = bend_radius_mm
    r_out = bend_radius_mm + thickness_mm
    cz = r_out
    c2_u, c2_z = _jog_bend2_center(
        bend_radius_mm=bend_radius_mm,
        thickness_mm=thickness_mm,
        bend_angle_deg=bend_angle_deg,
        web_length_mm=web_length_mm,
    )
    n_seg = max(8, math.ceil(bend_angle_deg / 5.0))

    # Lower surface: Bend 1 outer (0 -> a), web, Bend 2 inner (a -> 0), tab bottom
    lower_pts: list[Any] = []
    for i in range(n_seg + 1):
        th = ang_rad * i / n_seg
        lower_pts.append(
            _map_pt(
                origin_xy,
                u_vec,
                v_vec,
                r_out * math.sin(th),
                v_start,
                cz - r_out * math.cos(th),
                mirror_z=mirror_z,
                thickness_mm=thickness_mm,
            )
        )
    for i in range(n_seg + 1):
        th = ang_rad * (n_seg - i) / n_seg
        lower_pts.append(
            _map_pt(
                origin_xy,
                u_vec,
                v_vec,
                c2_u - r_in * math.sin(th),
                v_start,
                c2_z + r_in * math.cos(th),
                mirror_z=mirror_z,
                thickness_mm=thickness_mm,
            )
        )
    lower_pts.append(
        _map_pt(
            origin_xy,
            u_vec,
            v_vec,
            c2_u + jog_length_mm,
            v_start,
            jog_height_mm,
            mirror_z=mirror_z,
            thickness_mm=thickness_mm,
        )
    )

    # Upper surface in reverse: tab top, Bend 2 outer (0 -> a), web, Bend 1 inner (a -> 0)
    upper_pts: list[Any] = [
        _map_pt(
            origin_xy,
            u_vec,
            v_vec,
            c2_u + jog_length_mm,
            v_start,
            jog_height_mm + thickness_mm,
            mirror_z=mirror_z,
            thickness_mm=thickness_mm,
        )
    ]
    for i in range(n_seg + 1):
        th = ang_rad * i / n_seg
        upper_pts.append(
            _map_pt(
                origin_xy,
                u_vec,
                v_vec,
                c2_u - r_out * math.sin(th),
                v_start,
                c2_z + r_out * math.cos(th),
                mirror_z=mirror_z,
                thickness_mm=thickness_mm,
            )
        )
    for i in range(n_seg + 1):
        th = ang_rad * (n_seg - i) / n_seg
        upper_pts.append(
            _map_pt(
                origin_xy,
                u_vec,
                v_vec,
                r_in * math.sin(th),
                v_start,
                cz - r_in * math.cos(th),
                mirror_z=mirror_z,
                thickness_mm=thickness_mm,
            )
        )

    profile_pts = _dedup_vectors([*lower_pts, *upper_pts])
    profile_pts.append(profile_pts[0])
    wire = Part.makePolygon(profile_pts)
    face = Part.Face(wire)
    extrude_vec = FreeCAD.Vector(v_vec[0] * span, v_vec[1] * span, 0.0)
    return face.extrude(extrude_vec)


def _merge_shared_corner_relief(
    side_a: str,
    corner_a: str,
    side_b: str,
    corner_b: str,
    rel_a: dict[str, Any] | None,
    rel_b: dict[str, Any] | None,
    ba: dict[str, Any],
    bb: dict[str, Any],
) -> tuple[str, float | None, float | None]:
    """Merge relief spec across two adjacent edges at a shared corner, rejecting conflicts."""
    if rel_a is not None and rel_b is not None:
        rt_a = str(rel_a["relief_type"])
        rt_b = str(rel_b["relief_type"])
        if rt_a != rt_b:
            raise ValueError(
                f"Conflicting explicit relief_type at shared corner ({side_a}:{corner_a}='{rt_a}' "
                f"vs {side_b}:{corner_b}='{rt_b}')."
            )
        rt = rt_a
        rw_a = rel_a.get("relief_width_mm")
        rw_b = rel_b.get("relief_width_mm")
        if rw_a is not None and rw_b is not None and abs(float(rw_a) - float(rw_b)) > EPS:
            raise ValueError(
                f"Conflicting explicit relief_width_mm at shared corner "
                f"({side_a}:{corner_a}={rw_a} vs {side_b}:{corner_b}={rw_b})."
            )
        rw = float(rw_a) if rw_a is not None else (float(rw_b) if rw_b is not None else None)
        rd_a = rel_a.get("relief_depth_mm")
        rd_b = rel_b.get("relief_depth_mm")
        if rd_a is not None and rd_b is not None and abs(float(rd_a) - float(rd_b)) > EPS:
            raise ValueError(
                f"Conflicting explicit relief_depth_mm at shared corner "
                f"({side_a}:{corner_a}={rd_a} vs {side_b}:{corner_b}={rd_b})."
            )
        rd = float(rd_a) if rd_a is not None else (float(rd_b) if rd_b is not None else None)
        return (rt, rw, rd)

    if rel_a is not None or rel_b is not None:
        chosen = rel_a if rel_a is not None else rel_b
        assert chosen is not None
        rt = str(chosen["relief_type"])
        rw_val = chosen.get("relief_width_mm")
        rd_val = chosen.get("relief_depth_mm")
        return (
            rt,
            float(rw_val) if rw_val is not None else None,
            float(rd_val) if rd_val is not None else None,
        )

    rt_a = str(ba.get("relief_type", "none"))
    rt_b = str(bb.get("relief_type", "none"))
    if rt_a != "none" and rt_b != "none" and rt_a != rt_b:
        raise ValueError(
            f"Conflicting bend relief_type at shared corner ({side_a}='{rt_a}' vs "
            f"{side_b}='{rt_b}')."
        )
    rt = rt_a if rt_a != "none" else rt_b
    rw_a = ba.get("relief_width_mm") if rt_a != "none" else None
    rw_b = bb.get("relief_width_mm") if rt_b != "none" else None
    if rw_a is not None and rw_b is not None and abs(float(rw_a) - float(rw_b)) > EPS:
        raise ValueError(
            f"Conflicting bend relief_width_mm at shared corner "
            f"({side_a}={rw_a} vs {side_b}={rw_b})."
        )
    rw = float(rw_a) if rw_a is not None else (float(rw_b) if rw_b is not None else None)
    rd_a = ba.get("relief_depth_mm") if rt_a != "none" else None
    rd_b = bb.get("relief_depth_mm") if rt_b != "none" else None
    if rd_a is not None and rd_b is not None and abs(float(rd_a) - float(rd_b)) > EPS:
        raise ValueError(
            f"Conflicting bend relief_depth_mm at shared corner "
            f"({side_a}={rd_a} vs {side_b}={rd_b})."
        )
    rd = float(rd_a) if rd_a is not None else (float(rd_b) if rd_b is not None else None)
    return (rt, rw, rd)


def _compute_effective_layout(
    spec: dict[str, Any],
) -> tuple[dict[str, tuple[float, float]], list[dict[str, Any]]]:
    """Compute effective (v_start, v_end) span per bend and effective relief notches."""
    length_mm = float(spec["length_mm"])
    width_mm = float(spec["width_mm"])
    thickness_mm = float(spec["thickness_mm"])
    bends_by_side: dict[str, dict[str, Any]] = {str(b["edge_side"]): b for b in spec["bends"]}

    insets: dict[str, dict[str, float]] = {}
    edge_lens: dict[str, float] = {}
    for side, b in bends_by_side.items():
        _, _, _, elen = _edge_frame(length_mm, width_mm, side)
        edge_lens[side] = elen
        insets[side] = {
            "start": float(b.get("start_inset_mm", 0.0)),
            "end": float(b.get("end_inset_mm", 0.0)),
        }

    # Index explicit reliefs stored in spec["reliefs"]
    relief_map: dict[tuple[str, str], dict[str, Any]] = {}
    for rel in spec.get("reliefs", []):
        key = (str(rel["edge_side"]), str(rel["corner"]))
        relief_map[key] = dict(rel)

    effective_reliefs: list[dict[str, Any]] = []
    handled_shared: set[tuple[str, str]] = set()

    # 1. Shared corners between any two adjacent bent edges
    for side_a, corner_a, side_b, corner_b in CORNER_SPECS:
        if side_a not in bends_by_side or side_b not in bends_by_side:
            continue
        ba = bends_by_side[side_a]
        bb = bends_by_side[side_b]

        rel_a = relief_map.get((side_a, corner_a))
        rel_b = relief_map.get((side_b, corner_b))

        rt, merged_rw, merged_rd = _merge_shared_corner_relief(
            side_a, corner_a, side_b, corner_b, rel_a, rel_b, ba, bb
        )

        overhang_a = _compute_overhang(
            float(ba["bend_radius_mm"]),
            thickness_mm,
            float(ba["bend_angle_deg"]),
            float(ba["leg_length_mm"]),
        )
        overhang_b = _compute_overhang(
            float(bb["bend_radius_mm"]),
            thickness_mm,
            float(bb["bend_angle_deg"]),
            float(bb["leg_length_mm"]),
        )
        raw_gap_a = ba.get("corner_gap_mm")
        raw_gap_b = bb.get("corner_gap_mm")
        gap = max(
            float(raw_gap_a) if raw_gap_a is not None else 0.0,
            float(raw_gap_b) if raw_gap_b is not None else 0.0,
        )
        corner_inset = max(gap, max(overhang_a, overhang_b) + gap)

        if rt != "none":
            r_ref = min(float(ba["bend_radius_mm"]), float(bb["bend_radius_mm"]))
            w_r, d_r = _resolve_relief_dims(
                relief_type=rt,
                thickness_mm=thickness_mm,
                bend_radius_mm=r_ref,
                length_mm=length_mm,
                width_mm=width_mm,
                relief_width_mm=merged_rw,
                relief_depth_mm=merged_rd,
            )
            notch_size = w_r if rt == "tear" else d_r
            corner_inset = max(corner_inset, notch_size)
            effective_reliefs.append(
                {
                    "edge_side": side_a,
                    "corner": corner_a,
                    "other_side": side_b,
                    "other_corner": corner_b,
                    "relief_type": rt,
                    "relief_width_mm": w_r,
                    "relief_depth_mm": d_r,
                    "shared_corner": True,
                }
            )
            handled_shared.add((side_a, corner_a))
            handled_shared.add((side_b, corner_b))

        if corner_inset > 0.0:
            insets[side_a][corner_a] = max(insets[side_a][corner_a], corner_inset)
            insets[side_b][corner_b] = max(insets[side_b][corner_b], corner_inset)

    # 2. Non-shared single-flange end reliefs
    for side, b in bends_by_side.items():
        elen = edge_lens[side]
        for corner in ("start", "end"):
            if (side, corner) in handled_shared:
                continue
            rel = relief_map.get((side, corner))
            rt = str(rel["relief_type"]) if rel else str(b.get("relief_type", "none"))
            if rt == "none":
                continue
            w_r, d_r = _resolve_relief_dims(
                relief_type=rt,
                thickness_mm=thickness_mm,
                bend_radius_mm=float(b["bend_radius_mm"]),
                length_mm=length_mm,
                width_mm=width_mm,
                relief_width_mm=(
                    float(rel["relief_width_mm"])
                    if rel and rel.get("relief_width_mm") is not None
                    else b.get("relief_width_mm")
                ),
                relief_depth_mm=(
                    float(rel["relief_depth_mm"])
                    if rel and rel.get("relief_depth_mm") is not None
                    else b.get("relief_depth_mm")
                ),
            )
            if corner == "start":
                if insets[side]["start"] <= EPS:
                    insets[side]["start"] = w_r
                    va, vb = 0.0, w_r
                else:
                    vb = insets[side]["start"]
                    if w_r > vb + EPS:
                        raise ValueError(
                            f"Relief width ({w_r:.4f} mm) exceeds start_inset_mm ({vb:.4f} mm) "
                            f"on edge '{side}'."
                        )
                    va = vb - w_r
            else:
                if insets[side]["end"] <= EPS:
                    insets[side]["end"] = w_r
                    va, vb = elen - w_r, elen
                else:
                    va = elen - insets[side]["end"]
                    if w_r > insets[side]["end"] + EPS:
                        raise ValueError(
                            f"Relief width ({w_r:.4f} mm) exceeds end_inset_mm "
                            f"({insets[side]['end']:.4f} mm) on edge '{side}'."
                        )
                    vb = va + w_r
            if vb - va > EPS:
                effective_reliefs.append(
                    {
                        "edge_side": side,
                        "corner": corner,
                        "relief_type": rt,
                        "relief_width_mm": vb - va,
                        "relief_depth_mm": d_r,
                        "shared_corner": False,
                        "v_start": va,
                        "v_end": vb,
                    }
                )

    spans: dict[str, tuple[float, float]] = {}
    for side in bends_by_side:
        elen = edge_lens[side]
        vs = insets[side]["start"]
        ve = elen - insets[side]["end"]
        if ve - vs <= EPS:
            raise ValueError(
                f"Edge '{side}' has no remaining bend span after insets/reliefs "
                f"(v_start={vs:.4f}, v_end={ve:.4f}, edge_length={elen:.4f})."
            )
        spans[side] = (vs, ve)

    return (spans, effective_reliefs)


def _shared_corner_xy(
    length_mm: float, width_mm: float, side: str, corner: str
) -> tuple[float, float]:
    origin_xy, _, v_vec, elen = _edge_frame(length_mm, width_mm, side)
    if corner == "start":
        return origin_xy
    return (origin_xy[0] + v_vec[0] * elen, origin_xy[1] + v_vec[1] * elen)


def _relief_bbox_base(
    length_mm: float,
    width_mm: float,
    rel: dict[str, Any],
) -> tuple[float, float, float, float]:
    """Return (x_min, y_min, x_max, y_max) footprint of a relief notch on the base plate."""
    side = str(rel["edge_side"])
    d_r = float(rel["relief_depth_mm"])
    if rel.get("shared_corner"):
        size = float(rel["relief_width_mm"]) if str(rel["relief_type"]) == "tear" else d_r
        cx, cy = _shared_corner_xy(length_mm, width_mm, side, str(rel["corner"]))
        x0 = max(0.0, cx - size) if cx > 0.0 else 0.0
        x1 = min(length_mm, cx + size) if cx < length_mm else length_mm
        y0 = max(0.0, cy - size) if cy > 0.0 else 0.0
        y1 = min(width_mm, cy + size) if cy < width_mm else width_mm
        return (x0, y0, x1, y1)

    origin_xy, u_vec, v_vec, _ = _edge_frame(length_mm, width_mm, side)
    va = float(rel["v_start"])
    vb = float(rel["v_end"])
    corners = [
        (
            origin_xy[0] + u * u_vec[0] + v * v_vec[0],
            origin_xy[1] + u * u_vec[1] + v * v_vec[1],
        )
        for u in (-d_r, 0.0)
        for v in (va, vb)
    ]
    xs = [c[0] for c in corners]
    ys = [c[1] for c in corners]
    return (min(xs), min(ys), max(xs), max(ys))


def _build_relief_cutter(
    length_mm: float,
    width_mm: float,
    thickness_mm: float,
    rel: dict[str, Any],
) -> Any:
    pad = min(0.2 * thickness_mm, 0.5)
    z0 = -pad
    h = thickness_mm + 2.0 * pad
    rt = str(rel["relief_type"])
    d_r = float(rel["relief_depth_mm"])
    w_r = float(rel["relief_width_mm"])

    if rel.get("shared_corner"):
        cx, cy = _shared_corner_xy(length_mm, width_mm, str(rel["edge_side"]), str(rel["corner"]))
        if rt in ("round", "obround"):
            return Part.makeCylinder(d_r, h, FreeCAD.Vector(cx, cy, z0), FreeCAD.Vector(0, 0, 1))
        size = w_r if rt == "tear" else d_r
        x0 = (cx - size) if cx > 0.0 else -pad
        x1 = (cx + size) if cx < length_mm else (length_mm + pad)
        y0 = (cy - size) if cy > 0.0 else -pad
        y1 = (cy + size) if cy < width_mm else (width_mm + pad)
        return Part.makeBox(x1 - x0, y1 - y0, h, FreeCAD.Vector(x0, y0, z0))

    origin_xy, u_vec, v_vec, _ = _edge_frame(length_mm, width_mm, str(rel["edge_side"]))
    va = float(rel["v_start"])
    vb = float(rel["v_end"])
    w = vb - va
    v_mid = 0.5 * (va + vb)

    def _pt(u: float, v: float) -> Any:
        return FreeCAD.Vector(
            origin_xy[0] + u * u_vec[0] + v * v_vec[0],
            origin_xy[1] + u * u_vec[1] + v * v_vec[1],
            z0,
        )

    def _box_uv(u_min: float, u_max: float, v_min: float, v_max: float) -> Any:
        poly = [_pt(u_min, v_min), _pt(u_max, v_min), _pt(u_max, v_max), _pt(u_min, v_max)]
        poly.append(poly[0])
        return Part.Face(Part.makePolygon(poly)).extrude(FreeCAD.Vector(0, 0, h))

    if rt in ("rectangular", "tear"):
        return _box_uv(-d_r, pad, va, vb)

    # round or obround notch inside [-d_r, pad] x [va, vb]
    r = min(0.5 * w, d_r)
    if 0.5 * w <= d_r + EPS:
        # Full semicircular end cap centered at u = -d_r + r
        u_c = -d_r + r
        box = _box_uv(u_c, pad, va, vb)
        cyl = Part.makeCylinder(r, h, _pt(u_c, v_mid), FreeCAD.Vector(0, 0, 1))
        return box.fuse(cyl)
    # Depth smaller than half-width: flat-bottom rounded notch with fillets of radius r=d_r
    box_main = _box_uv(-r, pad, va + r, vb - r)
    box_edge = _box_uv(0.0, pad, va, vb)
    c1 = Part.makeCylinder(r, h, _pt(0.0, va + r), FreeCAD.Vector(0, 0, 1))
    c2 = Part.makeCylinder(r, h, _pt(0.0, vb - r), FreeCAD.Vector(0, 0, 1))
    return box_main.fuse(box_edge).fuse(c1).fuse(c2)


def _cutout_local_aabb(cut: dict[str, Any]) -> tuple[float, float, float, float]:
    """Compute exact rotated 2D AABB (u_min, v_min, u_max, v_max) in wall-local frame."""
    shape = str(cut["shape"])
    cu = float(cut["center_u_mm"])
    cv = float(cut["center_v_mm"])
    ang = math.radians(float(cut.get("angle_deg", 0.0)))
    ca, sa = math.cos(ang), math.sin(ang)

    if shape == "circle":
        r = 0.5 * float(cut["diameter_mm"])
        return (cu - r, cv - r, cu + r, cv + r)

    if shape == "rectangle":
        hw = 0.5 * float(cut["width_mm"])
        hh = 0.5 * float(cut["height_mm"])
        cr = float(cut.get("corner_radius_mm", 0.0))
        if cr > 0.0:
            iw = max(0.0, hw - cr)
            ih = max(0.0, hh - cr)
            du = abs(iw * ca) + abs(ih * sa) + cr
            dv = abs(iw * sa) + abs(ih * ca) + cr
        else:
            du = abs(hw * ca) + abs(hh * sa)
            dv = abs(hw * sa) + abs(hh * ca)
        return (cu - du, cv - dv, cu + du, cv + dv)

    if shape == "slot":
        sl = float(cut["slot_length_mm"])
        sw = float(cut["slot_width_mm"])
        r = 0.5 * sw
        hc = 0.5 * (sl - sw)
        du = abs(hc * ca) + r
        dv = abs(hc * sa) + r
        return (cu - du, cv - dv, cu + du, cv + dv)

    raise ValueError(f"Unsupported cutout shape '{shape}'.")


def _wall_frame_3d(
    spec: dict[str, Any],
    spans: dict[str, tuple[float, float]],
    target_wall: str,
) -> tuple[
    tuple[float, float],
    tuple[float, float],
    tuple[float, float],
    float,
    float,
    float,
    float,
    float,
    Any,
    Any,
    Any,
    float,
]:
    """Return wall 3D & 2D bounds + mapping basis for a cutout target wall.

    Returns ``(origin_xy, u_vec, v_vec, u_lo, u_hi, v_lo, v_hi, r_wall, p0, u_dir,
    v_dir, flat_u_offset)``.
    """
    length_mm = float(spec["length_mm"])
    width_mm = float(spec["width_mm"])
    thickness_mm = float(spec["thickness_mm"])
    bends_by_side = {str(b["edge_side"]): b for b in spec["bends"]}

    if target_wall == "base":
        r_wall = min(
            (float(b["bend_radius_mm"]) for b in spec["bends"]),
            default=float(spec["bend_radius_mm"]),
        )
        return (
            (0.0, 0.0),
            (1.0, 0.0),
            (0.0, 1.0),
            0.0,
            length_mm,
            0.0,
            width_mm,
            r_wall,
            FreeCAD.Vector(0.0, 0.0, 0.0),
            FreeCAD.Vector(1.0, 0.0, 0.0),
            FreeCAD.Vector(0.0, 1.0, 0.0),
            0.0,
        )

    is_jog_wall = target_wall.startswith("jog:")
    side = target_wall[4:] if is_jog_wall else target_wall
    if side not in bends_by_side:
        raise ValueError(f"Target wall '{target_wall}' does not exist on this sheet-metal body.")
    b = bends_by_side[side]
    kind = str(b["kind"])
    if is_jog_wall and kind != "jog":
        raise ValueError(f"Edge '{side}' is a '{kind}', not a jog. Use target_wall='{side}'.")
    if not is_jog_wall and kind == "jog":
        raise ValueError(
            f"Edge '{side}' is a jog. Use target_wall='jog:{side}' to cut on its offset tab."
        )

    origin_xy, u_vec, v_vec, _ = _edge_frame(length_mm, width_mm, side)
    v_lo, v_hi = spans[side]
    r_wall = float(b["bend_radius_mm"])
    leg_len = float(b["leg_length_mm"])
    ba = float(b["bend_allowance_mm"])
    mirror_z = str(b.get("direction", "+Z")) == "-Z"

    if is_jog_wall:
        web_len = float(b.get("web_length_mm", 0.0))
        jog_h = float(b["jog_height_mm"])
        c2_u, _ = _jog_bend2_center(
            bend_radius_mm=r_wall,
            thickness_mm=thickness_mm,
            bend_angle_deg=float(b["bend_angle_deg"]),
            web_length_mm=web_len,
        )
        p0 = _map_pt(
            origin_xy, u_vec, v_vec, c2_u, 0.0, jog_h, mirror_z=mirror_z, thickness_mm=thickness_mm
        )
        p_u1 = _map_pt(
            origin_xy,
            u_vec,
            v_vec,
            c2_u + 1.0,
            0.0,
            jog_h,
            mirror_z=mirror_z,
            thickness_mm=thickness_mm,
        )
        p_v1 = _map_pt(
            origin_xy, u_vec, v_vec, c2_u, 1.0, jog_h, mirror_z=mirror_z, thickness_mm=thickness_mm
        )
        return (
            origin_xy,
            u_vec,
            v_vec,
            0.0,
            leg_len,
            v_lo,
            v_hi,
            r_wall,
            p0,
            p_u1 - p0,
            p_v1 - p0,
            2.0 * ba + web_len,
        )

    # Flange or hem
    ang_rad = math.radians(float(b["bend_angle_deg"]))
    r_out = r_wall + thickness_mm
    cz = thickness_mm + r_wall
    u0 = r_out * math.sin(ang_rad)
    z0 = cz - r_out * math.cos(ang_rad)
    tu = math.cos(ang_rad)
    tz = math.sin(ang_rad)
    p0 = _map_pt(origin_xy, u_vec, v_vec, u0, 0.0, z0, mirror_z=mirror_z, thickness_mm=thickness_mm)
    p_u1 = _map_pt(
        origin_xy,
        u_vec,
        v_vec,
        u0 + tu,
        0.0,
        z0 + tz,
        mirror_z=mirror_z,
        thickness_mm=thickness_mm,
    )
    p_v1 = _map_pt(
        origin_xy, u_vec, v_vec, u0, 1.0, z0, mirror_z=mirror_z, thickness_mm=thickness_mm
    )
    return (
        origin_xy,
        u_vec,
        v_vec,
        0.0,
        leg_len,
        v_lo,
        v_hi,
        r_wall,
        p0,
        p_u1 - p0,
        p_v1 - p0,
        ba,
    )


def _wall_normal_3d(
    spec: dict[str, Any],
    target_wall: str,
) -> Any:
    """Return unit normal pointing from outer (w=0) to inner (w=t) of the target wall."""
    if target_wall == "base":
        return FreeCAD.Vector(0.0, 0.0, 1.0)
    is_jog_wall = target_wall.startswith("jog:")
    side = target_wall[4:] if is_jog_wall else target_wall
    b = next(b for b in spec["bends"] if str(b["edge_side"]) == side)
    _, u_vec, _, _ = _edge_frame(float(spec["length_mm"]), float(spec["width_mm"]), side)
    mirror_z = str(b.get("direction", "+Z")) == "-Z"
    sign_z = -1.0 if mirror_z else 1.0
    if is_jog_wall:
        return FreeCAD.Vector(0.0, 0.0, sign_z)
    ang_rad = math.radians(float(b["bend_angle_deg"]))
    nu = -math.sin(ang_rad)
    nz = math.cos(ang_rad)
    return FreeCAD.Vector(nu * u_vec[0], nu * u_vec[1], nz * sign_z)


def _validate_cutout_bounds(
    spec: dict[str, Any],
    spans: dict[str, tuple[float, float]],
    effective_reliefs: list[dict[str, Any]],
    cut: dict[str, Any],
) -> None:
    target_wall = str(cut["target_wall"])
    _, _, _, u_lo, u_hi, v_lo, v_hi, _, _, _, _, _ = _wall_frame_3d(spec, spans, target_wall)
    u_min, v_min, u_max, v_max = _cutout_local_aabb(cut)

    if u_min <= u_lo + EPS or u_max >= u_hi - EPS or v_min <= v_lo + EPS or v_max >= v_hi - EPS:
        raise ValueError(
            f"Cutout ({cut['shape']}) on wall '{target_wall}' extends outside wall bounds: "
            f"cutout=[{u_min:.3f}, {u_max:.3f}] x [{v_min:.3f}, {v_max:.3f}], "
            f"wall=({u_lo:.3f}, {u_hi:.3f}) x ({v_lo:.3f}, {v_hi:.3f})."
        )

    if target_wall == "base":
        length_mm = float(spec["length_mm"])
        width_mm = float(spec["width_mm"])
        for rel in effective_reliefs:
            rx0, ry0, rx1, ry1 = _relief_bbox_base(length_mm, width_mm, rel)
            if u_min < rx1 - EPS and u_max > rx0 + EPS and v_min < ry1 - EPS and v_max > ry0 + EPS:
                raise ValueError(
                    f"Cutout on 'base' overlaps {rel['relief_type']} relief zone on edge "
                    f"'{rel['edge_side']}' ([{rx0:.3f}, {rx1:.3f}] x [{ry0:.3f}, {ry1:.3f}])."
                )


def _build_cutout_cutter(
    spec: dict[str, Any],
    spans: dict[str, tuple[float, float]],
    cut: dict[str, Any],
) -> Any:
    target_wall = str(cut["target_wall"])
    thickness_mm = float(spec["thickness_mm"])
    _, _, _, _, _, _, _, r_wall, p0, u_dir, v_dir, _ = _wall_frame_3d(spec, spans, target_wall)
    n_dir = _wall_normal_3d(spec, target_wall)

    pad = min(0.2 * thickness_mm, 0.4 * r_wall, 0.5)
    extrude_len = thickness_mm + 2.0 * pad
    extrude_vec = n_dir * extrude_len

    cu = float(cut["center_u_mm"])
    cv = float(cut["center_v_mm"])
    ang = math.radians(float(cut.get("angle_deg", 0.0)))
    ca, sa = math.cos(ang), math.sin(ang)

    def _p3(du: float, dv: float) -> Any:
        ru = cu + du * ca - dv * sa
        rv = cv + du * sa + dv * ca
        return p0 + u_dir * ru + v_dir * rv - n_dir * pad

    shape = str(cut["shape"])
    if shape == "circle":
        r = 0.5 * float(cut["diameter_mm"])
        return Part.makeCylinder(r, extrude_len, _p3(0.0, 0.0), n_dir)

    if shape == "rectangle":
        hw = 0.5 * float(cut["width_mm"])
        hh = 0.5 * float(cut["height_mm"])
        cr = float(cut.get("corner_radius_mm", 0.0))
        if cr <= EPS:
            pts = [_p3(-hw, -hh), _p3(hw, -hh), _p3(hw, hh), _p3(-hw, hh), _p3(-hw, -hh)]
            return Part.Face(Part.makePolygon(pts)).extrude(extrude_vec)

        s = math.sqrt(0.5)
        iw = max(0.0, hw - cr)
        ih = max(0.0, hh - cr)
        edges: list[Any] = []
        # Bottom edge -> BR arc -> Right edge -> TR arc -> Top edge -> TL arc -> Left edge -> BL arc
        c_pts = [
            ((-iw, -hh), (iw, -hh)),
            ((hw, -ih), (hw, ih)),
            ((iw, hh), (-iw, hh)),
            ((-hw, ih), (-hw, -ih)),
        ]
        arc_specs = [
            ((iw, -hh), (iw + cr * s, -ih - cr * s), (hw, -ih)),
            ((hw, ih), (iw + cr * s, ih + cr * s), (iw, hh)),
            ((-iw, hh), (-iw - cr * s, ih + cr * s), (-hw, ih)),
            ((-hw, -ih), (-iw - cr * s, -ih - cr * s), (-iw, -hh)),
        ]
        for (p_start, p_end), (a_start, a_mid, a_end) in zip(c_pts, arc_specs, strict=True):
            if math.hypot(p_end[0] - p_start[0], p_end[1] - p_start[1]) > EPS:
                edges.append(Part.LineSegment(_p3(*p_start), _p3(*p_end)).toShape())
            edges.append(Part.Arc(_p3(*a_start), _p3(*a_mid), _p3(*a_end)).toShape())
        wire = Part.Wire(edges)
        return Part.Face(wire).extrude(extrude_vec)

    if shape == "slot":
        sl = float(cut["slot_length_mm"])
        sw = float(cut["slot_width_mm"])
        r = 0.5 * sw
        hc = 0.5 * (sl - sw)
        edges = [
            Part.LineSegment(_p3(-hc, -r), _p3(hc, -r)).toShape(),
            Part.Arc(_p3(hc, -r), _p3(hc + r, 0.0), _p3(hc, r)).toShape(),
            Part.LineSegment(_p3(hc, r), _p3(-hc, r)).toShape(),
            Part.Arc(_p3(-hc, r), _p3(-hc - r, 0.0), _p3(-hc, -r)).toShape(),
        ]
        wire = Part.Wire(edges)
        return Part.Face(wire).extrude(extrude_vec)

    raise ValueError(f"Unsupported cutout shape '{shape}'.")


def _rebuild_sheet_metal_shape(
    spec: dict[str, Any],
) -> tuple[Any, dict[str, tuple[float, float]], list[dict[str, Any]]]:
    """Deterministically rebuild the manifold sheet-metal B-rep solid from spec."""
    length_mm = float(spec["length_mm"])
    width_mm = float(spec["width_mm"])
    thickness_mm = float(spec["thickness_mm"])

    spans, effective_reliefs = _compute_effective_layout(spec)

    # Validate all cutouts before doing heavy B-rep operations
    for cut in spec.get("cutouts", []):
        _validate_cutout_bounds(spec, spans, effective_reliefs, cut)

    # 1. Start from base wall box
    base = Part.makeBox(length_mm, width_mm, thickness_mm)

    # 2. Build each bend solid spanning [v_start, v_end]
    bend_solids: list[tuple[str, Any]] = []
    for b in spec.get("bends", []):
        side = str(b["edge_side"])
        vs, ve = spans[side]
        if str(b["kind"]) == "jog":
            solid = _build_jog_solid(
                length_mm=length_mm,
                width_mm=width_mm,
                thickness_mm=thickness_mm,
                edge_side=side,
                bend_radius_mm=float(b["bend_radius_mm"]),
                bend_angle_deg=float(b["bend_angle_deg"]),
                jog_height_mm=float(b["jog_height_mm"]),
                jog_length_mm=float(b["leg_length_mm"]),
                web_length_mm=float(b["web_length_mm"]),
                direction=str(b.get("direction", "+Z")),
                v_start=vs,
                v_end=ve,
            )
        else:
            solid = _build_bend_and_leg_solid(
                length_mm=length_mm,
                width_mm=width_mm,
                thickness_mm=thickness_mm,
                edge_side=side,
                bend_radius_mm=float(b["bend_radius_mm"]),
                bend_angle_deg=float(b["bend_angle_deg"]),
                leg_length_mm=float(b["leg_length_mm"]),
                direction=str(b.get("direction", "+Z")),
                v_start=vs,
                v_end=ve,
            )
        bend_solids.append((side, solid))

    # 3. Check pairwise bend intersections (< 1e-6 mm^3) before fusing
    for i in range(len(bend_solids)):
        side_i, sol_i = bend_solids[i]
        for j in range(i + 1, len(bend_solids)):
            side_j, sol_j = bend_solids[j]
            common = sol_i.common(sol_j)
            vol = float(getattr(common, "Volume", 0.0))
            if vol >= 1e-6:
                raise ValueError(
                    f"Bends on edges '{side_i}' and '{side_j}' collide "
                    f"(overlap volume={vol:.6f} mm^3). Increase corner_gap_mm or add a relief."
                )

    # 4. Fuse all bends onto base box
    shape = base
    for side, sol in bend_solids:
        shape = shape.fuse(sol)
        if shape.isNull() or len(getattr(shape, "Solids", ())) != 1:
            raise RuntimeError(
                f"Fusing bend on edge '{side}' did not produce a single solid "
                f"(got {len(getattr(shape, 'Solids', ()))} solids)."
            )

    # 5. Subtract all bend-relief / corner-relief notch solids
    for rel in effective_reliefs:
        cutter = _build_relief_cutter(length_mm, width_mm, thickness_mm, rel)
        shape = shape.cut(cutter)
        if shape.isNull() or len(getattr(shape, "Solids", ())) != 1:
            raise RuntimeError(
                f"Subtracting {rel['relief_type']} relief on edge '{rel['edge_side']}' "
                f"did not produce a single solid "
                f"(got {len(getattr(shape, 'Solids', ()))} solids)."
            )

    # 6. Subtract all normal cutout solids
    for cut in spec.get("cutouts", []):
        cutter = _build_cutout_cutter(spec, spans, cut)
        shape = shape.cut(cutter)
        if shape.isNull() or len(getattr(shape, "Solids", ())) != 1:
            raise RuntimeError(
                f"Subtracting {cut['shape']} cutout on wall '{cut['target_wall']}' "
                f"did not produce a single solid "
                f"(got {len(getattr(shape, 'Solids', ()))} solids)."
            )

    if shape.isNull() or len(getattr(shape, "Solids", ())) != 1:
        raise RuntimeError(
            f"Sheet metal rebuild produced {len(getattr(shape, 'Solids', ()))} solids (expected 1)."
        )
    return (shape, spans, effective_reliefs)


def _simplify_closed_poly_with_bulge(
    verts: list[tuple[float, float, float]],
    eps: float = EPS,
) -> list[tuple[float, float, float]]:
    """Remove duplicate adjacent vertices and strictly collinear zero-bulge vertices."""
    dedup: list[tuple[float, float, float]] = []
    for x, y, bulge in verts:
        if not dedup:
            dedup.append((x, y, bulge))
            continue
        px, py, pb = dedup[-1]
        if math.hypot(x - px, y - py) <= eps and abs(pb) <= eps:
            dedup[-1] = (x, y, bulge)
        else:
            dedup.append((x, y, bulge))
    if len(dedup) > 1:
        fx, fy, _ = dedup[0]
        lx, ly, lb = dedup[-1]
        if math.hypot(fx - lx, fy - ly) <= eps and abs(lb) <= eps:
            dedup.pop()
    if len(dedup) <= 3:
        return dedup

    out: list[tuple[float, float, float]] = []
    n = len(dedup)
    for i in range(n):
        prev_x, prev_y, prev_b = dedup[(i - 1) % n]
        cur_x, cur_y, cur_b = dedup[i]
        next_x, next_y, _ = dedup[(i + 1) % n]
        if abs(prev_b) > eps or abs(cur_b) > eps:
            out.append((cur_x, cur_y, cur_b))
            continue
        cross = (cur_x - prev_x) * (next_y - cur_y) - (cur_y - prev_y) * (next_x - cur_x)
        if abs(cross) > eps:
            out.append((cur_x, cur_y, cur_b))
    return out


def _emit_single_relief_contour(
    emit_fn: Any,
    origin_xy: tuple[float, float],
    u_vec: tuple[float, float],
    v_vec: tuple[float, float],
    relief_type: str,
    va: float,
    vb: float,
    dr: float,
) -> None:
    """Emit flat-pattern contour vertices matching _build_relief_cutter 3D geometry."""
    if relief_type in ("rectangular", "tear"):
        emit_fn(origin_xy, u_vec, v_vec, 0.0, va)
        emit_fn(origin_xy, u_vec, v_vec, -dr, va)
        emit_fn(origin_xy, u_vec, v_vec, -dr, vb)
        emit_fn(origin_xy, u_vec, v_vec, 0.0, vb)
        return

    w = vb - va
    r = min(0.5 * w, dr)
    if 0.5 * w <= dr + EPS:
        u_c = -dr + r
        emit_fn(origin_xy, u_vec, v_vec, 0.0, va)
        emit_fn(origin_xy, u_vec, v_vec, u_c, va, -1.0)
        emit_fn(origin_xy, u_vec, v_vec, u_c, vb)
        emit_fn(origin_xy, u_vec, v_vec, 0.0, vb)
        return

    emit_fn(origin_xy, u_vec, v_vec, 0.0, va, -QUARTER_ARC_BULGE)
    emit_fn(origin_xy, u_vec, v_vec, -r, va + r)
    emit_fn(origin_xy, u_vec, v_vec, -r, vb - r, -QUARTER_ARC_BULGE)
    emit_fn(origin_xy, u_vec, v_vec, 0.0, vb)


def _build_flat_contour_with_bulge(
    spec: dict[str, Any],
    spans: dict[str, tuple[float, float]],
    effective_reliefs: list[dict[str, Any]],
) -> tuple[list[tuple[float, float, float]], dict[str, float], list[dict[str, Any]]]:
    """Build exact flat-pattern outer contour (with optional concave corner bulges) & bend lines."""
    length_mm = float(spec["length_mm"])
    width_mm = float(spec["width_mm"])
    bends_by_side = {str(b["edge_side"]): b for b in spec.get("bends", [])}

    extents: dict[str, float] = {}
    bend_lines: list[dict[str, Any]] = []

    for side in EDGE_SIDES:
        b = bends_by_side.get(side)
        if b is None:
            continue
        ba = float(b["bend_allowance_mm"])
        leg = float(b["leg_length_mm"])
        vs, ve = spans[side]
        origin_xy, u_vec, v_vec, _ = _edge_frame(length_mm, width_mm, side)
        direction = str(b.get("direction", "+Z"))
        b_dir = "UP" if direction == "+Z" else "DOWN"
        b_ang = float(b["bend_angle_deg"])

        if str(b["kind"]) == "jog":
            web_len = float(b["web_length_mm"])
            extents[side] = 2.0 * ba + web_len + leg
            u1 = 0.5 * ba
            u2 = 1.5 * ba + web_len
            bend_lines.append(
                {
                    "edge_side": side,
                    "x1": origin_xy[0] + u1 * u_vec[0] + vs * v_vec[0],
                    "y1": origin_xy[1] + u1 * u_vec[1] + vs * v_vec[1],
                    "x2": origin_xy[0] + u1 * u_vec[0] + ve * v_vec[0],
                    "y2": origin_xy[1] + u1 * u_vec[1] + ve * v_vec[1],
                    "bend_direction": b_dir,
                    "bend_angle_deg": b_ang,
                }
            )
            bend_lines.append(
                {
                    "edge_side": side,
                    "x1": origin_xy[0] + u2 * u_vec[0] + vs * v_vec[0],
                    "y1": origin_xy[1] + u2 * u_vec[1] + vs * v_vec[1],
                    "x2": origin_xy[0] + u2 * u_vec[0] + ve * v_vec[0],
                    "y2": origin_xy[1] + u2 * u_vec[1] + ve * v_vec[1],
                    "bend_direction": "DOWN" if b_dir == "UP" else "UP",
                    "bend_angle_deg": b_ang,
                }
            )
        else:
            extents[side] = ba + leg
            u1 = 0.5 * ba
            bend_lines.append(
                {
                    "edge_side": side,
                    "x1": origin_xy[0] + u1 * u_vec[0] + vs * v_vec[0],
                    "y1": origin_xy[1] + u1 * u_vec[1] + vs * v_vec[1],
                    "x2": origin_xy[0] + u1 * u_vec[0] + ve * v_vec[0],
                    "y2": origin_xy[1] + u1 * u_vec[1] + ve * v_vec[1],
                    "bend_direction": b_dir,
                    "bend_angle_deg": b_ang,
                }
            )

    # Map shared-corner reliefs by (side, corner)
    shared_by_edge: dict[tuple[str, str], dict[str, Any]] = {}
    single_by_edge: dict[tuple[str, str], dict[str, Any]] = {}
    for rel in effective_reliefs:
        if rel.get("shared_corner"):
            shared_by_edge[(str(rel["edge_side"]), str(rel["corner"]))] = rel
            shared_by_edge[(str(rel["other_side"]), str(rel["other_corner"]))] = rel
        else:
            single_by_edge[(str(rel["edge_side"]), str(rel["corner"]))] = rel

    verts: list[tuple[float, float, float]] = []

    def _emit(
        origin_xy: tuple[float, float],
        u_vec: tuple[float, float],
        v_vec: tuple[float, float],
        u: float,
        v: float,
        bulge: float = 0.0,
    ) -> None:
        verts.append(
            (
                origin_xy[0] + u * u_vec[0] + v * v_vec[0],
                origin_xy[1] + u * u_vec[1] + v * v_vec[1],
                bulge,
            )
        )

    for side in CCW_EDGES:
        origin_xy, u_vec, v_vec, elen = _edge_frame(length_mm, width_mm, side)
        ext = extents.get(side, 0.0)
        rel_start = shared_by_edge.get((side, "start"))
        rel_end = shared_by_edge.get((side, "end"))

        start_skip = 0.0
        end_skip = 0.0
        if rel_start is not None:
            rt = str(rel_start["relief_type"])
            start_skip = (
                float(rel_start["relief_width_mm"])
                if rt == "tear"
                else float(rel_start["relief_depth_mm"])
            )
        if rel_end is not None:
            rt = str(rel_end["relief_type"])
            end_skip = (
                float(rel_end["relief_width_mm"])
                if rt == "tear"
                else float(rel_end["relief_depth_mm"])
            )

        if ext <= 0.0:
            # Unbent side
            _emit(origin_xy, u_vec, v_vec, 0.0, 0.0)
            _emit(origin_xy, u_vec, v_vec, 0.0, elen)
            continue

        vs, ve = spans[side]
        s_rel_start = single_by_edge.get((side, "start"))
        s_rel_end = single_by_edge.get((side, "end"))

        # Start corner relief
        if rel_start is not None:
            rt = str(rel_start["relief_type"])
            if rt in ("round", "obround"):
                # Arc ends at (u=0, v=start_skip)
                _emit(origin_xy, u_vec, v_vec, 0.0, start_skip)
            else:
                _emit(origin_xy, u_vec, v_vec, -start_skip, start_skip)
                _emit(origin_xy, u_vec, v_vec, 0.0, start_skip)
        else:
            _emit(origin_xy, u_vec, v_vec, 0.0, 0.0)

        # Single-flange start relief notch
        if s_rel_start is not None:
            va = float(s_rel_start["v_start"])
            vb = float(s_rel_start["v_end"])
            dr = float(s_rel_start["relief_depth_mm"])
            s_rt = str(s_rel_start["relief_type"])
            _emit_single_relief_contour(_emit, origin_xy, u_vec, v_vec, s_rt, va, vb, dr)

        # Flange / hem / jog tab
        _emit(origin_xy, u_vec, v_vec, 0.0, vs)
        _emit(origin_xy, u_vec, v_vec, ext, vs)
        _emit(origin_xy, u_vec, v_vec, ext, ve)
        _emit(origin_xy, u_vec, v_vec, 0.0, ve)

        # Single-flange end relief notch
        if s_rel_end is not None:
            va = float(s_rel_end["v_start"])
            vb = float(s_rel_end["v_end"])
            dr = float(s_rel_end["relief_depth_mm"])
            s_rt = str(s_rel_end["relief_type"])
            _emit_single_relief_contour(_emit, origin_xy, u_vec, v_vec, s_rt, va, vb, dr)

        # End corner relief
        if rel_end is not None:
            rt = str(rel_end["relief_type"])
            if rt in ("round", "obround"):
                # Negative bulge produces a CW concave quarter-arc curving inside the plate
                _emit(origin_xy, u_vec, v_vec, 0.0, elen - end_skip, -QUARTER_ARC_BULGE)
            else:
                _emit(origin_xy, u_vec, v_vec, 0.0, elen - end_skip)
                _emit(origin_xy, u_vec, v_vec, -end_skip, elen - end_skip)
        else:
            _emit(origin_xy, u_vec, v_vec, 0.0, elen)

    return (_simplify_closed_poly_with_bulge(verts), extents, bend_lines)


def _cutout_dxf_entities(
    spec: dict[str, Any],
    spans: dict[str, tuple[float, float]],
    cut: dict[str, Any],
) -> list[str]:
    target_wall = str(cut["target_wall"])
    origin_xy, u_vec, v_vec, _, _, _, _, _, _, _, _, flat_u_offset = _wall_frame_3d(
        spec, spans, target_wall
    )
    cu = float(cut["center_u_mm"])
    cv = float(cut["center_v_mm"])
    ang = math.radians(float(cut.get("angle_deg", 0.0)))
    ca, sa = math.cos(ang), math.sin(ang)

    def _flat_pt(du: float, dv: float) -> tuple[float, float]:
        ru = flat_u_offset + cu + du * ca - dv * sa
        rv = cv + du * sa + dv * ca
        return (
            origin_xy[0] + ru * u_vec[0] + rv * v_vec[0],
            origin_xy[1] + ru * u_vec[1] + rv * v_vec[1],
        )

    def _polyline(pts: list[tuple[float, float, float]]) -> list[str]:
        out = [
            "0",
            "POLYLINE",
            "8",
            "CUTOUTS",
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
        for px, py, bulge in pts:
            out.extend(
                ["0", "VERTEX", "8", "CUTOUTS", "10", f"{px:.4f}", "20", f"{py:.4f}", "30", "0.0"]
            )
            if abs(bulge) > EPS:
                out.extend(["42", f"{bulge:.6f}"])
        out.extend(["0", "SEQEND", "8", "CUTOUTS"])
        return out

    shape = str(cut["shape"])
    if shape == "circle":
        cx, cy = _flat_pt(0.0, 0.0)
        r = 0.5 * float(cut["diameter_mm"])
        return [
            "0",
            "CIRCLE",
            "8",
            "CUTOUTS",
            "10",
            f"{cx:.4f}",
            "20",
            f"{cy:.4f}",
            "30",
            "0.0",
            "40",
            f"{r:.4f}",
        ]

    if shape == "rectangle":
        hw = 0.5 * float(cut["width_mm"])
        hh = 0.5 * float(cut["height_mm"])
        cr = float(cut.get("corner_radius_mm", 0.0))
        if cr <= EPS:
            corners = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
            return _polyline([(*_flat_pt(dx, dy), 0.0) for dx, dy in corners])
        iw = max(0.0, hw - cr)
        ih = max(0.0, hh - cr)
        raw_verts = [
            (-iw, -hh, 0.0),
            (iw, -hh, QUARTER_ARC_BULGE),
            (hw, -ih, 0.0),
            (hw, ih, QUARTER_ARC_BULGE),
            (iw, hh, 0.0),
            (-iw, hh, QUARTER_ARC_BULGE),
            (-hw, ih, 0.0),
            (-hw, -ih, QUARTER_ARC_BULGE),
        ]
        return _polyline(
            _simplify_closed_poly_with_bulge([(*_flat_pt(dx, dy), b) for dx, dy, b in raw_verts])
        )

    if shape == "slot":
        sl = float(cut["slot_length_mm"])
        sw = float(cut["slot_width_mm"])
        r = 0.5 * sw
        hc = 0.5 * (sl - sw)
        raw_verts = [
            (-hc, -r, 0.0),
            (hc, -r, 1.0),
            (hc, r, 0.0),
            (-hc, r, 1.0),
        ]
        return _polyline([(*_flat_pt(dx, dy), b) for dx, dy, b in raw_verts])

    raise ValueError(f"Unsupported cutout shape '{shape}'.")


def _format_dxf_flat_pattern(
    contour_verts: list[tuple[float, float, float]],
    bend_lines: list[dict[str, Any]],
    cutout_entities: list[str] | None = None,
) -> str:
    lines: list[str] = [
        "0",
        "SECTION",
        "2",
        "HEADER",
        "9",
        "$ACADVER",
        "1",
        "AC1009",  # DXF R12 (universal CAD/CAM compatibility)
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
        "3",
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
        "LAYER",
        "2",
        "CUTOUTS",
        "70",
        "0",
        "62",
        "3",
        "6",
        "CONTINUOUS",
        "0",
        "ENDTAB",
        "0",
        "ENDSEC",
        "0",
        "SECTION",
        "2",
        "ENTITIES",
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
    for px, py, bulge in contour_verts:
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
        if abs(bulge) > EPS:
            lines.extend(["42", f"{bulge:.6f}"])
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
    if cutout_entities:
        lines.extend(cutout_entities)
    lines.extend(["0", "ENDSEC", "0", "EOF", ""])
    return "\n".join(lines)


def _sheet_metal_response(
    *,
    doc: Any,
    body: Any,
    operation: str,
    bend_allowance_mm: float,
    spec: dict[str, Any],
    effective_reliefs: list[dict[str, Any]],
    verification: dict[str, Any],
    backend_used: str = "native",
) -> dict[str, Any]:
    return {
        "document_name": str(doc.Name),
        "body_name": str(body.Name),
        "operation": operation,
        "bend_allowance_mm": bend_allowance_mm,
        "bend_count": len(spec.get("bends", [])),
        "cutout_count": len(spec.get("cutouts", [])),
        "relief_count": len(effective_reliefs),
        "backend_used": backend_used,
        "verification": verification,
    }


def handle_sheet_metal_capabilities(_params: dict[str, Any]) -> dict[str, Any]:
    return probe_sheetmetal_addon()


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
            "reliefs": [],
            "cutouts": [],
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
        return _sheet_metal_response(
            doc=doc,
            body=body,
            operation="base_wall",
            bend_allowance_mm=0.0,
            spec=spec,
            effective_reliefs=[],
            verification=verification,
            backend_used="native",
        )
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
    edge_side = _validate_edge_side(params["edge_side"])
    direction = _validate_direction(params.get("direction"))
    start_inset_mm = _validate_non_negative(params.get("start_inset_mm", 0.0), "start_inset_mm")
    end_inset_mm = _validate_non_negative(params.get("end_inset_mm", 0.0), "end_inset_mm")
    relief_type = _validate_relief_type(params.get("relief_type", "none"), allow_none=True)
    rw_raw = params.get("relief_width_mm")
    rd_raw = params.get("relief_depth_mm")
    relief_width_mm = require_positive(rw_raw, "relief_width_mm") if rw_raw is not None else None
    relief_depth_mm = require_positive(rd_raw, "relief_depth_mm") if rd_raw is not None else None
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)

    doc.openTransaction(f"SheetMetal_{kind}")
    tx_open = True
    try:
        body = resolve_body(doc, str(body_name) if body_name else None, create_if_missing=False)
        has_spec = hasattr(body, SPEC_PROP)
        backend_used = resolve_backend(
            params.get("backend", "auto"),
            has_spec=has_spec,
            operation=kind,
        )

        if backend_used == "sheetmetal_addon":
            if has_spec:
                raise ValueError(
                    f"Body '{body.Name}' carries a native AutomatonSheetMetalSpec manifest. "
                    "Mixing backend='sheetmetal_addon' on a native sheet-metal body is "
                    "disallowed because subsequent native rebuilds would discard the addon bend. "
                    "Use backend='native' or target a non-manifest body."
                )
            br_raw = params.get("bend_radius_mm")
            if br_raw is None:
                raise ValueError(
                    "bend_radius_mm is required when using backend='sheetmetal_addon' on a "
                    "non-manifest body."
                )
            bend_radius_mm = require_positive(br_raw, "bend_radius_mm")
            vol_before, area_before = body_shape_metrics(body)
            addon_shape = execute_addon_bend(
                doc,
                body,
                kind=kind,
                edge_side=edge_side,
                leg_length_mm=leg_length_mm,
                bend_angle_deg=bend_angle_deg,
                bend_radius_mm=bend_radius_mm,
                direction=direction,
                start_inset_mm=start_inset_mm,
                end_inset_mm=end_inset_mm,
                relief_type=relief_type,
                relief_width_mm=relief_width_mm,
                relief_depth_mm=relief_depth_mm,
                vol_before=vol_before,
            )
            base_feat = getattr(body, "BaseFeature", None)
            if base_feat is not None:
                base_feat.Shape = addon_shape
            elif getattr(body, "Shape", None) is not addon_shape:
                raise RuntimeError(
                    f"Body '{body.Name}' has no BaseFeature to assign the SheetMetal addon "
                    "result shape; refusing to silently discard geometry."
                )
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
                    f"Sheet metal {kind} (addon) failed: "
                    f"{'; '.join(verification['recompute_errors'])}"
                )
            doc.commitTransaction()
            tx_open = False
            empty_spec: dict[str, Any] = {"bends": [], "reliefs": [], "cutouts": []}
            return _sheet_metal_response(
                doc=doc,
                body=body,
                operation=kind,
                bend_allowance_mm=0.0,
                spec=empty_spec,
                effective_reliefs=[],
                verification=verification,
                backend_used="sheetmetal_addon",
            )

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
                "start_inset_mm": start_inset_mm,
                "end_inset_mm": end_inset_mm,
                "relief_type": relief_type,
                "relief_width_mm": relief_width_mm,
                "relief_depth_mm": relief_depth_mm,
            }
        )

        vol_before, area_before = body_shape_metrics(body)
        rebuilt, _, effective_reliefs = _rebuild_sheet_metal_shape(spec)
        body.BaseFeature.Shape = rebuilt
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
        return _sheet_metal_response(
            doc=doc,
            body=body,
            operation=kind,
            bend_allowance_mm=bend_allowance,
            spec=spec,
            effective_reliefs=effective_reliefs,
            verification=verification,
            backend_used="native",
        )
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


def handle_sheet_metal_jog(params: dict[str, Any]) -> dict[str, Any]:
    edge_side = _validate_edge_side(params["edge_side"])
    jog_height_mm = require_positive(params["jog_height_mm"], "jog_height_mm")
    jog_length_mm = require_positive(params["jog_length_mm"], "jog_length_mm")
    bend_angle_deg = require_positive(params.get("bend_angle_deg", 90.0), "bend_angle_deg")
    if bend_angle_deg > 90.0:
        raise ValueError("bend_angle_deg for jog must be in (0, 90].")
    direction = _validate_direction(params.get("direction"))
    start_inset_mm = _validate_non_negative(params.get("start_inset_mm", 0.0), "start_inset_mm")
    end_inset_mm = _validate_non_negative(params.get("end_inset_mm", 0.0), "end_inset_mm")
    relief_type = _validate_relief_type(params.get("relief_type", "none"), allow_none=True)
    rw_raw = params.get("relief_width_mm")
    rd_raw = params.get("relief_depth_mm")
    relief_width_mm = require_positive(rw_raw, "relief_width_mm") if rw_raw is not None else None
    relief_depth_mm = require_positive(rd_raw, "relief_depth_mm") if rd_raw is not None else None
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)
    doc.openTransaction("SheetMetal_jog")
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
            else float(spec["bend_radius_mm"])
        )
        web_length_mm = _compute_jog_web(
            jog_height_mm=jog_height_mm,
            bend_angle_deg=bend_angle_deg,
            bend_radius_mm=bend_radius_mm,
            thickness_mm=thickness_mm,
        )
        k_factor = float(spec["k_factor"])
        ba = math.radians(bend_angle_deg) * (bend_radius_mm + k_factor * thickness_mm)

        spec["bends"].append(
            {
                "edge_side": edge_side,
                "kind": "jog",
                "leg_length_mm": jog_length_mm,
                "bend_angle_deg": bend_angle_deg,
                "bend_radius_mm": bend_radius_mm,
                "bend_allowance_mm": ba,
                "direction": direction,
                "jog_height_mm": jog_height_mm,
                "web_length_mm": web_length_mm,
                "start_inset_mm": start_inset_mm,
                "end_inset_mm": end_inset_mm,
                "relief_type": relief_type,
                "relief_width_mm": relief_width_mm,
                "relief_depth_mm": relief_depth_mm,
            }
        )

        vol_before, area_before = body_shape_metrics(body)
        rebuilt, _, effective_reliefs = _rebuild_sheet_metal_shape(spec)
        body.BaseFeature.Shape = rebuilt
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
                f"Sheet metal jog failed: {'; '.join(verification['recompute_errors'])}"
            )
        doc.commitTransaction()
        tx_open = False
        return _sheet_metal_response(
            doc=doc,
            body=body,
            operation="jog",
            bend_allowance_mm=2.0 * ba,
            spec=spec,
            effective_reliefs=effective_reliefs,
            verification=verification,
            backend_used="native",
        )
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_sheet_metal_multi_flange(params: dict[str, Any]) -> dict[str, Any]:
    raw_sides = params.get("edge_sides")
    if not isinstance(raw_sides, list) or len(raw_sides) < 2 or len(raw_sides) > 4:
        raise ValueError("edge_sides must be a list of 2 to 4 unique edge sides.")
    edge_sides = [_validate_edge_side(s) for s in raw_sides]
    if len(set(edge_sides)) != len(edge_sides):
        raise ValueError(f"edge_sides must contain unique sides (got {edge_sides}).")

    flange_length_mm = require_positive(params["flange_length_mm"], "flange_length_mm")
    bend_angle_deg = require_positive(params.get("bend_angle_deg", 90.0), "bend_angle_deg")
    if bend_angle_deg > 180.0:
        raise ValueError("bend_angle_deg must be in (0, 180].")
    direction = _validate_direction(params.get("direction"))
    gap_raw = params.get("corner_gap_mm")
    corner_gap_mm = (
        _validate_non_negative(gap_raw, "corner_gap_mm") if gap_raw is not None else None
    )
    relief_type = _validate_relief_type(params.get("relief_type", "none"), allow_none=True)
    rw_raw = params.get("relief_width_mm")
    rd_raw = params.get("relief_depth_mm")
    relief_width_mm = require_positive(rw_raw, "relief_width_mm") if rw_raw is not None else None
    relief_depth_mm = require_positive(rd_raw, "relief_depth_mm") if rd_raw is not None else None
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)
    doc.openTransaction("SheetMetal_multi_flange")
    tx_open = True
    try:
        body = resolve_body(doc, str(body_name) if body_name else None, create_if_missing=False)
        spec = _load_spec(body)
        existing_sides = {str(b["edge_side"]) for b in spec["bends"]}
        conflicts = sorted(existing_sides.intersection(edge_sides))
        if conflicts:
            raise ValueError(
                f"Edge(s) already have a bend feature on '{body.Name}': {', '.join(conflicts)}."
            )

        thickness_mm = float(spec["thickness_mm"])
        br_raw = params.get("bend_radius_mm")
        bend_radius_mm = (
            require_positive(br_raw, "bend_radius_mm")
            if br_raw is not None
            else float(spec["bend_radius_mm"])
        )
        k_factor = float(spec["k_factor"])
        ba = math.radians(bend_angle_deg) * (bend_radius_mm + k_factor * thickness_mm)

        for side in edge_sides:
            spec["bends"].append(
                {
                    "edge_side": side,
                    "kind": "flange",
                    "leg_length_mm": flange_length_mm,
                    "bend_angle_deg": bend_angle_deg,
                    "bend_radius_mm": bend_radius_mm,
                    "bend_allowance_mm": ba,
                    "direction": direction,
                    "start_inset_mm": 0.0,
                    "end_inset_mm": 0.0,
                    "corner_gap_mm": corner_gap_mm,
                    "relief_type": relief_type,
                    "relief_width_mm": relief_width_mm,
                    "relief_depth_mm": relief_depth_mm,
                }
            )

        vol_before, area_before = body_shape_metrics(body)
        rebuilt, _, effective_reliefs = _rebuild_sheet_metal_shape(spec)
        body.BaseFeature.Shape = rebuilt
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
                f"Sheet metal multi_flange failed: {'; '.join(verification['recompute_errors'])}"
            )
        doc.commitTransaction()
        tx_open = False
        return _sheet_metal_response(
            doc=doc,
            body=body,
            operation="multi_flange",
            bend_allowance_mm=ba,
            spec=spec,
            effective_reliefs=effective_reliefs,
            verification=verification,
            backend_used="native",
        )
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_sheet_metal_bend_relief(params: dict[str, Any]) -> dict[str, Any]:
    relief_type = _validate_relief_type(params["relief_type"], allow_none=False)
    edge_side_raw = params.get("edge_side")
    edge_side = _validate_edge_side(edge_side_raw) if edge_side_raw is not None else None
    corners = str(params.get("corners") or "both").strip().lower()
    if corners not in RELIEF_CORNERS:
        raise ValueError(
            f"Unsupported corners '{corners}'. Expected one of: {', '.join(RELIEF_CORNERS)}."
        )
    rw_raw = params.get("relief_width_mm")
    rd_raw = params.get("relief_depth_mm")
    relief_width_mm = require_positive(rw_raw, "relief_width_mm") if rw_raw is not None else None
    relief_depth_mm = require_positive(rd_raw, "relief_depth_mm") if rd_raw is not None else None
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)
    doc.openTransaction("SheetMetal_bend_relief")
    tx_open = True
    try:
        body = resolve_body(doc, str(body_name) if body_name else None, create_if_missing=False)
        spec = _load_spec(body)
        if not spec["bends"]:
            raise ValueError(f"Body '{body.Name}' has no bend features to apply reliefs to.")

        target_bends = [
            b for b in spec["bends"] if edge_side is None or str(b["edge_side"]) == edge_side
        ]
        if not target_bends:
            raise ValueError(f"Edge '{edge_side}' has no bend feature on body '{body.Name}'.")

        corner_list = ["start", "end"] if corners == "both" else [corners]
        existing_map: dict[tuple[str, str], int] = {
            (str(r["edge_side"]), str(r["corner"])): idx for idx, r in enumerate(spec["reliefs"])
        }
        for b in target_bends:
            side = str(b["edge_side"])
            for c in corner_list:
                entry = {
                    "edge_side": side,
                    "corner": c,
                    "relief_type": relief_type,
                    "relief_width_mm": relief_width_mm,
                    "relief_depth_mm": relief_depth_mm,
                }
                if (side, c) in existing_map:
                    spec["reliefs"][existing_map[(side, c)]] = entry
                else:
                    existing_map[(side, c)] = len(spec["reliefs"])
                    spec["reliefs"].append(entry)

        vol_before, area_before = body_shape_metrics(body)
        rebuilt, _, effective_reliefs = _rebuild_sheet_metal_shape(spec)
        body.BaseFeature.Shape = rebuilt
        _save_spec(body, spec)
        doc.recompute()

        tip = getattr(body, "Tip", None)
        if tip is None:
            raise RuntimeError("Sheet metal body has no tip feature.")
        verification = verify_feature(
            doc,
            body,
            tip,
            expected_delta="any",
            vol_before=vol_before,
            area_before=area_before,
        )
        if not verification["valid"]:
            raise RuntimeError(
                f"Sheet metal bend_relief failed: {'; '.join(verification['recompute_errors'])}"
            )
        doc.commitTransaction()
        tx_open = False
        return _sheet_metal_response(
            doc=doc,
            body=body,
            operation="bend_relief",
            bend_allowance_mm=0.0,
            spec=spec,
            effective_reliefs=effective_reliefs,
            verification=verification,
            backend_used="native",
        )
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_sheet_metal_cutout(params: dict[str, Any]) -> dict[str, Any]:
    shape = str(params["shape"]).strip().lower()
    if shape not in CUTOUT_SHAPES:
        raise ValueError(
            f"Unsupported cutout shape '{shape}'. Expected one of: {', '.join(CUTOUT_SHAPES)}."
        )
    raw_wall = str(params.get("target_wall") or "base").strip()
    if raw_wall.lower() == "base":
        target_wall = "base"
    elif raw_wall.lower().startswith("jog:"):
        target_wall = f"jog:{_validate_edge_side(raw_wall[4:])}"
    else:
        target_wall = _validate_edge_side(raw_wall)
    if target_wall not in CUTOUT_WALLS:
        raise ValueError(
            f"Unsupported target_wall '{target_wall}'. Expected one of: {', '.join(CUTOUT_WALLS)}."
        )

    center_u_mm = require_finite(params["center_u_mm"], "center_u_mm")
    center_v_mm = require_finite(params["center_v_mm"], "center_v_mm")
    angle_deg = require_finite(params.get("angle_deg", 0.0), "angle_deg")
    corner_radius_mm = _validate_non_negative(
        params.get("corner_radius_mm", 0.0), "corner_radius_mm"
    )

    width_mm = (
        require_positive(params["width_mm"], "width_mm")
        if params.get("width_mm") is not None
        else None
    )
    height_mm = (
        require_positive(params["height_mm"], "height_mm")
        if params.get("height_mm") is not None
        else None
    )
    diameter_mm = (
        require_positive(params["diameter_mm"], "diameter_mm")
        if params.get("diameter_mm") is not None
        else None
    )
    slot_length_mm = (
        require_positive(params["slot_length_mm"], "slot_length_mm")
        if params.get("slot_length_mm") is not None
        else None
    )
    slot_width_mm = (
        require_positive(params["slot_width_mm"], "slot_width_mm")
        if params.get("slot_width_mm") is not None
        else None
    )

    if shape == "rectangle":
        if width_mm is None or height_mm is None:
            raise ValueError("rectangle cutout requires positive width_mm and height_mm.")
        if diameter_mm is not None or slot_length_mm is not None or slot_width_mm is not None:
            raise ValueError(
                "rectangle cutout accepts only width_mm, height_mm, and corner_radius_mm."
            )
        if 2.0 * corner_radius_mm > min(width_mm, height_mm):
            raise ValueError(
                f"corner_radius_mm ({corner_radius_mm}) must be <= min(width_mm, height_mm) / 2 "
                f"({0.5 * min(width_mm, height_mm):.4f})."
            )
    elif shape == "circle":
        if diameter_mm is None:
            raise ValueError("circle cutout requires positive diameter_mm.")
        if (
            width_mm is not None
            or height_mm is not None
            or slot_length_mm is not None
            or slot_width_mm is not None
            or corner_radius_mm > 0.0
        ):
            raise ValueError("circle cutout accepts only diameter_mm.")
    elif shape == "slot":
        if slot_length_mm is None or slot_width_mm is None:
            raise ValueError("slot cutout requires positive slot_length_mm and slot_width_mm.")
        if slot_length_mm <= slot_width_mm + 2.0 * EPS:
            raise ValueError(
                f"slot cutout requires slot_length_mm ({slot_length_mm}) > "
                f"slot_width_mm ({slot_width_mm})."
            )
        if (
            width_mm is not None
            or height_mm is not None
            or diameter_mm is not None
            or corner_radius_mm > 0.0
        ):
            raise ValueError("slot cutout accepts only slot_length_mm and slot_width_mm.")

    body_name = params.get("body_name")
    document_name = params.get("document_name")
    doc = resolve_document(str(document_name) if document_name else None)
    ensure_undo_enabled(doc)
    doc.openTransaction("SheetMetal_cutout")
    tx_open = True
    try:
        body = resolve_body(doc, str(body_name) if body_name else None, create_if_missing=False)
        spec = _load_spec(body)

        cutout_entry: dict[str, Any] = {
            "shape": shape,
            "target_wall": target_wall,
            "center_u_mm": center_u_mm,
            "center_v_mm": center_v_mm,
            "width_mm": width_mm,
            "height_mm": height_mm,
            "diameter_mm": diameter_mm,
            "slot_length_mm": slot_length_mm,
            "slot_width_mm": slot_width_mm,
            "corner_radius_mm": corner_radius_mm,
            "angle_deg": angle_deg,
        }
        spec["cutouts"].append(cutout_entry)

        vol_before, area_before = body_shape_metrics(body)
        rebuilt, _, effective_reliefs = _rebuild_sheet_metal_shape(spec)
        body.BaseFeature.Shape = rebuilt
        _save_spec(body, spec)
        doc.recompute()

        tip = getattr(body, "Tip", None)
        if tip is None:
            raise RuntimeError("Sheet metal body has no tip feature.")
        verification = verify_feature(
            doc,
            body,
            tip,
            expected_delta="decrease",
            vol_before=vol_before,
            area_before=area_before,
        )
        if not verification["valid"]:
            raise RuntimeError(
                f"Sheet metal cutout failed: {'; '.join(verification['recompute_errors'])}"
            )
        doc.commitTransaction()
        tx_open = False
        return _sheet_metal_response(
            doc=doc,
            body=body,
            operation="cutout",
            bend_allowance_mm=0.0,
            spec=spec,
            effective_reliefs=effective_reliefs,
            verification=verification,
            backend_used="native",
        )
    except Exception:
        if tx_open:
            abort_transaction_safely(doc)
        raise


def handle_export_flat_pattern_dxf(params: dict[str, Any]) -> dict[str, Any]:
    raw_path = str(params["output_path"]).strip()
    if not raw_path:
        raise ValueError("output_path must not be empty.")
    out_path = Path(raw_path).expanduser().resolve()
    body_name = params.get("body_name")
    document_name = params.get("document_name")

    doc = resolve_document(str(document_name) if document_name else None)
    body = resolve_body(doc, str(body_name) if body_name else None, create_if_missing=False)
    has_spec = hasattr(body, SPEC_PROP)
    backend_used = resolve_backend(
        params.get("backend", "auto"),
        has_spec=has_spec,
        operation="export_flat_pattern_dxf",
    )

    if backend_used == "sheetmetal_addon":
        k_factor = None
        if has_spec:
            k_factor = float(_load_spec(body).get("k_factor", 0.40))
        return execute_addon_unfold_dxf(doc, body, out_path=out_path, k_factor=k_factor)

    spec = _load_spec(body)
    spans, effective_reliefs = _compute_effective_layout(spec)
    contour_verts, extents, bend_lines = _build_flat_contour_with_bulge(
        spec, spans, effective_reliefs
    )
    cutout_entities: list[str] = []
    for cut in spec.get("cutouts", []):
        _validate_cutout_bounds(spec, spans, effective_reliefs, cut)
        cutout_entities.extend(_cutout_dxf_entities(spec, spans, cut))

    length_mm = float(spec["length_mm"])
    width_mm = float(spec["width_mm"])
    x_min = -extents.get("-X", 0.0)
    x_max = length_mm + extents.get("+X", 0.0)
    y_min = -extents.get("-Y", 0.0)
    y_max = width_mm + extents.get("+Y", 0.0)

    dxf_text = _format_dxf_flat_pattern(contour_verts, bend_lines, cutout_entities)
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
        "cutout_count": len(spec.get("cutouts", [])),
        "relief_count": len(effective_reliefs),
        "backend_used": "native",
        "bend_lines": bend_lines,
    }

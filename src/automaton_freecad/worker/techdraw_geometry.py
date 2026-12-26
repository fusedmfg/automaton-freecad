"""Pure-stdlib 2D TechDraw geometry, vector glyphs, and PDF/SVG/DXF R12 renderers.

Zero FreeCAD, pydantic, or third-party imports (runs identically in FreeCADCmd
worker and standalone Python <=3.11 unit tests).
"""

from __future__ import annotations

import html
import math
from collections.abc import Sequence
from dataclasses import dataclass, field

_MM_TO_PT = 72.0 / 25.4
_BEZIER_K = 0.55228475
_MAX_SCANLINES = 10_000

_LINE_STYLES = ("solid", "hidden", "center", "phantom")

_PDF_DASH = {
    "solid": "[] 0 d",
    "hidden": "[3 2] 0 d",
    "center": "[10 2 2 2] 0 d",
    "phantom": "[14 2 2 2 2 2] 0 d",
}

_SVG_DASH = {
    "solid": None,
    "hidden": "2,1.2",
    "center": "5,1.2,1,1.2",
    "phantom": "6,1.2,1,1.2,1,1.2",
}

_DXF_LTYPE_BY_STYLE = {
    "solid": "CONTINUOUS",
    "hidden": "DASHED",
    "center": "CENTER",
    "phantom": "PHANTOM",
}

# (layer_name, ACI color, default linetype)
DXF_LAYERS: tuple[tuple[str, int, str], ...] = (
    ("BORDER", 7, "CONTINUOUS"),
    ("VISIBLE", 7, "CONTINUOUS"),
    ("HIDDEN", 8, "DASHED"),
    ("SECTION_CUT", 7, "PHANTOM"),
    ("HATCH", 8, "CONTINUOUS"),
    ("SECTION_LINES", 1, "PHANTOM"),
    ("DETAIL_BORDER", 5, "PHANTOM"),
    ("CENTERLINES", 1, "CENTER"),
    ("ANNOTATIONS", 7, "CONTINUOUS"),
)


def _require_finite_scalar(value: float, name: str) -> float:
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite (got {value!r}).")
    return fval


def _validate_pt(x: float, y: float, label: str = "point") -> tuple[float, float]:
    fx = _require_finite_scalar(x, f"{label}.x")
    fy = _require_finite_scalar(y, f"{label}.y")
    return (fx, fy)


def _rotate_pt(x: float, y: float, cos_a: float, sin_a: float) -> tuple[float, float]:
    return (x * cos_a - y * sin_a, x * sin_a + y * cos_a)


def hatch_polygon_rings(
    rings: Sequence[Sequence[tuple[float, float]]],
    spacing: float,
    angle_deg: float = 45.0,
) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Generate even-odd scanline hatch segments across outer and inner hole rings.

    Uses strict half-open edge crossings ``(y0 <= y_k < y1) or (y1 <= y_k < y0)``
    to avoid double-counting shared vertices across consecutive edges.
    """
    step = _require_finite_scalar(spacing, "spacing")
    if step <= 0.0:
        raise ValueError(f"spacing must be positive (got {spacing!r}).")
    ang = _require_finite_scalar(angle_deg, "angle_deg")

    rad = math.radians(ang)
    cos_neg = math.cos(-rad)
    sin_neg = math.sin(-rad)
    cos_pos = math.cos(rad)
    sin_pos = math.sin(rad)

    segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
    y_min = math.inf
    y_max = -math.inf

    for ring in rings:
        if len(ring) < 3:
            continue
        rot_pts = [
            _rotate_pt(
                _require_finite_scalar(p[0], "ring.x"),
                _require_finite_scalar(p[1], "ring.y"),
                cos_neg,
                sin_neg,
            )
            for p in ring
        ]
        # Ensure ring is closed
        if math.hypot(rot_pts[0][0] - rot_pts[-1][0], rot_pts[0][1] - rot_pts[-1][1]) > 1e-12:
            rot_pts.append(rot_pts[0])
        for p in rot_pts:
            if p[1] < y_min:
                y_min = p[1]
            if p[1] > y_max:
                y_max = p[1]
        for i in range(len(rot_pts) - 1):
            p0 = rot_pts[i]
            p1 = rot_pts[i + 1]
            if p0[1] != p1[1]:
                segments.append((p0, p1))

    if not segments or not math.isfinite(y_min) or (y_max - y_min) <= 1e-6:
        return []

    k_start = math.floor(y_min / step)
    y_first = k_start * step + 0.5 * step
    while y_first <= y_min:
        y_first += step
    est_scanlines = 0 if y_first >= y_max else math.floor((y_max - y_first) / step) + 1
    if est_scanlines > _MAX_SCANLINES:
        raise ValueError(
            f"Hatch spacing {step} produces {est_scanlines} scanlines "
            f"(limit {_MAX_SCANLINES}); increase hatch_spacing_mm."
        )
    scan_ys: list[float] = []
    y_k = y_first
    while y_k < y_max:
        scan_ys.append(y_k)
        y_k += step

    if not scan_ys:
        scan_ys.append(0.5 * (y_min + y_max))

    out: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for y_val in scan_ys:
        xs: list[float] = []
        for (x0, y0), (x1, y1) in segments:
            if (y0 <= y_val < y1) or (y1 <= y_val < y0):
                t = (y_val - y0) / (y1 - y0)
                xs.append(x0 + t * (x1 - x0))
        if len(xs) < 2:
            continue
        xs.sort()
        for i in range(0, len(xs) - 1, 2):
            xa, xb = xs[i], xs[i + 1]
            if xb - xa <= 1e-9:
                continue
            pa = _rotate_pt(xa, y_val, cos_pos, sin_pos)
            pb = _rotate_pt(xb, y_val, cos_pos, sin_pos)
            out.append((pa, pb))
    return out


def clip_polylines_to_circle(
    polylines: Sequence[Sequence[tuple[float, float]]],
    cx: float,
    cy: float,
    radius: float,
) -> list[list[tuple[float, float]]]:
    """Clip 2D polylines analytically against a circle using exact quadratic roots."""
    fcx = _require_finite_scalar(cx, "cx")
    fcy = _require_finite_scalar(cy, "cy")
    fr = _require_finite_scalar(radius, "radius")
    if fr <= 0.0:
        raise ValueError(f"radius must be positive (got {radius!r}).")
    r_sq = fr * fr

    clipped: list[list[tuple[float, float]]] = []
    for poly in polylines:
        if len(poly) < 2:
            continue
        current: list[tuple[float, float]] = []
        for i in range(len(poly) - 1):
            x0, y0 = _validate_pt(poly[i][0], poly[i][1], "poly")
            x1, y1 = _validate_pt(poly[i + 1][0], poly[i + 1][1], "poly")
            dx = x1 - x0
            dy = y1 - y0
            a = dx * dx + dy * dy
            if a <= 1e-18:
                continue
            fx = x0 - fcx
            fy = y0 - fcy
            b = 2.0 * (fx * dx + fy * dy)
            c = fx * fx + fy * fy - r_sq
            disc = b * b - 4.0 * a * c
            if disc <= 0.0:
                if len(current) >= 2:
                    clipped.append(current)
                current = []
                continue
            sqrt_disc = math.sqrt(disc)
            t1 = (-b - sqrt_disc) / (2.0 * a)
            t2 = (-b + sqrt_disc) / (2.0 * a)
            lo = max(0.0, t1)
            hi = min(1.0, t2)
            if hi - lo <= 1e-9:
                if len(current) >= 2:
                    clipped.append(current)
                current = []
                continue
            p_lo = (x0 + lo * dx, y0 + lo * dy)
            p_hi = (x0 + hi * dx, y0 + hi * dy)
            if (
                current
                and lo <= 1e-9
                and math.hypot(p_lo[0] - current[-1][0], p_lo[1] - current[-1][1]) <= 1e-7
            ):
                current.append(p_hi)
            else:
                if len(current) >= 2:
                    clipped.append(current)
                current = [p_lo, p_hi]
            if hi < 1.0 - 1e-9:
                if len(current) >= 2:
                    clipped.append(current)
                current = []
        if len(current) >= 2:
            clipped.append(current)
    return clipped


@dataclass(frozen=True)
class SceneLine:
    x1: float
    y1: float
    x2: float
    y2: float
    layer: str = "VISIBLE"
    style: str = "solid"
    width_mm: float = 0.25
    color_rgb: tuple[float, float, float] = (0.05, 0.08, 0.12)


@dataclass(frozen=True)
class ScenePolyline:
    points: tuple[tuple[float, float], ...]
    layer: str = "VISIBLE"
    style: str = "solid"
    closed: bool = False
    width_mm: float = 0.25
    color_rgb: tuple[float, float, float] = (0.05, 0.08, 0.12)


@dataclass(frozen=True)
class SceneCircle:
    cx: float
    cy: float
    r: float
    layer: str = "ANNOTATIONS"
    style: str = "solid"
    width_mm: float = 0.20
    color_rgb: tuple[float, float, float] = (0.05, 0.08, 0.12)
    filled: bool = False


@dataclass(frozen=True)
class SceneArc:
    cx: float
    cy: float
    r: float
    start_deg: float
    end_deg: float
    layer: str = "ANNOTATIONS"
    style: str = "solid"
    width_mm: float = 0.20
    color_rgb: tuple[float, float, float] = (0.05, 0.08, 0.12)


@dataclass(frozen=True)
class SceneFilledPoly:
    points: tuple[tuple[float, float], ...]
    layer: str = "ANNOTATIONS"
    color_rgb: tuple[float, float, float] = (0.05, 0.08, 0.12)


@dataclass(frozen=True)
class SceneText:
    x: float
    y: float
    text: str
    layer: str = "ANNOTATIONS"
    size_pt: float = 8.0
    align: str = "left"
    color_rgb: tuple[float, float, float] = (0.10, 0.12, 0.15)


@dataclass
class DrawingScene:
    """Backend-agnostic 2D drawing IR in sheet millimeters (bottom-left origin)."""

    width_mm: float
    height_mm: float
    lines: list[SceneLine] = field(default_factory=list)
    polylines: list[ScenePolyline] = field(default_factory=list)
    circles: list[SceneCircle] = field(default_factory=list)
    arcs: list[SceneArc] = field(default_factory=list)
    filled_polys: list[SceneFilledPoly] = field(default_factory=list)
    texts: list[SceneText] = field(default_factory=list)

    def add_line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        *,
        layer: str = "VISIBLE",
        style: str = "solid",
        width_mm: float = 0.25,
        color_rgb: tuple[float, float, float] = (0.05, 0.08, 0.12),
    ) -> None:
        self.lines.append(
            SceneLine(
                x1, y1, x2, y2, layer=layer, style=style, width_mm=width_mm, color_rgb=color_rgb
            )
        )

    def add_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        *,
        layer: str = "BORDER",
        style: str = "solid",
        width_mm: float = 0.25,
        color_rgb: tuple[float, float, float] = (0.15, 0.18, 0.22),
    ) -> None:
        pts = ((x, y), (x + w, y), (x + w, y + h), (x, y + h))
        self.polylines.append(
            ScenePolyline(
                pts, layer=layer, style=style, closed=True, width_mm=width_mm, color_rgb=color_rgb
            )
        )

    def add_polyline(
        self,
        points: Sequence[tuple[float, float]],
        *,
        layer: str = "VISIBLE",
        style: str = "solid",
        closed: bool = False,
        width_mm: float = 0.25,
        color_rgb: tuple[float, float, float] = (0.05, 0.08, 0.12),
    ) -> None:
        if len(points) >= 2:
            self.polylines.append(
                ScenePolyline(
                    tuple((float(p[0]), float(p[1])) for p in points),
                    layer=layer,
                    style=style,
                    closed=closed,
                    width_mm=width_mm,
                    color_rgb=color_rgb,
                )
            )

    def add_circle(
        self,
        cx: float,
        cy: float,
        r: float,
        *,
        layer: str = "ANNOTATIONS",
        style: str = "solid",
        width_mm: float = 0.20,
        color_rgb: tuple[float, float, float] = (0.05, 0.08, 0.12),
        filled: bool = False,
    ) -> None:
        self.circles.append(
            SceneCircle(
                cx,
                cy,
                r,
                layer=layer,
                style=style,
                width_mm=width_mm,
                color_rgb=color_rgb,
                filled=filled,
            )
        )

    def add_arc(
        self,
        cx: float,
        cy: float,
        r: float,
        start_deg: float,
        end_deg: float,
        *,
        layer: str = "ANNOTATIONS",
        style: str = "solid",
        width_mm: float = 0.20,
        color_rgb: tuple[float, float, float] = (0.05, 0.08, 0.12),
    ) -> None:
        self.arcs.append(
            SceneArc(
                cx,
                cy,
                r,
                start_deg,
                end_deg,
                layer=layer,
                style=style,
                width_mm=width_mm,
                color_rgb=color_rgb,
            )
        )

    def add_filled_poly(
        self,
        points: Sequence[tuple[float, float]],
        *,
        layer: str = "ANNOTATIONS",
        color_rgb: tuple[float, float, float] = (0.05, 0.08, 0.12),
    ) -> None:
        if len(points) >= 3:
            self.filled_polys.append(
                SceneFilledPoly(
                    tuple((float(p[0]), float(p[1])) for p in points),
                    layer=layer,
                    color_rgb=color_rgb,
                )
            )

    def add_text(
        self,
        x: float,
        y: float,
        text: str,
        *,
        layer: str = "ANNOTATIONS",
        size_pt: float = 8.0,
        align: str = "left",
        color_rgb: tuple[float, float, float] = (0.10, 0.12, 0.15),
    ) -> None:
        self.texts.append(
            SceneText(x, y, text, layer=layer, size_pt=size_pt, align=align, color_rgb=color_rgb)
        )


# ---------------------------------------------------------------------------
# Pure-vector engineering glyph and annotation builders (sheet millimeters)
# ---------------------------------------------------------------------------


def _append_arrow_head(
    scene: DrawingScene,
    tip_x: float,
    tip_y: float,
    dir_x: float,
    dir_y: float,
    *,
    length_mm: float = 2.6,
    half_width_mm: float = 0.9,
    layer: str = "ANNOTATIONS",
    color_rgb: tuple[float, float, float] = (0.05, 0.08, 0.12),
) -> None:
    norm = math.hypot(dir_x, dir_y)
    if norm <= 1e-9:
        return
    ux, uy = dir_x / norm, dir_y / norm
    px, py = -uy, ux
    bx = tip_x - ux * length_mm
    by = tip_y - uy * length_mm
    scene.add_filled_poly(
        [
            (tip_x, tip_y),
            (bx + px * half_width_mm, by + py * half_width_mm),
            (bx - px * half_width_mm, by - py * half_width_mm),
        ],
        layer=layer,
        color_rgb=color_rgb,
    )


def append_diameter_glyph(
    scene: DrawingScene,
    cx: float,
    cy: float,
    r: float,
    *,
    layer: str = "ANNOTATIONS",
    width_mm: float = 0.18,
    color_rgb: tuple[float, float, float] = (0.05, 0.08, 0.12),
) -> None:
    """Draw a vector diameter symbol (Ø) centered at (cx, cy)."""
    scene.add_circle(cx, cy, r, layer=layer, width_mm=width_mm, color_rgb=color_rgb)
    ext = r * 1.25
    d = ext * 0.70710678
    scene.add_line(
        cx - d, cy - d, cx + d, cy + d, layer=layer, width_mm=width_mm, color_rgb=color_rgb
    )


def append_material_condition_glyph(
    scene: DrawingScene,
    cx: float,
    cy: float,
    r: float,
    condition: str,
    *,
    layer: str = "ANNOTATIONS",
    width_mm: float = 0.18,
    color_rgb: tuple[float, float, float] = (0.05, 0.08, 0.12),
) -> None:
    """Draw a circled M (MMC) or circled L (LMC) modifier."""
    if condition == "RFS":
        return
    letter = "M" if condition == "MMC" else "L" if condition == "LMC" else condition[:1]
    scene.add_circle(cx, cy, r, layer=layer, width_mm=width_mm, color_rgb=color_rgb)
    size_pt = max(4.0, (r * 1.45) / (25.4 / 72.0))
    scene.add_text(
        cx,
        cy - r * 0.42,
        letter,
        layer=layer,
        size_pt=size_pt,
        align="center",
        color_rgb=color_rgb,
    )


def append_gdt_glyph(
    scene: DrawingScene,
    characteristic: str,
    x: float,
    y: float,
    size: float,
    *,
    layer: str = "ANNOTATIONS",
    width_mm: float = 0.22,
    color_rgb: tuple[float, float, float] = (0.05, 0.08, 0.12),
) -> None:
    """Draw one of the 14 ASME/ISO GD&T characteristic symbols inside (x, y, size)."""
    cx = x + 0.5 * size
    cy = y + 0.5 * size
    pad = size * 0.18
    x0, y0 = x + pad, y + pad
    x1, y1 = x + size - pad, y + size - pad
    w = x1 - x0
    h = y1 - y0
    kw = {"layer": layer, "width_mm": width_mm, "color_rgb": color_rgb}

    if characteristic == "flatness":
        skew = w * 0.28
        scene.add_polyline(
            [
                (x0, y0 + h * 0.22),
                (x1 - skew, y0 + h * 0.22),
                (x1, y1 - h * 0.22),
                (x0 + skew, y1 - h * 0.22),
            ],
            closed=True,
            **kw,
        )
    elif characteristic == "straightness":
        scene.add_line(x0, cy, x1, cy, **kw)
    elif characteristic == "circularity":
        scene.add_circle(cx, cy, min(w, h) * 0.44, **kw)
    elif characteristic == "cylindricity":
        r = min(w, h) * 0.30
        scene.add_circle(cx, cy, r, **kw)
        dx = w * 0.18
        scene.add_line(x0, y0 + h * 0.10, x0 + dx + w * 0.16, y1 - h * 0.10, **kw)
        scene.add_line(x1 - dx - w * 0.16, y0 + h * 0.10, x1, y1 - h * 0.10, **kw)
    elif characteristic == "profile_line":
        scene.add_arc(cx, y0 + h * 0.22, w * 0.46, 0.0, 180.0, **kw)
    elif characteristic == "profile_surface":
        r = w * 0.46
        by = y0 + h * 0.22
        scene.add_arc(cx, by, r, 0.0, 180.0, **kw)
        scene.add_line(cx - r, by, cx + r, by, **kw)
    elif characteristic == "perpendicularity":
        scene.add_line(x0, y0 + h * 0.12, x1, y0 + h * 0.12, **kw)
        scene.add_line(cx, y0 + h * 0.12, cx, y1 - h * 0.08, **kw)
    elif characteristic == "angularity":
        scene.add_line(x0, y0 + h * 0.15, x1, y0 + h * 0.15, **kw)
        scene.add_line(x0, y0 + h * 0.15, x1 - w * 0.12, y1 - h * 0.12, **kw)
    elif characteristic == "parallelism":
        scene.add_line(x0 + w * 0.08, y0 + h * 0.10, x0 + w * 0.48, y1 - h * 0.10, **kw)
        scene.add_line(x0 + w * 0.48, y0 + h * 0.10, x1 - w * 0.08, y1 - h * 0.10, **kw)
    elif characteristic == "position":
        r = min(w, h) * 0.30
        scene.add_circle(cx, cy, r, **kw)
        scene.add_line(x0, cy, x1, cy, **kw)
        scene.add_line(cx, y0, cx, y1, **kw)
    elif characteristic == "concentricity":
        scene.add_circle(cx, cy, min(w, h) * 0.44, **kw)
        scene.add_circle(cx, cy, min(w, h) * 0.22, **kw)
    elif characteristic == "symmetry":
        scene.add_line(x0, cy, x1, cy, **kw)
        scene.add_line(x0 + w * 0.16, cy + h * 0.24, x1 - w * 0.16, cy + h * 0.24, **kw)
        scene.add_line(x0 + w * 0.16, cy - h * 0.24, x1 - w * 0.16, cy - h * 0.24, **kw)
    elif characteristic == "circular_runout":
        scene.add_line(x0 + w * 0.14, y0 + h * 0.10, x1 - w * 0.10, y1 - h * 0.10, **kw)
        _append_arrow_head(
            scene,
            x1 - w * 0.10,
            y1 - h * 0.10,
            (x1 - w * 0.10) - (x0 + w * 0.14),
            (y1 - h * 0.10) - (y0 + h * 0.10),
            length_mm=size * 0.24,
            half_width_mm=size * 0.08,
            layer=layer,
            color_rgb=color_rgb,
        )
    elif characteristic == "total_runout":
        bx0, by0 = x0 + w * 0.04, y0 + h * 0.12
        bx1, by1 = x0 + w * 0.44, y0 + h * 0.12
        tx0, ty0 = x0 + w * 0.46, y1 - h * 0.12
        tx1, ty1 = x1 - w * 0.04, y1 - h * 0.12
        scene.add_line(bx0, by0, bx1, by1, **kw)
        scene.add_line(bx0, by0, tx0, ty0, **kw)
        scene.add_line(bx1, by1, tx1, ty1, **kw)
        _append_arrow_head(
            scene,
            tx0,
            ty0,
            tx0 - bx0,
            ty0 - by0,
            length_mm=size * 0.22,
            half_width_mm=size * 0.075,
            layer=layer,
            color_rgb=color_rgb,
        )
        _append_arrow_head(
            scene,
            tx1,
            ty1,
            tx1 - bx1,
            ty1 - by1,
            length_mm=size * 0.22,
            half_width_mm=size * 0.075,
            layer=layer,
            color_rgb=color_rgb,
        )
    else:
        raise ValueError(f"Unsupported GD&T characteristic: {characteristic!r}")


def append_datum_feature_symbol(
    scene: DrawingScene,
    target_x: float,
    target_y: float,
    label: str,
    *,
    stem_length_mm: float = 5.0,
    box_size_mm: float = 6.0,
    layer: str = "ANNOTATIONS",
    color_rgb: tuple[float, float, float] = (0.05, 0.08, 0.12),
) -> None:
    """Draw a datum feature triangle + stem + boxed uppercase datum letter."""
    tri_h = 2.6
    tri_hw = 1.6
    scene.add_filled_poly(
        [
            (target_x, target_y),
            (target_x - tri_hw, target_y + tri_h),
            (target_x + tri_hw, target_y + tri_h),
        ],
        layer=layer,
        color_rgb=color_rgb,
    )
    stem_top = target_y + tri_h + stem_length_mm
    scene.add_line(
        target_x,
        target_y + tri_h,
        target_x,
        stem_top,
        layer=layer,
        width_mm=0.20,
        color_rgb=color_rgb,
    )
    bx = target_x - 0.5 * box_size_mm
    scene.add_rect(
        bx, stem_top, box_size_mm, box_size_mm, layer=layer, width_mm=0.22, color_rgb=color_rgb
    )
    scene.add_text(
        target_x,
        stem_top + box_size_mm * 0.30,
        label,
        layer=layer,
        size_pt=8.0,
        align="center",
        color_rgb=color_rgb,
    )


def append_gdt_fcf(
    scene: DrawingScene,
    *,
    characteristic: str,
    tolerance_mm: float,
    target_x_mm: float,
    target_y_mm: float,
    x_mm: float,
    y_mm: float,
    diameter_zone: bool = False,
    material_condition: str = "RFS",
    datums: Sequence[str] = (),
    datum_modifiers: Sequence[str] = (),
    datum_feature_label: str | None = None,
    layer: str = "ANNOTATIONS",
) -> None:
    """Draw a full GD&T feature control frame with leader arrow and optional datum box."""
    cell_h = 7.0
    color = (0.05, 0.08, 0.12)
    cur_x = x_mm

    # Box 1: characteristic symbol
    scene.add_rect(cur_x, y_mm, cell_h, cell_h, layer=layer, width_mm=0.22, color_rgb=color)
    append_gdt_glyph(scene, characteristic, cur_x, y_mm, cell_h, layer=layer, color_rgb=color)
    cur_x += cell_h

    # Box 2: tolerance value (+ optional Ø and MMC/LMC)
    tol_str = f"{tolerance_mm:g}"
    tol_w = max(11.0, len(tol_str) * 2.2 + 4.0)
    if diameter_zone:
        tol_w += 4.2
    if material_condition != "RFS":
        tol_w += 4.6
    scene.add_rect(cur_x, y_mm, tol_w, cell_h, layer=layer, width_mm=0.22, color_rgb=color)
    tx = cur_x + 1.8
    if diameter_zone:
        append_diameter_glyph(
            scene, tx + 1.4, y_mm + 0.5 * cell_h, 1.35, layer=layer, color_rgb=color
        )
        tx += 4.0
    scene.add_text(tx, y_mm + 2.2, tol_str, layer=layer, size_pt=7.5, color_rgb=color)
    if material_condition != "RFS":
        append_material_condition_glyph(
            scene,
            cur_x + tol_w - 2.6,
            y_mm + 0.5 * cell_h,
            1.7,
            material_condition,
            layer=layer,
            color_rgb=color,
        )
    cur_x += tol_w

    # Boxes 3..N: datum references
    for idx, datum in enumerate(datums):
        mod = datum_modifiers[idx] if idx < len(datum_modifiers) else "RFS"
        dw = 6.5 if mod == "RFS" else 10.5
        scene.add_rect(cur_x, y_mm, dw, cell_h, layer=layer, width_mm=0.22, color_rgb=color)
        if mod == "RFS":
            scene.add_text(
                cur_x + 0.5 * dw,
                y_mm + 2.2,
                datum,
                layer=layer,
                size_pt=7.5,
                align="center",
                color_rgb=color,
            )
        else:
            scene.add_text(
                cur_x + 2.6,
                y_mm + 2.2,
                datum,
                layer=layer,
                size_pt=7.5,
                align="center",
                color_rgb=color,
            )
            append_material_condition_glyph(
                scene,
                cur_x + dw - 2.6,
                y_mm + 0.5 * cell_h,
                1.65,
                mod,
                layer=layer,
                color_rgb=color,
            )
        cur_x += dw

    # Leader from nearest horizontal anchor on FCF to target
    anchor_x = x_mm if target_x_mm <= x_mm + 0.5 * (cur_x - x_mm) else cur_x
    anchor_y = y_mm + 0.5 * cell_h
    dx = target_x_mm - anchor_x
    dy = target_y_mm - anchor_y
    if math.hypot(dx, dy) > 0.5:
        scene.add_line(
            anchor_x,
            anchor_y,
            target_x_mm,
            target_y_mm,
            layer=layer,
            width_mm=0.18,
            color_rgb=color,
        )
        _append_arrow_head(
            scene,
            target_x_mm,
            target_y_mm,
            dx,
            dy,
            length_mm=2.5,
            half_width_mm=0.85,
            layer=layer,
            color_rgb=color,
        )

    if datum_feature_label:
        append_datum_feature_symbol(
            scene,
            target_x_mm,
            target_y_mm,
            datum_feature_label,
            layer=layer,
            color_rgb=color,
        )


def _append_lay_glyph(
    scene: DrawingScene,
    lay: str,
    cx: float,
    cy: float,
    size: float,
    *,
    layer: str = "ANNOTATIONS",
    color_rgb: tuple[float, float, float] = (0.05, 0.08, 0.12),
) -> None:
    hs = size * 0.5
    kw = {"layer": layer, "width_mm": 0.16, "color_rgb": color_rgb}
    if lay == "=":
        scene.add_line(cx - hs, cy - hs * 0.45, cx + hs, cy - hs * 0.45, **kw)
        scene.add_line(cx - hs, cy + hs * 0.45, cx + hs, cy + hs * 0.45, **kw)
    elif lay == "perp":
        scene.add_line(cx - hs, cy - hs * 0.6, cx + hs, cy - hs * 0.6, **kw)
        scene.add_line(cx, cy - hs * 0.6, cx, cy + hs * 0.7, **kw)
    elif lay == "X":
        scene.add_line(cx - hs, cy - hs * 0.7, cx + hs, cy + hs * 0.7, **kw)
        scene.add_line(cx - hs, cy + hs * 0.7, cx + hs, cy - hs * 0.7, **kw)
    elif lay == "C":
        scene.add_circle(cx, cy, hs * 0.75, **kw)
    elif lay in ("M", "R", "P"):
        scene.add_text(
            cx, cy - hs * 0.5, lay, layer=layer, size_pt=5.5, align="center", color_rgb=color_rgb
        )


def append_surface_finish_symbol(
    scene: DrawingScene,
    *,
    x_mm: float,
    y_mm: float,
    symbol_type: str,
    parameter: str,
    value_um: float,
    upper_value_um: float | None = None,
    process_note: str | None = None,
    lay: str | None = None,
    leader_target_mm: Sequence[float] | None = None,
    layer: str = "ANNOTATIONS",
) -> None:
    """Draw an ISO 1302 surface finish tick symbol with optional lay, note, and leader."""
    color = (0.05, 0.08, 0.12)
    h1 = 4.2
    h2 = 8.4
    cos60 = 0.5
    sin60 = math.sqrt(3.0) * 0.5

    lx = x_mm - h1 * cos60
    ly = y_mm + h1 * sin60
    rx = x_mm + h2 * cos60
    ry = y_mm + h2 * sin60

    scene.add_line(x_mm, y_mm, lx, ly, layer=layer, width_mm=0.22, color_rgb=color)
    scene.add_line(x_mm, y_mm, rx, ry, layer=layer, width_mm=0.22, color_rgb=color)

    if symbol_type == "material_removal_required":
        # Close top of short left leg horizontally across to right leg
        rx_mid = x_mm + h1 * cos60
        ry_mid = y_mm + h1 * sin60
        scene.add_line(lx, ly, rx_mid, ry_mid, layer=layer, width_mm=0.22, color_rgb=color)
    elif symbol_type == "material_removal_prohibited":
        # Circle tangent inside the 60 deg V apex
        r = h1 * 0.42
        scene.add_circle(x_mm, y_mm + r / cos60, r, layer=layer, width_mm=0.20, color_rgb=color)

    val_label = (
        f"{parameter} {value_um:g}-{upper_value_um:g} um"
        if upper_value_um is not None
        else f"{parameter} {value_um:g} um"
    )
    shelf_w = max(14.0, len(val_label) * 1.65 + 2.0)
    if process_note:
        shelf_w = max(shelf_w, len(process_note) * 1.65 + 2.0)
    scene.add_line(rx, ry, rx + shelf_w, ry, layer=layer, width_mm=0.22, color_rgb=color)
    scene.add_text(rx + 1.0, ry - 3.2, val_label, layer=layer, size_pt=6.5, color_rgb=color)
    if process_note:
        scene.add_text(rx + 1.0, ry + 1.2, process_note, layer=layer, size_pt=6.0, color_rgb=color)
    if lay:
        _append_lay_glyph(scene, lay, x_mm + 4.8, y_mm + 1.6, 2.6, layer=layer, color_rgb=color)

    if leader_target_mm is not None and len(leader_target_mm) == 2:
        tx, ty = float(leader_target_mm[0]), float(leader_target_mm[1])
        dx, dy = tx - x_mm, ty - y_mm
        if math.hypot(dx, dy) > 0.5:
            scene.add_line(x_mm, y_mm, tx, ty, layer=layer, width_mm=0.18, color_rgb=color)
            _append_arrow_head(
                scene,
                tx,
                ty,
                dx,
                dy,
                length_mm=2.4,
                half_width_mm=0.8,
                layer=layer,
                color_rgb=color,
            )


def append_section_cut_line(
    scene: DrawingScene,
    p0: tuple[float, float],
    p1: tuple[float, float],
    arrow_dir: tuple[float, float],
    short_label: str,
    *,
    layer: str = "SECTION_LINES",
) -> None:
    """Draw a PHANTOM cutting-plane line with thick ends, viewing arrows, and labels."""
    color = (0.75, 0.12, 0.12)
    scene.add_line(
        p0[0], p0[1], p1[0], p1[1], layer=layer, style="phantom", width_mm=0.35, color_rgb=color
    )

    ldx, ldy = p1[0] - p0[0], p1[1] - p0[1]
    llen = math.hypot(ldx, ldy)
    if llen <= 1e-6:
        return
    ux, uy = ldx / llen, ldy / llen
    bar_len = 4.5
    # Thick end bars along cut line
    scene.add_line(
        p0[0],
        p0[1],
        p0[0] + ux * bar_len,
        p0[1] + uy * bar_len,
        layer=layer,
        style="solid",
        width_mm=0.65,
        color_rgb=color,
    )
    scene.add_line(
        p1[0],
        p1[1],
        p1[0] - ux * bar_len,
        p1[1] - uy * bar_len,
        layer=layer,
        style="solid",
        width_mm=0.65,
        color_rgb=color,
    )

    adx, ady = arrow_dir
    alen = math.hypot(adx, ady)
    if alen <= 1e-6:
        adx, ady = -uy, ux
        alen = 1.0
    ax, ay = adx / alen, ady / alen
    arrow_len = 7.0
    for pt in (p0, p1):
        tip_x = pt[0] + ax * arrow_len
        tip_y = pt[1] + ay * arrow_len
        scene.add_line(
            pt[0], pt[1], tip_x, tip_y, layer=layer, style="solid", width_mm=0.35, color_rgb=color
        )
        _append_arrow_head(
            scene,
            tip_x,
            tip_y,
            ax,
            ay,
            length_mm=3.0,
            half_width_mm=1.0,
            layer=layer,
            color_rgb=color,
        )
        scene.add_text(
            tip_x + ax * 3.0,
            tip_y + ay * 3.0 - 1.2,
            short_label,
            layer=layer,
            size_pt=8.5,
            align="center",
            color_rgb=color,
        )


def append_detail_callout(
    scene: DrawingScene,
    cx: float,
    cy: float,
    radius_mm: float,
    label: str,
    *,
    layer: str = "DETAIL_BORDER",
) -> None:
    """Draw a PHANTOM detail callout circle and identifying label on the parent view."""
    color = (0.10, 0.25, 0.72)
    scene.add_circle(
        cx, cy, radius_mm, layer=layer, style="phantom", width_mm=0.32, color_rgb=color
    )
    off = (radius_mm + 3.2) * 0.70710678
    scene.add_text(
        cx + off, cy + off, label, layer=layer, size_pt=8.5, align="center", color_rgb=color
    )


def append_center_mark(
    scene: DrawingScene,
    cx: float,
    cy: float,
    radius_mm: float,
    *,
    extension_mm: float = 2.0,
    cross_size_mm: float = 2.5,
    gap_mm: float = 1.0,
    layer: str = "CENTERLINES",
) -> None:
    """Draw an ISO/ASME center mark with inner crosshair, gap, and extension ticks."""
    color = (0.75, 0.12, 0.12)
    outer = max(radius_mm + extension_mm, cross_size_mm + 0.5)
    if radius_mm <= cross_size_mm + gap_mm:
        scene.add_line(
            cx - outer,
            cy,
            cx + outer,
            cy,
            layer=layer,
            style="solid",
            width_mm=0.18,
            color_rgb=color,
        )
        scene.add_line(
            cx,
            cy - outer,
            cx,
            cy + outer,
            layer=layer,
            style="solid",
            width_mm=0.18,
            color_rgb=color,
        )
        return
    # Inner crosshair
    scene.add_line(
        cx - cross_size_mm,
        cy,
        cx + cross_size_mm,
        cy,
        layer=layer,
        style="solid",
        width_mm=0.18,
        color_rgb=color,
    )
    scene.add_line(
        cx,
        cy - cross_size_mm,
        cx,
        cy + cross_size_mm,
        layer=layer,
        style="solid",
        width_mm=0.18,
        color_rgb=color,
    )
    # 4 outer rays past gap
    inner = cross_size_mm + gap_mm
    scene.add_line(
        cx + inner, cy, cx + outer, cy, layer=layer, style="center", width_mm=0.18, color_rgb=color
    )
    scene.add_line(
        cx - outer, cy, cx - inner, cy, layer=layer, style="center", width_mm=0.18, color_rgb=color
    )
    scene.add_line(
        cx, cy + inner, cx, cy + outer, layer=layer, style="center", width_mm=0.18, color_rgb=color
    )
    scene.add_line(
        cx, cy - outer, cx, cy - inner, layer=layer, style="center", width_mm=0.18, color_rgb=color
    )


def append_center_line(
    scene: DrawingScene,
    start_mm: Sequence[float],
    end_mm: Sequence[float],
    *,
    layer: str = "CENTERLINES",
) -> None:
    """Draw a dash-dot centerline segment."""
    color = (0.75, 0.12, 0.12)
    scene.add_line(
        float(start_mm[0]),
        float(start_mm[1]),
        float(end_mm[0]),
        float(end_mm[1]),
        layer=layer,
        style="center",
        width_mm=0.20,
        color_rgb=color,
    )


# ---------------------------------------------------------------------------
# PDF 1.4, SVG 1.1, and DXF R12 (AC1009) renderers
# ---------------------------------------------------------------------------


def _strip_control_chars(text: str) -> str:
    """Replace ASCII control chars (0x00-0x1F, 0x7F) with spaces."""
    return "".join(" " if (ord(ch) < 32 or ord(ch) == 127) else ch for ch in str(text))


def _normalize_ascii_text(text: str) -> str:
    cleaned = _strip_control_chars(text)
    normalized = (
        cleaned.replace("\u00b5m", "um")
        .replace("\u03bcm", "um")
        .replace("\u00b5", "um")
        .replace("\u03bc", "um")
        .replace("\u00b0", " deg")
        .replace("\u00b1", "+/-")
        .replace("\u00f8", "DIA ")
        .replace("\u00d8", "DIA ")
    )
    return normalized.encode("ascii", errors="replace").decode("ascii")


def pdf_escape(text: str) -> str:
    """Normalize Unicode engineering glyphs to strictly ASCII WinAnsi PDF string text."""
    ascii_text = _normalize_ascii_text(text)
    return ascii_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _sanitize_dxf_text(text: str) -> str:
    return _normalize_ascii_text(text)


def _pdf_arc_ops(cx: float, cy: float, r: float, start_deg: float, end_deg: float) -> list[str]:
    sweep = end_deg - start_deg
    if abs(sweep) <= 1e-6 or r <= 1e-6:
        return []
    n_seg = max(1, math.ceil(abs(sweep) / 90.0))
    delta = math.radians(sweep / n_seg)
    alpha = (4.0 / 3.0) * math.tan(0.25 * delta)
    a0 = math.radians(start_deg)
    ops: list[str] = []
    sx = (cx + r * math.cos(a0)) * _MM_TO_PT
    sy = (cy + r * math.sin(a0)) * _MM_TO_PT
    ops.append(f"{sx:.2f} {sy:.2f} m")
    for i in range(n_seg):
        t0 = a0 + i * delta
        t1 = t0 + delta
        c0, s0 = math.cos(t0), math.sin(t0)
        c1, s1 = math.cos(t1), math.sin(t1)
        p1x = (cx + r * (c0 - alpha * s0)) * _MM_TO_PT
        p1y = (cy + r * (s0 + alpha * c0)) * _MM_TO_PT
        p2x = (cx + r * (c1 + alpha * s1)) * _MM_TO_PT
        p2y = (cy + r * (s1 - alpha * c1)) * _MM_TO_PT
        ex = (cx + r * c1) * _MM_TO_PT
        ey = (cy + r * s1) * _MM_TO_PT
        ops.append(f"{p1x:.2f} {p1y:.2f} {p2x:.2f} {p2y:.2f} {ex:.2f} {ey:.2f} c")
    return ops


def _pdf_circle_ops(cx: float, cy: float, r: float) -> list[str]:
    k = _BEZIER_K * r
    x0 = cx * _MM_TO_PT
    y0 = cy * _MM_TO_PT
    rpt = r * _MM_TO_PT
    kpt = k * _MM_TO_PT
    return [
        f"{x0 + rpt:.2f} {y0:.2f} m",
        f"{x0 + rpt:.2f} {y0 + kpt:.2f} {x0 + kpt:.2f} {y0 + rpt:.2f} {x0:.2f} {y0 + rpt:.2f} c",
        f"{x0 - kpt:.2f} {y0 + rpt:.2f} {x0 - rpt:.2f} {y0 + kpt:.2f} {x0 - rpt:.2f} {y0:.2f} c",
        f"{x0 - rpt:.2f} {y0 - kpt:.2f} {x0 - kpt:.2f} {y0 - rpt:.2f} {x0:.2f} {y0 - rpt:.2f} c",
        f"{x0 + kpt:.2f} {y0 - rpt:.2f} {x0 + rpt:.2f} {y0 - kpt:.2f} {x0 + rpt:.2f} {y0:.2f} c",
    ]


def _validate_color_rgb(color: tuple[float, float, float], label: str) -> None:
    if len(color) != 3:
        raise ValueError(f"{label} must have 3 channels.")
    for idx, ch in enumerate(color):
        _require_finite_scalar(ch, f"{label}[{idx}]")


def _validate_scene_finite(scene: DrawingScene) -> None:
    w = _require_finite_scalar(scene.width_mm, "scene.width_mm")
    h = _require_finite_scalar(scene.height_mm, "scene.height_mm")
    if w <= 0.0 or h <= 0.0:
        raise ValueError(f"scene dimensions must be positive (got {w} x {h}).")
    for ln in scene.lines:
        _validate_pt(ln.x1, ln.y1, "line.p1")
        _validate_pt(ln.x2, ln.y2, "line.p2")
        _require_finite_scalar(ln.width_mm, "line.width_mm")
        _validate_color_rgb(ln.color_rgb, "line.color_rgb")
    for poly in scene.polylines:
        for pt in poly.points:
            _validate_pt(pt[0], pt[1], "polyline.pt")
        _require_finite_scalar(poly.width_mm, "polyline.width_mm")
        _validate_color_rgb(poly.color_rgb, "polyline.color_rgb")
    for c in scene.circles:
        _validate_pt(c.cx, c.cy, "circle.center")
        _require_finite_scalar(c.r, "circle.r")
        _require_finite_scalar(c.width_mm, "circle.width_mm")
        _validate_color_rgb(c.color_rgb, "circle.color_rgb")
    for a in scene.arcs:
        _validate_pt(a.cx, a.cy, "arc.center")
        _require_finite_scalar(a.r, "arc.r")
        _require_finite_scalar(a.start_deg, "arc.start_deg")
        _require_finite_scalar(a.end_deg, "arc.end_deg")
        _require_finite_scalar(a.width_mm, "arc.width_mm")
        _validate_color_rgb(a.color_rgb, "arc.color_rgb")
    for fp in scene.filled_polys:
        for pt in fp.points:
            _validate_pt(pt[0], pt[1], "filled_poly.pt")
        _validate_color_rgb(fp.color_rgb, "filled_poly.color_rgb")
    for txt in scene.texts:
        _validate_pt(txt.x, txt.y, "text.pos")
        size_pt = _require_finite_scalar(txt.size_pt, "text.size_pt")
        if size_pt <= 0.0:
            raise ValueError(f"text.size_pt must be positive (got {size_pt}).")
        _validate_color_rgb(txt.color_rgb, "text.color_rgb")


def build_pdf_bytes(scene: DrawingScene) -> bytes:
    """Render a DrawingScene into a 5-object vector PDF 1.4 document."""
    _validate_scene_finite(scene)
    w_pt = scene.width_mm * _MM_TO_PT
    h_pt = scene.height_mm * _MM_TO_PT
    ops: list[str] = []

    def _set_stroke(color: tuple[float, float, float], width_mm: float, style: str) -> None:
        dash = _PDF_DASH.get(style, "[] 0 d")
        w_line = max(0.15, width_mm * _MM_TO_PT)
        ops.append(f"{color[0]:.2f} {color[1]:.2f} {color[2]:.2f} RG {w_line:.2f} w {dash}")

    for ln in scene.lines:
        if math.hypot(ln.x2 - ln.x1, ln.y2 - ln.y1) <= 1e-6:
            continue
        _set_stroke(ln.color_rgb, ln.width_mm, ln.style)
        ops.append(f"{ln.x1 * _MM_TO_PT:.2f} {ln.y1 * _MM_TO_PT:.2f} m")
        ops.append(f"{ln.x2 * _MM_TO_PT:.2f} {ln.y2 * _MM_TO_PT:.2f} l")
        ops.append("S")

    for poly in scene.polylines:
        if len(poly.points) < 2:
            continue
        _set_stroke(poly.color_rgb, poly.width_mm, poly.style)
        ops.append(f"{poly.points[0][0] * _MM_TO_PT:.2f} {poly.points[0][1] * _MM_TO_PT:.2f} m")
        for px, py in poly.points[1:]:
            ops.append(f"{px * _MM_TO_PT:.2f} {py * _MM_TO_PT:.2f} l")
        ops.append("h S" if poly.closed else "S")

    for c in scene.circles:
        if c.r <= 1e-6:
            continue
        if c.filled:
            ops.append(f"{c.color_rgb[0]:.2f} {c.color_rgb[1]:.2f} {c.color_rgb[2]:.2f} rg")
            ops.extend(_pdf_circle_ops(c.cx, c.cy, c.r))
            ops.append("f")
        else:
            _set_stroke(c.color_rgb, c.width_mm, c.style)
            ops.extend(_pdf_circle_ops(c.cx, c.cy, c.r))
            ops.append("S")

    for a in scene.arcs:
        arc_ops = _pdf_arc_ops(a.cx, a.cy, a.r, a.start_deg, a.end_deg)
        if not arc_ops:
            continue
        _set_stroke(a.color_rgb, a.width_mm, a.style)
        ops.extend(arc_ops)
        ops.append("S")

    for fp in scene.filled_polys:
        if len(fp.points) < 3:
            continue
        ops.append(f"{fp.color_rgb[0]:.2f} {fp.color_rgb[1]:.2f} {fp.color_rgb[2]:.2f} rg")
        ops.append(f"{fp.points[0][0] * _MM_TO_PT:.2f} {fp.points[0][1] * _MM_TO_PT:.2f} m")
        for px, py in fp.points[1:]:
            ops.append(f"{px * _MM_TO_PT:.2f} {py * _MM_TO_PT:.2f} l")
        ops.append("h f")

    if scene.texts:
        ops.append("[] 0 d")
        for txt in scene.texts:
            raw_ascii = _normalize_ascii_text(txt.text)
            esc = raw_ascii.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            tx_pt = txt.x * _MM_TO_PT
            if txt.align == "center":
                tx_pt -= 0.28 * txt.size_pt * len(raw_ascii)
            ty_pt = txt.y * _MM_TO_PT
            ops.append(f"{txt.color_rgb[0]:.2f} {txt.color_rgb[1]:.2f} {txt.color_rgb[2]:.2f} rg")
            ops.append(f"BT /F1 {txt.size_pt:.1f} Tf {tx_pt:.2f} {ty_pt:.2f} Td ({esc}) Tj ET")

    stream = "\n".join(ops).encode("ascii", errors="replace")
    objects: list[bytes] = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        (
            f"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 {w_pt:.2f} {h_pt:.2f}] "
            "/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n"
        ).encode("ascii"),
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"5 0 obj << /Length {len(stream)} >> stream\n".encode("ascii")
        + stream
        + b"\nendstream endobj\n",
    ]

    buf = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)

    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(buf)


def _svg_hex(rgb: tuple[float, float, float]) -> str:
    r = max(0, min(255, round(rgb[0] * 255.0)))
    g = max(0, min(255, round(rgb[1] * 255.0)))
    b = max(0, min(255, round(rgb[2] * 255.0)))
    return f"#{r:02x}{g:02x}{b:02x}"


def build_svg_text(scene: DrawingScene) -> str:
    """Render a DrawingScene into SVG 1.1 in millimeter coordinates."""
    _validate_scene_finite(scene)
    h = scene.height_mm
    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{scene.width_mm}mm" '
        f'height="{h}mm" viewBox="0 0 {scene.width_mm:.2f} {h:.2f}">',
        f'<rect x="0" y="0" width="{scene.width_mm:.2f}" height="{h:.2f}" fill="#ffffff"/>',
    ]

    def flip_y(y_mm: float) -> float:
        return h - y_mm

    def dash_attr(style: str) -> str:
        val = _SVG_DASH.get(style)
        return f' stroke-dasharray="{val}"' if val else ""

    for ln in scene.lines:
        if math.hypot(ln.x2 - ln.x1, ln.y2 - ln.y1) <= 1e-6:
            continue
        parts.append(
            f'<line x1="{ln.x1:.2f}" y1="{flip_y(ln.y1):.2f}" '
            f'x2="{ln.x2:.2f}" y2="{flip_y(ln.y2):.2f}" '
            f'stroke="{_svg_hex(ln.color_rgb)}" stroke-width="{ln.width_mm:.2f}"'
            f"{dash_attr(ln.style)}/>"
        )

    for poly in scene.polylines:
        if len(poly.points) < 2:
            continue
        pts = " ".join(f"{px:.2f},{flip_y(py):.2f}" for px, py in poly.points)
        tag = "polygon" if poly.closed else "polyline"
        parts.append(
            f'<{tag} points="{pts}" fill="none" stroke="{_svg_hex(poly.color_rgb)}" '
            f'stroke-width="{poly.width_mm:.2f}"{dash_attr(poly.style)}/>'
        )

    for c in scene.circles:
        if c.r <= 1e-6:
            continue
        col = _svg_hex(c.color_rgb)
        if c.filled:
            parts.append(
                f'<circle cx="{c.cx:.2f}" cy="{flip_y(c.cy):.2f}" r="{c.r:.2f}" fill="{col}"/>'
            )
        else:
            parts.append(
                f'<circle cx="{c.cx:.2f}" cy="{flip_y(c.cy):.2f}" r="{c.r:.2f}" fill="none" '
                f'stroke="{col}" stroke-width="{c.width_mm:.2f}"{dash_attr(c.style)}/>'
            )

    for a in scene.arcs:
        sweep = a.end_deg - a.start_deg
        if a.r <= 1e-6 or abs(sweep) <= 1e-6:
            continue
        if abs(sweep) >= 359.99:
            parts.append(
                f'<circle cx="{a.cx:.2f}" cy="{flip_y(a.cy):.2f}" r="{a.r:.2f}" fill="none" '
                f'stroke="{_svg_hex(a.color_rgb)}" stroke-width="{a.width_mm:.2f}"'
                f"{dash_attr(a.style)}/>"
            )
            continue
        a0 = math.radians(a.start_deg)
        a1 = math.radians(a.end_deg)
        sx = a.cx + a.r * math.cos(a0)
        sy = flip_y(a.cy + a.r * math.sin(a0))
        ex = a.cx + a.r * math.cos(a1)
        ey = flip_y(a.cy + a.r * math.sin(a1))
        large = 1 if abs(sweep) > 180.0 else 0
        # Y axis is flipped in SVG, so CCW in math space is sweep-flag=0
        sweep_flag = 0 if sweep > 0 else 1
        parts.append(
            f'<path d="M {sx:.2f} {sy:.2f} A {a.r:.2f} {a.r:.2f} 0 {large} {sweep_flag} '
            f'{ex:.2f} {ey:.2f}" fill="none" stroke="{_svg_hex(a.color_rgb)}" '
            f'stroke-width="{a.width_mm:.2f}"{dash_attr(a.style)}/>'
        )

    for fp in scene.filled_polys:
        if len(fp.points) < 3:
            continue
        pts = " ".join(f"{px:.2f},{flip_y(py):.2f}" for px, py in fp.points)
        parts.append(f'<polygon points="{pts}" fill="{_svg_hex(fp.color_rgb)}" stroke="none"/>')

    for txt in scene.texts:
        size_mm = txt.size_pt * (25.4 / 72.0)
        anchor = ' text-anchor="middle"' if txt.align == "center" else ""
        clean_svg = _strip_control_chars(txt.text)
        parts.append(
            f'<text x="{txt.x:.2f}" y="{flip_y(txt.y):.2f}" '
            f'font-family="Helvetica,Arial,sans-serif" font-size="{size_mm:.2f}"{anchor} '
            f'fill="{_svg_hex(txt.color_rgb)}">{html.escape(clean_svg)}</text>'
        )

    parts.append("</svg>\n")
    return "\n".join(parts)


def build_dxf_text(scene: DrawingScene) -> str:
    """Render a DrawingScene into pure-stdlib DXF R12 (AC1009, mm units).

    Strictly emits R12-compatible entities only: LINE, POLYLINE/VERTEX/SEQEND,
    CIRCLE, ARC, SOLID, and single-line ASCII TEXT.
    """
    _validate_scene_finite(scene)
    lines: list[str] = [
        "0",
        "SECTION",
        "2",
        "HEADER",
        "9",
        "$ACADVER",
        "1",
        "AC1009",
        "9",
        "$INSUNITS",
        "70",
        "4",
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
        "4",
        # CONTINUOUS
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
        # DASHED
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
        # CENTER
        "0",
        "LTYPE",
        "2",
        "CENTER",
        "70",
        "0",
        "3",
        "Center ____ _ ____ _",
        "72",
        "65",
        "73",
        "4",
        "40",
        "16.0",
        "49",
        "10.0",
        "49",
        "-2.0",
        "49",
        "2.0",
        "49",
        "-2.0",
        # PHANTOM
        "0",
        "LTYPE",
        "2",
        "PHANTOM",
        "70",
        "0",
        "3",
        "Phantom _____ _ _ _____",
        "72",
        "65",
        "73",
        "6",
        "40",
        "22.0",
        "49",
        "14.0",
        "49",
        "-2.0",
        "49",
        "2.0",
        "49",
        "-2.0",
        "49",
        "2.0",
        "49",
        "-2.0",
        "0",
        "ENDTAB",
        "0",
        "TABLE",
        "2",
        "LAYER",
        "70",
        str(len(DXF_LAYERS)),
    ]
    for layer_name, aci, lt_name in DXF_LAYERS:
        lines.extend(
            [
                "0",
                "LAYER",
                "2",
                layer_name,
                "70",
                "0",
                "62",
                str(aci),
                "6",
                lt_name,
            ]
        )
    lines.extend(["0", "ENDTAB", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"])

    for ln in scene.lines:
        if math.hypot(ln.x2 - ln.x1, ln.y2 - ln.y1) <= 1e-6:
            continue
        lines.extend(
            [
                "0",
                "LINE",
                "8",
                ln.layer,
                "6",
                _DXF_LTYPE_BY_STYLE.get(ln.style, "CONTINUOUS"),
                "10",
                f"{ln.x1:.4f}",
                "20",
                f"{ln.y1:.4f}",
                "30",
                "0.0",
                "11",
                f"{ln.x2:.4f}",
                "21",
                f"{ln.y2:.4f}",
                "31",
                "0.0",
            ]
        )

    for poly in scene.polylines:
        if len(poly.points) < 2:
            continue
        p0 = poly.points[0]
        if all(math.hypot(px - p0[0], py - p0[1]) <= 1e-6 for px, py in poly.points[1:]):
            continue
        lines.extend(
            [
                "0",
                "POLYLINE",
                "8",
                poly.layer,
                "6",
                _DXF_LTYPE_BY_STYLE.get(poly.style, "CONTINUOUS"),
                "66",
                "1",
                "70",
                "1" if poly.closed else "0",
                "10",
                "0.0",
                "20",
                "0.0",
                "30",
                "0.0",
            ]
        )
        for px, py in poly.points:
            lines.extend(
                [
                    "0",
                    "VERTEX",
                    "8",
                    poly.layer,
                    "10",
                    f"{px:.4f}",
                    "20",
                    f"{py:.4f}",
                    "30",
                    "0.0",
                ]
            )
        lines.extend(["0", "SEQEND", "8", poly.layer])

    for c in scene.circles:
        if c.r <= 1e-6:
            continue
        lines.extend(
            [
                "0",
                "CIRCLE",
                "8",
                c.layer,
                "6",
                _DXF_LTYPE_BY_STYLE.get(c.style, "CONTINUOUS"),
                "10",
                f"{c.cx:.4f}",
                "20",
                f"{c.cy:.4f}",
                "30",
                "0.0",
                "40",
                f"{c.r:.4f}",
            ]
        )

    for a in scene.arcs:
        sweep = a.end_deg - a.start_deg
        if a.r <= 1e-6 or abs(sweep) <= 1e-6:
            continue
        if abs(sweep) >= 359.99:
            lines.extend(
                [
                    "0",
                    "CIRCLE",
                    "8",
                    a.layer,
                    "6",
                    _DXF_LTYPE_BY_STYLE.get(a.style, "CONTINUOUS"),
                    "10",
                    f"{a.cx:.4f}",
                    "20",
                    f"{a.cy:.4f}",
                    "30",
                    "0.0",
                    "40",
                    f"{a.r:.4f}",
                ]
            )
            continue
        start_d = a.start_deg % 360.0
        end_d = a.end_deg % 360.0
        if sweep < 0.0:
            start_d, end_d = end_d, start_d
        lines.extend(
            [
                "0",
                "ARC",
                "8",
                a.layer,
                "6",
                _DXF_LTYPE_BY_STYLE.get(a.style, "CONTINUOUS"),
                "10",
                f"{a.cx:.4f}",
                "20",
                f"{a.cy:.4f}",
                "30",
                "0.0",
                "40",
                f"{a.r:.4f}",
                "50",
                f"{start_d:.4f}",
                "51",
                f"{end_d:.4f}",
            ]
        )

    for fp in scene.filled_polys:
        pts = fp.points
        if len(pts) < 3:
            continue
        p0 = pts[0]
        # Fan triangles with 4th corner duplicating 3rd (R12 SOLID valid, zero bowtie risk)
        for i in range(1, len(pts) - 1):
            p1 = pts[i]
            p2 = pts[i + 1]
            lines.extend(
                [
                    "0",
                    "SOLID",
                    "8",
                    fp.layer,
                    "10",
                    f"{p0[0]:.4f}",
                    "20",
                    f"{p0[1]:.4f}",
                    "30",
                    "0.0",
                    "11",
                    f"{p1[0]:.4f}",
                    "21",
                    f"{p1[1]:.4f}",
                    "31",
                    "0.0",
                    "12",
                    f"{p2[0]:.4f}",
                    "22",
                    f"{p2[1]:.4f}",
                    "32",
                    "0.0",
                    "13",
                    f"{p2[0]:.4f}",
                    "23",
                    f"{p2[1]:.4f}",
                    "33",
                    "0.0",
                ]
            )

    for txt in scene.texts:
        clean = _sanitize_dxf_text(txt.text)
        if not clean:
            continue
        height_mm = max(1.0, txt.size_pt * (25.4 / 72.0))
        lines.extend(
            [
                "0",
                "TEXT",
                "8",
                txt.layer,
                "10",
                f"{txt.x:.4f}",
                "20",
                f"{txt.y:.4f}",
                "30",
                "0.0",
                "40",
                f"{height_mm:.4f}",
                "1",
                clean,
            ]
        )
        if txt.align == "center":
            lines.extend(
                [
                    "72",
                    "1",
                    "11",
                    f"{txt.x:.4f}",
                    "21",
                    f"{txt.y:.4f}",
                    "31",
                    "0.0",
                ]
            )

    lines.extend(["0", "ENDSEC", "0", "EOF", ""])
    return "\n".join(lines)

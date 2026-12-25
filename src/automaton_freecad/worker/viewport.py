"""Pure-stdlib headless shaded orthographic z-buffer PNG renderer for OpenCASCADE shapes.

Works identically on Windows, macOS, and headless Linux CI with zero GUI/Coin3D dependency.
"""

from __future__ import annotations

import array
import math
import struct
import zlib
from pathlib import Path
from typing import Any

import Part
from assembly import _assembly_components, _component_world_shape
from common import require_positive, require_strict_int, resolve_body, resolve_document

# Unit direction vectors pointing FROM origin TO camera.
VIEW_DIRECTIONS: dict[str, tuple[float, float, float]] = {
    "isometric": (1.0, -1.0, 1.0),
    "front": (0.0, -1.0, 0.0),
    "back": (0.0, 1.0, 0.0),
    "top": (0.0, 0.0, 1.0),
    "bottom": (0.0, 0.0, -1.0),
    "left": (-1.0, 0.0, 0.0),
    "right": (1.0, 0.0, 0.0),
}

_BG_RGB = (245, 247, 250)
_BASE_RGB = (130.0, 175.0, 220.0)


def _norm(v: tuple[float, float, float]) -> tuple[float, float, float]:
    mag = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if mag < 1e-12:
        return (0.0, 0.0, 1.0)
    return (v[0] / mag, v[1] / mag, v[2] / mag)


def _cross(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _camera_basis(
    view_dir: tuple[float, float, float],
) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
    forward = _norm(view_dir)
    world_up = (0.0, 1.0, 0.0) if abs(forward[2]) > 0.99 else (0.0, 0.0, 1.0)
    right = _norm(_cross(world_up, forward))
    up = _norm(_cross(forward, right))
    return right, up, forward


def _encode_png(width: int, height: int, rgb: bytearray) -> bytes:
    raw = bytearray((width * 3 + 1) * height)
    row_stride = width * 3
    for y in range(height):
        dst = y * (row_stride + 1)
        src = y * row_stride
        raw[dst] = 0
        raw[dst + 1 : dst + 1 + row_stride] = rgb[src : src + row_stride]

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw), level=6))
        + chunk(b"IEND", b"")
    )


def _assembly_compound_shape(asm: Any) -> Any:
    shapes = []
    for comp in _assembly_components(asm):
        sh = _component_world_shape(comp)
        if sh is not None and not sh.isNull() and float(getattr(sh, "Volume", 0.0)) > 0.0:
            shapes.append(sh)
    if not shapes:
        raise ValueError(f"Assembly '{asm.Name}' has no positive-volume solid shapes to render.")
    return shapes[0] if len(shapes) == 1 else Part.makeCompound(shapes)


def _resolve_render_target(doc: Any, body_name: str | None) -> tuple[str, Any]:
    if body_name:
        obj = doc.getObject(body_name)
        if obj is not None and getattr(obj, "TypeId", "") == "Assembly::AssemblyObject":
            return (str(obj.Name), _assembly_compound_shape(obj))
    else:
        bodies = [o for o in doc.Objects if getattr(o, "TypeId", "") == "PartDesign::Body"]
        if len(bodies) != 1:
            asms = [
                o for o in doc.Objects if getattr(o, "TypeId", "") == "Assembly::AssemblyObject"
            ]
            if len(asms) == 1:
                return (str(asms[0].Name), _assembly_compound_shape(asms[0]))

    body = resolve_body(doc, body_name, create_if_missing=False)
    shape = getattr(body, "Shape", None)
    if shape is None or shape.isNull():
        raise ValueError(f"Body '{body.Name}' has no valid solid shape to render.")
    return (str(body.Name), shape)


def handle_capture_viewport(params: dict[str, Any]) -> dict[str, Any]:
    raw_path = str(params["output_path"]).strip()
    if not raw_path:
        raise ValueError("output_path must not be empty.")
    out_path = Path(raw_path).expanduser().resolve()
    view = str(params.get("view") or "isometric").strip().lower()
    if view not in VIEW_DIRECTIONS:
        supported = ", ".join(sorted(VIEW_DIRECTIONS))
        raise ValueError(f"Unsupported view '{view}'. Expected one of: {supported}.")

    width = require_strict_int(params.get("width", 640), "width")
    height = require_strict_int(params.get("height", 480), "height")
    deflection = require_positive(params.get("deflection", 0.25), "deflection")
    if width < 32 or height < 32 or width > 4096 or height > 4096:
        raise ValueError("width and height must be in [32, 4096].")

    doc = resolve_document(str(params["document_name"]) if params.get("document_name") else None)
    target_name, shape = _resolve_render_target(
        doc,
        str(params["body_name"]) if params.get("body_name") else None,
    )

    verts_raw, facets = shape.tessellate(deflection)
    if not verts_raw or not facets:
        raise RuntimeError(f"'{target_name}' tessellation produced no triangles.")

    right, up, forward = _camera_basis(VIEW_DIRECTIONS[view])
    light = _norm(
        (
            right[0] * 0.4 + up[0] * 0.6 + forward[0] * 0.7,
            right[1] * 0.4 + up[1] * 0.6 + forward[1] * 0.7,
            right[2] * 0.4 + up[2] * 0.6 + forward[2] * 0.7,
        )
    )

    # Project all vertices into camera space (u, v, depth).
    cam_pts: list[tuple[float, float, float]] = []
    u_min = float("inf")
    u_max = float("-inf")
    v_min = float("inf")
    v_max = float("-inf")
    for p in verts_raw:
        pt = (float(p.x), float(p.y), float(p.z))
        u = _dot(pt, right)
        v = _dot(pt, up)
        z = _dot(pt, forward)
        cam_pts.append((u, v, z))
        if u < u_min:
            u_min = u
        if u > u_max:
            u_max = u
        if v < v_min:
            v_min = v
        if v > v_max:
            v_max = v

    span_u = max(u_max - u_min, 1e-6)
    span_v = max(v_max - v_min, 1e-6)
    margin = 0.08
    usable_w = width * (1.0 - 2.0 * margin)
    usable_h = height * (1.0 - 2.0 * margin)
    scale = min(usable_w / span_u, usable_h / span_v)
    cu = 0.5 * (u_min + u_max)
    cv = 0.5 * (v_min + v_max)
    cx = 0.5 * width
    cy = 0.5 * height

    rgb = bytearray(_BG_RGB * (width * height))
    zbuf = array.array("f", [float("-inf")]) * (width * height)

    world_pts = [(float(p.x), float(p.y), float(p.z)) for p in verts_raw]
    rasterized_triangles = 0

    for i0, i1, i2 in facets:
        p0 = world_pts[i0]
        p1 = world_pts[i1]
        p2 = world_pts[i2]
        e1 = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
        e2 = (p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2])
        n = _norm(_cross(e1, e2))
        if _dot(n, forward) < 0.0:
            n = (-n[0], -n[1], -n[2])
        shade = 0.25 + 0.75 * max(0.0, _dot(n, light))
        cr = min(255, int(_BASE_RGB[0] * shade))
        cg = min(255, int(_BASE_RGB[1] * shade))
        cb = min(255, int(_BASE_RGB[2] * shade))

        u0, v0, z0 = cam_pts[i0]
        u1, v1, z1 = cam_pts[i1]
        u2, v2, z2 = cam_pts[i2]

        x0 = cx + (u0 - cu) * scale
        y0 = cy - (v0 - cv) * scale
        x1 = cx + (u1 - cu) * scale
        y1 = cy - (v1 - cv) * scale
        x2 = cx + (u2 - cu) * scale
        y2 = cy - (v2 - cv) * scale

        denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(denom) < 1e-8:
            continue
        inv_d = 1.0 / denom
        tri_hit = False

        min_x = max(0, math.floor(min(x0, x1, x2)))
        max_x = min(width - 1, math.ceil(max(x0, x1, x2)))
        min_y = max(0, math.floor(min(y0, y1, y2)))
        max_y = min(height - 1, math.ceil(max(y0, y1, y2)))

        for py in range(min_y, max_y + 1):
            yf = py + 0.5
            row_off = py * width
            for px in range(min_x, max_x + 1):
                xf = px + 0.5
                w0 = ((y1 - y2) * (xf - x2) + (x2 - x1) * (yf - y2)) * inv_d
                w1 = ((y2 - y0) * (xf - x2) + (x0 - x2) * (yf - y2)) * inv_d
                w2 = 1.0 - w0 - w1
                if w0 >= -1e-4 and w1 >= -1e-4 and w2 >= -1e-4:
                    tri_hit = True
                    depth = w0 * z0 + w1 * z1 + w2 * z2
                    idx = row_off + px
                    if depth > zbuf[idx]:
                        zbuf[idx] = depth
                        p_off = idx * 3
                        rgb[p_off] = cr
                        rgb[p_off + 1] = cg
                        rgb[p_off + 2] = cb
        if tri_hit:
            rasterized_triangles += 1

    if rasterized_triangles == 0:
        raise RuntimeError(f"Viewport render of '{target_name}' produced a blank image.")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    png_bytes = _encode_png(width, height, rgb)
    out_path.write_bytes(png_bytes)

    if not out_path.is_file() or out_path.stat().st_size <= 0:
        raise RuntimeError(f"Viewport render failed to write non-empty PNG: {out_path}")

    return {
        "document_name": str(doc.Name),
        "body_name": target_name,
        "view": view,
        "width": width,
        "height": height,
        "triangle_count": len(facets),
        "output_path": str(out_path),
        "size_bytes": int(out_path.stat().st_size),
    }

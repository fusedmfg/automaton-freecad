"""Optional FreeCAD SheetMetal addon (SheetMetalCmd) detection and backend routing.

Pure stdlib + lazy ``importlib.import_module`` so it runs safely inside FreeCADCmd
(Python <=3.11) and in unit tests without requiring FreeCAD or the external addon.

Adapter contract:
- ``flange`` requires ``SheetMetalCmd.SMMakeWall`` or ``SheetMetalCmd.smMakeWall``.
- ``hem`` requires a dedicated ``SheetMetalCmd.SMMakeHem`` or ``SheetMetalCmd.smMakeHem``
  (never silently aliased to ``SMMakeWall``).
- ``export_flat_pattern_dxf`` requires ``SheetMetalUnfolder.getUnfold`` or
  ``SheetMetalUnfoldCmd.SMUnfoldUnattended``.
- ``jog`` and ``bend_relief`` are native-only and are never advertised as addon hooks.
"""

from __future__ import annotations

import importlib
import math
import os
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

CANDIDATE_MODULES = (
    "SheetMetalCmd",
    "SheetMetalUnfolder",
    "SheetMetalUnfoldCmd",
    "SheetMetalReliefCmd",
    "SheetMetalFoldCmd",
)

NATIVE_OPERATIONS = (
    "base_wall",
    "flange",
    "hem",
    "cutout",
    "jog",
    "bend_relief",
    "multi_flange",
    "export_flat_pattern_dxf",
)

VALID_BACKENDS = ("auto", "native", "sheetmetal_addon")


def _try_import(module_name: str) -> Any | None:
    """Import an optional addon module, returning None only when it is not installed."""
    try:
        return importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        if exc.name == module_name:
            return None
        raise RuntimeError(
            f"Optional addon module '{module_name}' is present but failed to import "
            f"missing dependency '{exc.name}': {exc}"
        ) from exc


def _extract_version_from_package_xml(mod: Any) -> str | None:
    mod_file = getattr(mod, "__file__", None)
    if not mod_file:
        return None
    try:
        base = Path(str(mod_file)).resolve().parent
    except Exception:
        return None
    for candidate in (base / "package.xml", base.parent / "package.xml"):
        if not candidate.is_file():
            continue
        try:
            tree = ET.parse(candidate)
            root = tree.getroot()
            for elem in root.iter():
                tag = elem.tag.split("}", 1)[-1]
                if tag == "version" and elem.text and elem.text.strip():
                    return elem.text.strip()
        except Exception:
            continue
    return None


def _extract_addon_version(loaded: dict[str, Any]) -> str | None:
    for mod in loaded.values():
        raw = getattr(mod, "__version__", None)
        if raw is not None:
            text = str(raw).strip()
            if text:
                return text
    for mod in loaded.values():
        xml_ver = _extract_version_from_package_xml(mod)
        if xml_ver:
            return xml_ver
    return None


def _has_callable(mod: Any | None, *names: str) -> Any | None:
    if mod is None:
        return None
    for name in names:
        attr = getattr(mod, name, None)
        if callable(attr):
            return attr
    return None


def _detect_hooks(loaded: dict[str, Any]) -> dict[str, Any]:
    """Detect callable addon hooks for backend-routable operations only."""
    hooks: dict[str, Any] = {}
    sm_cmd = loaded.get("SheetMetalCmd")
    sm_unfolder = loaded.get("SheetMetalUnfolder")
    sm_unfold_cmd = loaded.get("SheetMetalUnfoldCmd")

    wall_hook = _has_callable(sm_cmd, "SMMakeWall", "smMakeWall")
    if wall_hook is not None:
        hooks["flange"] = wall_hook

    hem_hook = _has_callable(sm_cmd, "SMMakeHem", "smMakeHem")
    if hem_hook is not None:
        hooks["hem"] = hem_hook

    unfold_hook = _has_callable(sm_unfolder, "getUnfold") or _has_callable(
        sm_unfold_cmd, "SMUnfoldUnattended"
    )
    if unfold_hook is not None:
        hooks["export_flat_pattern_dxf"] = unfold_hook

    return hooks


def probe_sheetmetal_addon() -> dict[str, Any]:
    """Probe optional FreeCAD SheetMetal addon modules, version, and callable hooks."""
    loaded: dict[str, Any] = {}
    for name in CANDIDATE_MODULES:
        mod = _try_import(name)
        if mod is not None:
            loaded[name] = mod

    hooks = _detect_hooks(loaded)
    return {
        "addon_installed": bool(loaded),
        "addon_version": _extract_addon_version(loaded) if loaded else None,
        "available_modules": sorted(loaded.keys()),
        "supported_addon_operations": sorted(hooks.keys()),
        "native_operations": list(NATIVE_OPERATIONS),
        "default_backend": "native",
    }


def _load_addon_hooks() -> tuple[dict[str, Any], dict[str, Any]]:
    loaded: dict[str, Any] = {}
    for name in CANDIDATE_MODULES:
        mod = _try_import(name)
        if mod is not None:
            loaded[name] = mod
    return loaded, _detect_hooks(loaded)


def resolve_backend(
    requested: str | None,
    *,
    has_spec: bool,
    operation: str,
) -> str:
    """Resolve effective sheet-metal backend ('native' or 'sheetmetal_addon')."""
    backend = str(requested or "auto").strip().lower()
    if backend not in VALID_BACKENDS:
        raise ValueError(
            f"Unsupported backend '{backend}'. Expected one of: {', '.join(VALID_BACKENDS)}."
        )
    if backend == "native":
        return "native"

    loaded, hooks = _load_addon_hooks()
    if backend == "sheetmetal_addon":
        if not loaded:
            raise RuntimeError(
                f"Backend 'sheetmetal_addon' requested for '{operation}', but the FreeCAD "
                "SheetMetal workbench addon is not installed (none of "
                f"{', '.join(CANDIDATE_MODULES)} could be imported). Install the SheetMetal "
                "addon via FreeCAD Addon Manager or use backend='native'."
            )
        if operation not in hooks:
            available = ", ".join(sorted(hooks.keys())) or "none"
            raise RuntimeError(
                f"SheetMetal addon is installed ({', '.join(sorted(loaded.keys()))}), "
                f"but does not expose a supported callable hook for '{operation}' "
                f"(available hooks: {available}). Use backend='native' instead."
            )
        return "sheetmetal_addon"

    # backend == "auto"
    if has_spec:
        return "native"
    if operation == "export_flat_pattern_dxf":
        if "export_flat_pattern_dxf" in hooks:
            return "sheetmetal_addon"
        raise RuntimeError(
            "Body does not have an AutomatonSheetMetalSpec manifest and the optional "
            "SheetMetalUnfolder/SheetMetalUnfoldCmd addon is not installed. Create the "
            "body with cad_sheet_metal_base_wall or install the FreeCAD SheetMetal addon."
        )
    return "native"


def _validate_addon_shape(shape: Any, label: str) -> None:
    if shape is None or (hasattr(shape, "isNull") and shape.isNull()):
        raise RuntimeError(f"SheetMetal addon {label} returned a null shape.")
    if hasattr(shape, "isValid") and not shape.isValid():
        raise RuntimeError(f"SheetMetal addon {label} returned an invalid B-rep shape.")
    if hasattr(shape, "Solids") and len(shape.Solids) != 1:
        raise RuntimeError(
            f"SheetMetal addon {label} did not produce a single solid "
            f"(got {len(shape.Solids)} solids)."
        )
    vol = float(getattr(shape, "Volume", 0.0))
    if not math.isfinite(vol) or vol <= 0.0:
        raise RuntimeError(f"SheetMetal addon {label} returned non-positive volume ({vol}).")


def execute_addon_bend(
    doc: Any,
    body: Any,
    *,
    kind: str,
    edge_side: str,
    leg_length_mm: float,
    bend_angle_deg: float,
    bend_radius_mm: float,
    direction: str,
    start_inset_mm: float,
    end_inset_mm: float,
    relief_type: str,
    relief_width_mm: float | None,
    relief_depth_mm: float | None,
    vol_before: float,
) -> Any:
    """Invoke SheetMetalCmd wall/hem hook and validate resulting B-rep shape.

    Does not catch or mask ``TypeError`` if the installed addon signature differs.
    """
    loaded, hooks = _load_addon_hooks()
    hook = hooks.get(kind)
    if hook is None:
        raise RuntimeError(
            f"SheetMetal addon hook for '{kind}' is unavailable "
            f"(loaded modules: {', '.join(sorted(loaded.keys())) or 'none'})."
        )

    raw_result = hook(
        bendR=bend_radius_mm,
        length=leg_length_mm,
        angle=bend_angle_deg,
        gap1=start_inset_mm,
        gap2=end_inset_mm,
        reliefType=relief_type,
        reliefW=relief_width_mm,
        reliefD=relief_depth_mm,
        edge_side=edge_side,
        direction=direction,
        MainObject=body,
    )

    result_shape = None
    if raw_result is None:
        if hasattr(doc, "recompute"):
            doc.recompute()
        result_shape = getattr(body, "Shape", None)
    elif hasattr(raw_result, "Shape"):
        result_shape = raw_result.Shape
    elif hasattr(raw_result, "isNull"):
        result_shape = raw_result
    else:
        raise RuntimeError(
            f"SheetMetal addon hook for '{kind}' returned unsupported result type "
            f"'{type(raw_result).__name__}'."
        )

    _validate_addon_shape(result_shape, kind)
    vol_after = float(getattr(result_shape, "Volume", 0.0))
    if not math.isfinite(vol_after) or vol_after <= vol_before + 1e-6:
        raise RuntimeError(
            f"SheetMetal addon {kind} did not increase body volume "
            f"(before={vol_before:.4f}, after={vol_after:.4f})."
        )

    if raw_result is not None and hasattr(doc, "recompute"):
        doc.recompute()
    return result_shape


def _parse_dxf_bounds(dxf_text: str) -> tuple[float, float]:
    """Extract (length_x, width_y) bounding extents from DXF ENTITIES coordinates."""
    raw_lines = [line.strip() for line in dxf_text.splitlines()]
    xs: list[float] = []
    ys: list[float] = []
    in_entities = False
    cur_entity = ""
    cx: float | None = None
    cy: float | None = None
    cr: float | None = None

    def _flush_circle() -> None:
        if cur_entity == "CIRCLE" and cx is not None and cy is not None and cr is not None:
            xs.extend((cx - cr, cx + cr))
            ys.extend((cy - cr, cy + cr))

    i = 0
    while i + 1 < len(raw_lines):
        code = raw_lines[i]
        val = raw_lines[i + 1]
        i += 2

        if code == "0" and val == "SECTION":
            if i + 1 < len(raw_lines) and raw_lines[i] == "2":
                in_entities = raw_lines[i + 1].upper() == "ENTITIES"
                i += 2
            continue
        if code == "0" and val == "ENDSEC":
            _flush_circle()
            cur_entity = ""
            cx = cy = cr = None
            in_entities = False
            continue
        if not in_entities:
            continue

        if code == "0":
            _flush_circle()
            cur_entity = val.upper()
            cx = cy = cr = None
            continue

        if cur_entity in ("POLYLINE", "SEQEND"):
            continue
        if code in ("10", "11", "20", "21", "40"):
            try:
                num = float(val)
            except ValueError:
                continue
            if not math.isfinite(num):
                continue
            if cur_entity == "CIRCLE":
                if code == "10":
                    cx = num
                elif code == "20":
                    cy = num
                elif code == "40":
                    cr = abs(num)
            elif code in ("10", "11"):
                xs.append(num)
            elif code in ("20", "21"):
                ys.append(num)

    _flush_circle()
    if not xs or not ys:
        return (0.0, 0.0)
    return (max(xs) - min(xs), max(ys) - min(ys))


def _atomic_write_ascii(out_path: Path, text: str) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".sm_dxf_", suffix=".tmp", dir=str(out_path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as handle:
            handle.write(text)
        os.replace(tmp_path, out_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def execute_addon_unfold_dxf(
    doc: Any,
    body: Any,
    *,
    out_path: Path,
    k_factor: float | None = None,
) -> dict[str, Any]:
    """Invoke SheetMetalUnfolder/SheetMetalUnfoldCmd and write/verify non-empty DXF."""
    loaded, hooks = _load_addon_hooks()
    hook = hooks.get("export_flat_pattern_dxf")
    if hook is None:
        raise RuntimeError(
            "SheetMetalUnfolder/SheetMetalUnfoldCmd unfold hook is unavailable "
            f"(loaded modules: {', '.join(sorted(loaded.keys())) or 'none'})."
        )

    # Remove any pre-existing file BEFORE invoking the hook so stale files never pass validation.
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        out_path.unlink()

    unfold_kwargs: dict[str, Any] = {
        "k_factor": k_factor if k_factor is not None else 0.40,
        "output_path": str(out_path),
    }
    raw_result = hook(body, **unfold_kwargs)
    if raw_result is None:
        raise RuntimeError("SheetMetal addon unfolder returned None.")

    dxf_text: str | None = None
    flat_length_mm: float | None = None
    flat_width_mm: float | None = None
    bend_lines: list[dict[str, Any]] = []

    if isinstance(raw_result, str):
        dxf_text = raw_result
    elif isinstance(raw_result, dict):
        if isinstance(raw_result.get("dxf"), str):
            dxf_text = raw_result["dxf"]
        elif isinstance(raw_result.get("dxf_text"), str):
            dxf_text = raw_result["dxf_text"]
        if raw_result.get("flat_length_mm") is not None:
            flat_length_mm = float(raw_result["flat_length_mm"])
        if raw_result.get("flat_width_mm") is not None:
            flat_width_mm = float(raw_result["flat_width_mm"])
        raw_bends = raw_result.get("bend_lines")
        if isinstance(raw_bends, list):
            bend_lines = list(raw_bends)
    elif hasattr(raw_result, "exportDxf") or hasattr(raw_result, "BoundBox"):
        shape = raw_result.Shape if hasattr(raw_result, "Shape") else raw_result
        if shape is None or (hasattr(shape, "isNull") and shape.isNull()):
            raise RuntimeError("SheetMetal addon unfolder returned a null shape.")
        bb = getattr(shape, "BoundBox", None)
        if bb is not None:
            flat_length_mm = float(bb.XLength)
            flat_width_mm = float(bb.YLength)
        if hasattr(shape, "exportDxf"):
            shape.exportDxf(str(out_path))
        elif hasattr(raw_result, "exportDxf"):
            raw_result.exportDxf(str(out_path))
        else:
            raise RuntimeError("SheetMetal addon unfolder shape does not support DXF export.")

    if dxf_text is not None:
        if not dxf_text.strip():
            raise RuntimeError("SheetMetal addon unfolder returned empty DXF content.")
        _atomic_write_ascii(out_path, dxf_text)
        if flat_length_mm is None or flat_width_mm is None:
            parsed_len, parsed_wid = _parse_dxf_bounds(dxf_text)
            if flat_length_mm is None:
                flat_length_mm = parsed_len
            if flat_width_mm is None:
                flat_width_mm = parsed_wid

    if not out_path.is_file() or out_path.stat().st_size <= 0:
        raise RuntimeError(f"SheetMetal addon DXF export produced empty file: {out_path}")

    if flat_length_mm is None or flat_width_mm is None:
        file_text = out_path.read_text(encoding="ascii", errors="ignore")
        parsed_len, parsed_wid = _parse_dxf_bounds(file_text)
        if flat_length_mm is None:
            flat_length_mm = parsed_len
        if flat_width_mm is None:
            flat_width_mm = parsed_wid

    if not math.isfinite(flat_length_mm) or not math.isfinite(flat_width_mm):
        raise RuntimeError(
            f"SheetMetal addon DXF export produced non-finite bounds "
            f"({flat_length_mm}, {flat_width_mm})."
        )

    return {
        "document_name": str(doc.Name),
        "body_name": str(body.Name),
        "output_path": str(out_path),
        "size_bytes": int(out_path.stat().st_size),
        "flat_length_mm": flat_length_mm,
        "flat_width_mm": flat_width_mm,
        "bend_count": len(bend_lines),
        "cutout_count": 0,
        "relief_count": 0,
        "backend_used": "sheetmetal_addon",
        "bend_lines": bend_lines,
    }

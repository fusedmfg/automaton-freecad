"""Optional FreeCAD SheetMetal addon (SheetMetalCmd) detection and backend routing.

Pure stdlib + lazy ``importlib.import_module`` so it runs safely inside FreeCADCmd
(Python <=3.11) and in unit tests without requiring FreeCAD or the external addon.
"""

from __future__ import annotations

import importlib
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
    try:
        return importlib.import_module(module_name)
    except Exception:
        return None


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
    hooks: dict[str, Any] = {}
    sm_cmd = loaded.get("SheetMetalCmd")
    sm_unfolder = loaded.get("SheetMetalUnfolder")
    sm_unfold_cmd = loaded.get("SheetMetalUnfoldCmd")
    sm_relief_cmd = loaded.get("SheetMetalReliefCmd")
    sm_fold_cmd = loaded.get("SheetMetalFoldCmd")

    wall_hook = _has_callable(sm_cmd, "SMMakeWall", "smMakeWall")
    if wall_hook is not None:
        hooks["flange"] = wall_hook
        hooks["hem"] = _has_callable(sm_cmd, "SMMakeHem", "smMakeHem") or wall_hook

    relief_hook = _has_callable(sm_relief_cmd, "SMMakeRelief", "smMakeRelief") or _has_callable(
        sm_cmd, "SMMakeRelief", "smMakeRelief"
    )
    if relief_hook is not None:
        hooks["bend_relief"] = relief_hook

    fold_hook = _has_callable(sm_fold_cmd, "SMMakeFold", "smMakeFold") or _has_callable(
        sm_cmd, "SMMakeFold", "smMakeFold"
    )
    if fold_hook is not None:
        hooks["jog"] = fold_hook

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
    vol = float(getattr(shape, "Volume", 0.0))
    if vol <= 0.0:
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
    """Invoke SheetMetalCmd wall hook and validate resulting B-rep shape."""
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
    if float(getattr(result_shape, "Volume", 0.0)) <= vol_before + 1e-6:
        raise RuntimeError(
            f"SheetMetal addon {kind} did not increase body volume "
            f"(before={vol_before:.4f}, after={float(getattr(result_shape, 'Volume', 0.0)):.4f})."
        )

    if hasattr(doc, "recompute"):
        doc.recompute()
    return result_shape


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

    unfold_kwargs: dict[str, Any] = {
        "k_factor": k_factor if k_factor is not None else 0.40,
        "output_path": str(out_path),
    }
    raw_result = hook(body, **unfold_kwargs)
    if raw_result is None:
        raise RuntimeError("SheetMetal addon unfolder returned None.")

    dxf_text: str | None = None
    flat_length_mm = 0.0
    flat_width_mm = 0.0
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
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if out_path.exists():
            out_path.unlink()
        if hasattr(shape, "exportDxf"):
            shape.exportDxf(str(out_path))
        elif hasattr(raw_result, "exportDxf"):
            raw_result.exportDxf(str(out_path))
        else:
            raise RuntimeError("SheetMetal addon unfolder shape does not support DXF export.")

    if dxf_text is not None:
        if not dxf_text.strip():
            raise RuntimeError("SheetMetal addon unfolder returned empty DXF content.")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if out_path.exists():
            out_path.unlink()
        out_path.write_text(dxf_text, encoding="ascii")

    if not out_path.is_file() or out_path.stat().st_size <= 0:
        raise RuntimeError(f"SheetMetal addon DXF export produced empty file: {out_path}")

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

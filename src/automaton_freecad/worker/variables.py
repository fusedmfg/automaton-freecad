"""Parametric App::VarSet variable and expression-binding RPC handlers.

Pure stdlib + FreeCAD APIs only (no third-party dependencies).
"""

from __future__ import annotations

import keyword
import math
import re
from typing import Any

import FreeCAD
from common import (
    abort_transaction_safely,
    bbox_to_dict,
    collect_state_errors,
    ensure_undo_enabled,
    require_strict_int,
    resolve_document,
)

BUILTIN_VARSET_PROPS = frozenset(
    {
        "ExpressionEngine",
        "Label",
        "Label2",
        "Visibility",
        "Proxy",
    }
)
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CONSTRAINT_INDEX_RE = re.compile(r"^Constraints\[(\d+)\]$")
_CONSTRAINT_NAME_RE = re.compile(r"^Constraints\.(.+)$")
_UNIT_STR_RE = re.compile(r"^Unit:\s*([^\s(]+)")

VAR_TYPE_TO_FREECAD: dict[str, str] = {
    "length": "App::PropertyLength",
    "distance": "App::PropertyDistance",
    "angle": "App::PropertyAngle",
    "float": "App::PropertyFloat",
    "integer": "App::PropertyInteger",
    "string": "App::PropertyString",
    "bool": "App::PropertyBool",
}
FREECAD_TO_VAR_TYPE: dict[str, str] = {v: k for k, v in VAR_TYPE_TO_FREECAD.items()}

_LENGTH_TYPES = frozenset({"App::PropertyLength", "App::PropertyDistance"})
_ANGLE_TYPES = frozenset({"App::PropertyAngle"})
_LENGTH_SUFFIXES = (".Base.x", ".Base.y", ".Base.z")
_ANGLE_SUFFIXES = (".Rotation.Angle",)


def _require_str(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string (got {type(value).__name__}).")
    return value


def _require_nonempty_str(value: Any, name: str) -> str:
    cleaned = _require_str(value, name).strip()
    if not cleaned:
        raise ValueError(f"{name} must not be empty.")
    return cleaned


def _require_strict_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{name} must be a finite number (got {type(value).__name__}).")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite (got {value}).")
    return result


def _validate_var_name(name: Any) -> str:
    cleaned = _require_str(name, "name").strip()
    if not cleaned or not _IDENT_RE.match(cleaned):
        raise ValueError(f"Invalid variable name '{name}'. Must match ^[A-Za-z_][A-Za-z0-9_]*$.")
    if keyword.iskeyword(cleaned):
        raise ValueError(f"Variable name '{cleaned}' is a reserved Python keyword.")
    if cleaned.startswith("__") and cleaned.endswith("__"):
        raise ValueError(f"Variable name '{cleaned}' must not be a dunder identifier.")
    if cleaned in BUILTIN_VARSET_PROPS:
        raise ValueError(
            f"Variable name '{cleaned}' conflicts with a built-in App::VarSet property."
        )
    return cleaned


def _validate_varset_name(name: Any) -> str:
    cleaned = _require_str(name, "varset_name").strip()
    if not cleaned or not _IDENT_RE.match(cleaned):
        raise ValueError(
            f"Invalid varset_name '{name}'. Must match ^[A-Za-z_][A-Za-z0-9_]*$ "
            "(FreeCAD silently rewrites spaces and punctuation)."
        )
    return cleaned


def _validate_exclusive_value_or_expression(
    value: Any,
    expression: Any,
) -> tuple[bool, Any, str | None]:
    has_value = value is not None
    has_expr = expression is not None
    if has_value == has_expr:
        raise ValueError(
            "Provide exactly one of 'value' or 'expression' (not both and not neither)."
        )
    if has_expr:
        expr_clean = _require_nonempty_str(expression, "expression")
        return True, None, expr_clean
    return False, value, None


def _validate_literal_value(var_type: str | None, value: Any) -> Any:
    if var_type == "length":
        val = _require_strict_number(value, "value")
        if val < 0.0:
            raise ValueError(
                f"length variable must be non-negative (got {val}). "
                "Use var_type='distance' for signed lengths."
            )
        return 0.0 if val == 0.0 else val
    if var_type in ("distance", "angle", "float"):
        val = _require_strict_number(value, "value")
        return 0.0 if val == 0.0 else val
    if var_type == "integer":
        return require_strict_int(value, "value")
    if var_type == "string":
        return _require_str(value, "value")
    if var_type == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"bool variable requires a bool value (got {type(value).__name__}).")
        return value
    # Unknown custom FreeCAD property type: reject non-finite floats and preserve strict types.
    if isinstance(value, bool | str | int):
        return value
    if isinstance(value, float):
        return _require_strict_number(value, "value")
    raise ValueError(f"Unsupported variable value type: {type(value).__name__}.")


def _expected_unit_for_type(fc_type: str) -> Any | None:
    if fc_type in _LENGTH_TYPES:
        return FreeCAD.Units.Length
    if fc_type in _ANGLE_TYPES:
        return FreeCAD.Units.Angle
    return None


def _infer_expected_unit(obj: Any, property_path: str, before_val: Any, fc_type: str) -> Any | None:
    from_type = _expected_unit_for_type(fc_type)
    if from_type is not None:
        return from_type
    before_unit = getattr(before_val, "Unit", None)
    empty_unit = FreeCAD.Units.Unit()
    if before_unit is not None and before_unit != empty_unit:
        return before_unit
    normalized = _normalize_prop_path(property_path)
    if normalized.endswith(_LENGTH_SUFFIXES):
        return FreeCAD.Units.Length
    if normalized.endswith(_ANGLE_SUFFIXES):
        return FreeCAD.Units.Angle
    return None


def _normalize_unit(unit_text: str | None) -> str | None:
    if unit_text is None:
        return None
    normalized = unit_text.strip().replace("°", "deg")
    return normalized or None


def _unit_symbol_from_unit(unit_obj: Any) -> str | None:
    if unit_obj is None:
        return None
    empty_unit = FreeCAD.Units.Unit()
    if unit_obj == empty_unit:
        return None
    if unit_obj == FreeCAD.Units.Length:
        return "mm"
    if unit_obj == FreeCAD.Units.Angle:
        return "deg"
    match = _UNIT_STR_RE.match(str(unit_obj))
    if match:
        return _normalize_unit(match.group(1))
    return None


def _serialize_property_value(
    val: Any,
    fc_type: str = "",
    expected_unit: Any | None = None,
) -> tuple[Any, str | None]:
    if hasattr(val, "Value"):
        num = float(val.Value)
        if not math.isfinite(num):
            raise ValueError(f"Evaluated property value is not finite (got {num}).")
        if num == 0.0:
            num = 0.0
        if fc_type in _LENGTH_TYPES:
            return num, "mm"
        if fc_type in _ANGLE_TYPES:
            return num, "deg"
        if hasattr(val, "Unit"):
            from_unit = _unit_symbol_from_unit(val.Unit)
            if from_unit is not None:
                return num, from_unit
        if hasattr(val, "getUserPreferred"):
            try:
                _text, factor, pref_unit = val.getUserPreferred()
                if float(factor) == 1.0:
                    return num, _normalize_unit(str(pref_unit))
            except Exception:
                pass
        return num, None
    if isinstance(val, bool):
        return bool(val), None
    if isinstance(val, int):
        return int(val), None
    if isinstance(val, float):
        if not math.isfinite(val):
            raise ValueError(f"Evaluated property value is not finite (got {val}).")
        num = 0.0 if val == 0.0 else float(val)
        return num, _unit_symbol_from_unit(expected_unit)
    return str(val), None


def _normalize_prop_path(prop_path: str) -> str:
    return prop_path.strip().lstrip(".")


def _expression_key_candidates(obj: Any, prop_path: str) -> list[str]:
    normalized = _normalize_prop_path(prop_path)
    candidates = [normalized]
    m_idx = _CONSTRAINT_INDEX_RE.match(normalized)
    if m_idx is not None:
        idx = int(m_idx.group(1))
        constraints = getattr(obj, "Constraints", ())
        if 0 <= idx < len(constraints):
            c_name = str(getattr(constraints[idx], "Name", "") or "")
            if c_name:
                candidates.append(f"Constraints.{c_name}")
    return candidates


def _find_expression_entry(obj: Any, prop_path: str) -> tuple[str, str] | None:
    targets = set(_expression_key_candidates(obj, prop_path))
    for entry in getattr(obj, "ExpressionEngine", ()):
        if not isinstance(entry, tuple | list) or len(entry) < 2:
            continue
        key, expr = str(entry[0]), str(entry[1])
        if _normalize_prop_path(key) in targets:
            return _normalize_prop_path(key), expr
    return None


def _find_expression(obj: Any, prop_path: str) -> str | None:
    entry = _find_expression_entry(obj, prop_path)
    return entry[1] if entry is not None else None


def _resolve_property_value(obj: Any, prop_path: str) -> Any | None:
    cleaned = _normalize_prop_path(prop_path)
    if not cleaned:
        return None

    m_idx = _CONSTRAINT_INDEX_RE.match(cleaned)
    if m_idx is not None:
        if hasattr(obj, "getDatum"):
            try:
                return obj.getDatum(int(m_idx.group(1)))
            except Exception:
                return None
        return None

    m_name = _CONSTRAINT_NAME_RE.match(cleaned)
    if m_name is not None:
        if hasattr(obj, "getDatum"):
            try:
                return obj.getDatum(m_name.group(1))
            except Exception:
                return None
        return None

    current: Any = obj
    for part in cleaned.split("."):
        if not part:
            return None
        try:
            current = getattr(current, part)
        except Exception:
            return None
    return current


def _validate_evaluated_expression(
    label: str,
    expr: str,
    eval_res: Any,
    fc_type: str,
    expected_unit: Any | None,
) -> None:
    empty_unit = FreeCAD.Units.Unit()
    has_unit = hasattr(eval_res, "Unit")
    eval_unit = eval_res.Unit if has_unit else None
    has_dimension = eval_unit is not None and eval_unit != empty_unit

    if expected_unit is not None and expected_unit != empty_unit:
        if not has_unit or eval_unit != expected_unit:
            raise ValueError(
                f"Expression '{expr}' produced incompatible unit '{eval_unit}' for '{label}' "
                f"(expected '{expected_unit}')."
            )
        num = float(eval_res.Value)
        if not math.isfinite(num):
            raise ValueError(f"Expression '{expr}' evaluated to non-finite value {num}.")
        if fc_type == "App::PropertyLength" and num < 0.0:
            raise ValueError(
                f"Expression '{expr}' for length property '{label}' evaluated to negative "
                f"value {num}. Use var_type='distance' or Reverse for signed directions."
            )
        return

    if fc_type == "App::PropertyFloat":
        if has_dimension:
            raise ValueError(
                f"Expression '{expr}' for float property '{label}' has unit '{eval_unit}' "
                "(would be silently stripped)."
            )
        if (isinstance(eval_res, bool) or not isinstance(eval_res, int | float)) and not (
            has_unit and not has_dimension
        ):
            raise ValueError(
                f"Expression '{expr}' for float property '{label}' evaluated to "
                f"{type(eval_res).__name__}, not a unitless number."
            )
        return

    if fc_type == "App::PropertyInteger":
        if has_dimension or isinstance(eval_res, bool) or not isinstance(eval_res, int):
            raise ValueError(
                f"Expression '{expr}' for integer property '{label}' must evaluate to an "
                f"exact integer (got {eval_res!r})."
            )
        return

    if fc_type == "App::PropertyBool":
        if not isinstance(eval_res, bool):
            raise ValueError(
                f"Expression '{expr}' for bool property '{label}' must evaluate to a bool "
                f"(got {eval_res!r})."
            )
        return

    if fc_type == "App::PropertyString" and not isinstance(eval_res, str):
        raise ValueError(
            f"Expression '{expr}' for string property '{label}' must evaluate to a string "
            f"(got {eval_res!r})."
        )


def _snapshot_object_errors(doc: Any) -> dict[str, list[str]]:
    return {str(obj.Name): collect_state_errors(obj) for obj in doc.Objects}


def _verify_document_after_recompute(
    doc: Any,
    preexisting_errors: dict[str, list[str]] | None = None,
) -> list[dict[str, Any]]:
    if getattr(doc, "RecomputesFrozen", False):
        raise RuntimeError(
            f"Document '{doc.Name}' has RecomputesFrozen=True; cannot verify parametric recompute."
        )
    doc.recompute()
    errors: list[str] = []
    for obj in doc.Objects:
        obj_name = str(obj.Name)
        obj_errors = collect_state_errors(obj)
        if not obj_errors:
            continue
        if preexisting_errors is not None and preexisting_errors.get(obj_name) == obj_errors:
            continue
        errors.extend(obj_errors)

    bodies: list[dict[str, Any]] = []
    for obj in doc.Objects:
        if getattr(obj, "TypeId", "") != "PartDesign::Body":
            continue
        if getattr(obj, "Tip", None) is None:
            continue
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull():
            errors.append(f"{obj.Name}: resulting shape is null.")
            continue
        try:
            shape_valid = bool(shape.isValid())
        except Exception as exc:
            errors.append(f"{obj.Name}: Shape.isValid() raised {exc.__class__.__name__}: {exc}")
            continue
        volume_mm3 = float(getattr(shape, "Volume", 0.0))
        surface_area_mm2 = float(getattr(shape, "Area", 0.0))
        if not math.isfinite(volume_mm3) or not math.isfinite(surface_area_mm2):
            errors.append(
                f"{obj.Name}: non-finite mass metrics "
                f"(volume={volume_mm3}, area={surface_area_mm2})."
            )
            continue
        if not shape_valid:
            errors.append(f"{obj.Name}: OpenCASCADE reported invalid B-rep shape.")
        if volume_mm3 <= 0.0:
            errors.append(f"{obj.Name}: expected positive volume, got {volume_mm3}.")
        bodies.append(
            {
                "body_name": str(obj.Name),
                "valid": shape_valid and volume_mm3 > 0.0,
                "volume_mm3": volume_mm3,
                "surface_area_mm2": surface_area_mm2,
                "bounding_box_mm": bbox_to_dict(shape.BoundBox),
            }
        )

    if errors:
        joined = "; ".join(errors)
        raise RuntimeError(f"Recompute verification failed and rolled back: {joined}")
    return bodies


def _verify_expression_binding(
    obj: Any,
    prop_path: str,
    expr: str | None,
    fc_type: str,
    expected_unit: Any | None,
    *,
    evaluated_expr: Any | None = None,
) -> tuple[str, Any | None]:
    entry = _find_expression_entry(obj, prop_path)
    if expr is not None:
        if entry is None:
            raise RuntimeError(
                f"Expression binding '{expr}' did not persist on '{obj.Name}.{prop_path}'."
            )
        canonical_key, _stored = entry
        actual_val = _resolve_property_value(obj, canonical_key)
        # Prefer evalExpression() result for unit/type validation because nested Vector
        # subpaths (e.g. AttachmentOffset.Base.z) read back as plain Python floats.
        check_val = evaluated_expr if evaluated_expr is not None else actual_val
        if check_val is not None:
            _validate_evaluated_expression(
                f"{obj.Name}.{canonical_key}",
                expr,
                check_val,
                fc_type,
                expected_unit,
            )
        return canonical_key, actual_val

    if entry is not None:
        raise RuntimeError(f"Failed to clear expression binding on '{obj.Name}.{prop_path}'.")
    normalized = _normalize_prop_path(prop_path)
    return normalized, _resolve_property_value(obj, normalized)


def _serialize_variable(vs: Any, prop_name: str) -> dict[str, Any]:
    fc_type = str(vs.getTypeIdOfProperty(prop_name))
    var_type = FREECAD_TO_VAR_TYPE.get(fc_type, fc_type)
    group = str(vs.getGroupOfProperty(prop_name) or "")
    description = str(vs.getDocumentationOfProperty(prop_name) or "")
    raw_val = getattr(vs, prop_name)
    value, unit = _serialize_property_value(raw_val, fc_type)
    expr = _find_expression(vs, prop_name)
    return {
        "varset_name": str(vs.Name),
        "name": str(prop_name),
        "var_type": var_type,
        "freecad_type": fc_type,
        "group": group,
        "description": description,
        "value": value,
        "unit": unit,
        "expression": expr,
    }


def _resolve_varset(doc: Any, varset_name: str) -> Any:
    obj = doc.getObject(varset_name)
    if obj is None:
        raise ValueError(f"VarSet '{varset_name}' not found in document '{doc.Name}'.")
    if getattr(obj, "TypeId", "") != "App::VarSet":
        raise ValueError(
            f"Object '{varset_name}' in document '{doc.Name}' is a "
            f"'{getattr(obj, 'TypeId', 'unknown')}', not an App::VarSet."
        )
    return obj


def _check_var_name_not_shadowing(vs: Any, name: str) -> None:
    if name in dir(vs):
        raise ValueError(
            f"Variable name '{name}' conflicts with an existing App::VarSet attribute or method."
        )


def handle_add_variable(params: dict[str, Any]) -> dict[str, Any]:
    name = _validate_var_name(params["name"])
    raw_var_type = params.get("var_type", "length")
    var_type = _require_nonempty_str(raw_var_type, "var_type")
    fc_type = VAR_TYPE_TO_FREECAD.get(var_type)
    if fc_type is None:
        supported = ", ".join(sorted(VAR_TYPE_TO_FREECAD))
        raise ValueError(f"Unsupported var_type '{var_type}'. Expected one of: {supported}.")

    varset_name = _validate_varset_name(params.get("varset_name", "Params"))
    raw_group = params.get("group", "Parameters")
    group = _require_str(raw_group, "group").strip() or "Parameters"
    raw_desc = params.get("description", "")
    description = _require_str(raw_desc, "description")
    document_name = params.get("document_name")

    is_expr, raw_value, expr = _validate_exclusive_value_or_expression(
        params.get("value"),
        params.get("expression"),
    )
    validated_value = None if is_expr else _validate_literal_value(var_type, raw_value)

    doc = resolve_document(
        _require_nonempty_str(document_name, "document_name") if document_name else None
    )
    ensure_undo_enabled(doc)

    existing = doc.getObject(varset_name)
    if existing is not None:
        if getattr(existing, "TypeId", "") != "App::VarSet":
            raise ValueError(
                f"Object '{varset_name}' in document '{doc.Name}' is a "
                f"'{getattr(existing, 'TypeId', 'unknown')}', not an App::VarSet."
            )
        if name in getattr(existing, "PropertiesList", ()):
            raise ValueError(
                f"Variable '{name}' already exists in VarSet '{varset_name}'. "
                "Use cad_set_variable to update it."
            )
        _check_var_name_not_shadowing(existing, name)

    preexisting_errors = _snapshot_object_errors(doc)
    doc.openTransaction("AddVariable")
    tx_open = True
    try:
        created_varset = False
        if existing is None:
            vs = doc.addObject("App::VarSet", varset_name)
            if str(vs.Name) != varset_name:
                raise ValueError(
                    f"FreeCAD renamed VarSet '{varset_name}' to '{vs.Name}'. "
                    "Use a unique ASCII identifier."
                )
            _check_var_name_not_shadowing(vs, name)
            created_varset = True
        else:
            vs = existing

        expected_unit = _expected_unit_for_type(fc_type)
        eval_res: Any | None = None
        if is_expr:
            assert expr is not None
            eval_res = vs.evalExpression(expr)
            _validate_evaluated_expression(
                f"{vs.Name}.{name}", expr, eval_res, fc_type, expected_unit
            )

        vs.addProperty(fc_type, name, group, description)
        if is_expr:
            assert expr is not None
            vs.setExpression(name, expr)
        else:
            setattr(vs, name, validated_value)

        affected_bodies = _verify_document_after_recompute(doc, preexisting_errors)
        if is_expr:
            assert expr is not None
            _verify_expression_binding(
                vs, name, expr, fc_type, expected_unit, evaluated_expr=eval_res
            )

        variable = _serialize_variable(vs, name)
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "varset_name": str(vs.Name),
            "created_varset": created_varset,
            "variable": variable,
            "affected_bodies": affected_bodies,
        }
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
        raise


def handle_set_variable(params: dict[str, Any]) -> dict[str, Any]:
    name = _validate_var_name(params["name"])
    varset_name = _validate_varset_name(params.get("varset_name", "Params"))
    document_name = params.get("document_name")

    is_expr, raw_value, expr = _validate_exclusive_value_or_expression(
        params.get("value"),
        params.get("expression"),
    )

    doc = resolve_document(
        _require_nonempty_str(document_name, "document_name") if document_name else None
    )
    ensure_undo_enabled(doc)
    vs = _resolve_varset(doc, varset_name)

    if name not in getattr(vs, "PropertiesList", ()):
        raise ValueError(f"Variable '{name}' not found in VarSet '{vs.Name}'.")

    fc_type = str(vs.getTypeIdOfProperty(name))
    var_type = FREECAD_TO_VAR_TYPE.get(fc_type)
    expected_unit = _expected_unit_for_type(fc_type)
    validated_value = None if is_expr else _validate_literal_value(var_type, raw_value)
    had_expr = _find_expression(vs, name) is not None

    preexisting_errors = _snapshot_object_errors(doc)
    doc.openTransaction("SetVariable")
    tx_open = True
    try:
        eval_res: Any | None = None
        if is_expr:
            assert expr is not None
            eval_res = vs.evalExpression(expr)
            _validate_evaluated_expression(
                f"{vs.Name}.{name}", expr, eval_res, fc_type, expected_unit
            )
            vs.setExpression(name, expr)
        else:
            if had_expr:
                vs.setExpression(name, None)
            setattr(vs, name, validated_value)

        affected_bodies = _verify_document_after_recompute(doc, preexisting_errors)
        if is_expr:
            assert expr is not None
            _verify_expression_binding(
                vs, name, expr, fc_type, expected_unit, evaluated_expr=eval_res
            )
        elif had_expr:
            _verify_expression_binding(vs, name, None, fc_type, expected_unit)

        variable = _serialize_variable(vs, name)
        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "varset_name": str(vs.Name),
            "created_varset": False,
            "variable": variable,
            "affected_bodies": affected_bodies,
        }
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
        raise


def handle_list_variables(params: dict[str, Any]) -> dict[str, Any]:
    raw_varset = params.get("varset_name")
    document_name = params.get("document_name")
    doc = resolve_document(
        _require_nonempty_str(document_name, "document_name") if document_name else None
    )

    vs_filter: str | None = None
    if raw_varset is not None:
        vs_filter = _validate_varset_name(raw_varset)
        target_varsets = [_resolve_varset(doc, vs_filter)]
    else:
        target_varsets = sorted(
            (obj for obj in doc.Objects if getattr(obj, "TypeId", "") == "App::VarSet"),
            key=lambda obj: str(obj.Name),
        )

    variables: list[dict[str, Any]] = []
    for vs in target_varsets:
        user_props = sorted(
            p
            for p in getattr(vs, "PropertiesList", ())
            if p not in BUILTIN_VARSET_PROPS and not p.startswith("_")
        )
        for prop_name in user_props:
            variables.append(_serialize_variable(vs, prop_name))

    ref_pattern = (
        re.compile(rf"(?<![A-Za-z0-9_]){re.escape(vs_filter)}\.") if vs_filter is not None else None
    )
    bound_expressions: list[dict[str, Any]] = []
    for obj in doc.Objects:
        if getattr(obj, "TypeId", "") == "App::VarSet":
            continue
        for entry in getattr(obj, "ExpressionEngine", ()):
            if not isinstance(entry, tuple | list) or len(entry) < 2:
                continue
            expr_str = str(entry[1])
            if ref_pattern is not None and not ref_pattern.search(expr_str):
                continue
            bound_expressions.append(
                {
                    "object_name": str(obj.Name),
                    "property_path": _normalize_prop_path(str(entry[0])),
                    "expression": expr_str,
                }
            )
    bound_expressions.sort(key=lambda item: (item["object_name"], item["property_path"]))

    return {
        "document_name": str(doc.Name),
        "varsets": [str(vs.Name) for vs in target_varsets],
        "variables": variables,
        "bound_expressions": bound_expressions,
    }


def handle_bind_expression(params: dict[str, Any]) -> dict[str, Any]:
    object_name = _require_nonempty_str(params["object_name"], "object_name")
    property_path = _require_nonempty_str(params["property_path"], "property_path")

    raw_expr = params.get("expression")
    expr: str | None = (
        _require_nonempty_str(raw_expr, "expression") if raw_expr is not None else None
    )

    document_name = params.get("document_name")
    doc = resolve_document(
        _require_nonempty_str(document_name, "document_name") if document_name else None
    )
    ensure_undo_enabled(doc)

    obj = doc.getObject(object_name)
    if obj is None:
        raise ValueError(f"Object '{object_name}' not found in document '{doc.Name}'.")

    normalized = _normalize_prop_path(property_path)
    root_prop = normalized.split(".", 1)[0].split("[", 1)[0]
    props_list = getattr(obj, "PropertiesList", ())
    if root_prop not in props_list and not hasattr(obj, root_prop):
        raise ValueError(
            f"Property '{root_prop}' not found on object '{obj.Name}' "
            f"(TypeId='{getattr(obj, 'TypeId', 'unknown')}')."
        )

    before_val = _resolve_property_value(obj, property_path)
    is_direct_prop = normalized in props_list
    fc_type = str(obj.getTypeIdOfProperty(normalized)) if is_direct_prop else ""
    expected_unit = _infer_expected_unit(obj, property_path, before_val, fc_type)

    preexisting_errors = _snapshot_object_errors(doc)
    doc.openTransaction("BindExpression")
    tx_open = True
    try:
        eval_res: Any | None = None
        if expr is not None:
            eval_res = obj.evalExpression(expr)
            _validate_evaluated_expression(
                f"{obj.Name}.{normalized}",
                expr,
                eval_res,
                fc_type,
                expected_unit,
            )

        obj.setExpression(property_path, expr)
        affected_bodies = _verify_document_after_recompute(doc, preexisting_errors)

        canonical_key, after_val = _verify_expression_binding(
            obj,
            property_path,
            expr,
            fc_type,
            expected_unit,
            evaluated_expr=eval_res,
        )

        evaluated_value: Any | None = None
        unit: str | None = None
        if after_val is not None:
            evaluated_value, unit = _serialize_property_value(
                after_val,
                fc_type,
                expected_unit=expected_unit,
            )

        doc.commitTransaction()
        tx_open = False
        return {
            "document_name": str(doc.Name),
            "object_name": str(obj.Name),
            "property_path": canonical_key,
            "expression": expr,
            "evaluated_value": evaluated_value,
            "unit": unit,
            "affected_bodies": affected_bodies,
        }
    except Exception as exc:
        if tx_open:
            abort_transaction_safely(doc, cause=exc)
        raise

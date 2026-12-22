# Automaton-FreeCAD

> **Parametric engineering tools for your AI agent.**  
> Typed CAD operations for **FreeCAD 1.x / 26.x**, built-in ISO/ANSI standards, and closed-loop OpenCASCADE verification — zero hallucinated Python scripts.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

## Why Automaton-FreeCAD?

Most FreeCAD MCP integrations expose a thin `execute_code` bridge that asks the LLM to write raw FreeCAD Python from scratch. **Automaton-FreeCAD** provides:

- **Typed, Deterministic Parametric Tools:** Strict Pydantic v2 contracts over `Sketcher`, `PartDesign`, `Assembly`, `TechDraw`, and optional `SheetMetal`.
- **Closed-Loop OpenCASCADE Verification:** Every mutating tool runs inside a document transaction, checks `obj.State`, B-rep validity (`shape.isValid()`), positive volume, bounding box, and non-empty export files, and rolls back automatically on failure.
- **Zero-Config Headless Execution:** Communicates with a persistent `FreeCADCmd` worker over an authenticated loopback TCP socket (`127.0.0.1:0` + per-session 256-bit token) so host Python versions stay decoupled from FreeCAD's bundled Python runtime.
- **Live CI Verification:** Every pull request runs real headless FreeCAD 26.3 geometry tests on Linux.

## Quickstart

Install [FreeCAD 1.x / 26.x](https://www.freecad.org/downloads.php), then verify your environment:

```bash
uvx automaton-freecad doctor
```

Generate an MCP client configuration snippet:

```bash
uvx automaton-freecad configure claude     # also: cursor, vscode, windsurf, codex
```

## Current Tool Surface (54 MCP Tools)

| Category | Tools |
| :--- | :--- |
| **Session & Documents** | `cad_status`, `cad_new_document`, `cad_open_document`, `cad_save_document`, `cad_list_documents`, `cad_close_document` |
| **Datum Planes & Sketches** | `cad_create_datum_plane`, `cad_create_sketch` (rectangle, circle, ellipse, polygon, slot, spline, polyline; multi-loop), `cad_list_sketches` |
| **PartDesign Solids & Dress-Ups** | `cad_extrude_box`, `cad_extrude_cylinder`, `cad_extrude_from_sketch`, `cad_revolve_profile`, `cad_loft_profiles`, `cad_sweep_profile`, `cad_create_hole`, `cad_fillet_edges`, `cad_chamfer_edges`, `cad_shell_body`, `cad_add_draft`, `cad_circular_pattern`, `cad_linear_pattern`, `cad_mirror_features`, `cad_boolean_bodies` |
| **ISO/ANSI Standards Engines** | `cad_calculate_thread`, `cad_list_standard_threads`, `cad_create_thread` (physical 3D `SubtractiveHelix`), `cad_calculate_gear`, `cad_create_gear` (spur/helical involute + DIN 6885 keyway) |
| **Native Assemblies** | `cad_new_assembly`, `cad_add_component`, `cad_set_component_transform`, `cad_ground_component`, `cad_add_joint`, `cad_list_components`, `cad_check_interference`, `cad_extract_bom` |
| **Sheet Metal & Flat Pattern** | `cad_sheet_metal_base_wall`, `cad_sheet_metal_flange`, `cad_sheet_metal_hem`, `cad_export_flat_pattern_dxf` |
| **TechDraw 2D Drawings** | `cad_new_drawing`, `cad_add_drawing_views`, `cad_add_drawing_dimension`, `cad_add_bom_table`, `cad_export_drawing` (vector PDF 1.4, SVG, DXF) |
| **Inspection & Verification** | `cad_list_features`, `cad_query_faces`, `cad_query_edges`, `cad_get_mass_properties`, `cad_get_bounding_box`, `cad_check_geometry` |
| **Interchange & Rendering** | `cad_export_model` (STEP, BREP, STL, 3MF), `cad_capture_viewport` (headless shaded PNG) |

### Optional Live GUI Mode

To watch models build interactively inside FreeCAD's 3D viewport instead of headless mode, see [addon/AutomatonFreeCAD/README.md](addon/AutomatonFreeCAD/README.md).

See [docs/IMPLEMENTATION-PLAN.md](docs/IMPLEMENTATION-PLAN.md) for the verified Crux Lemmas and Phase 0–3 roadmap.

## Development

```bash
uv sync --group dev
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest -q --tb=short -m "not live_freecad"

# Run live headless FreeCAD tests
AUTOMATON_FREECAD_LIVE_TESTS=1 uv run pytest -q --tb=short -m live_freecad
```

## License

MIT — see [LICENSE](LICENSE).

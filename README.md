<p align="center">
  <img src="docs/showcase/social-preview.jpg" alt="Automaton-FreeCAD — AI Engineering Co-Pilot for FreeCAD 1.x / 26.x" width="100%" />
</p>

# Automaton-FreeCAD

> **Parametric engineering tools for your AI agent.**  
> Typed CAD operations for **FreeCAD 1.x / 26.x**, built-in ISO/ANSI standards, and closed-loop OpenCASCADE verification — zero hallucinated Python scripts.

[![CI](https://github.com/fusedmfg/automaton-freecad/actions/workflows/ci.yml/badge.svg)](https://github.com/fusedmfg/automaton-freecad/actions/workflows/ci.yml)
[![Latest Release](https://img.shields.io/github/v/release/fusedmfg/automaton-freecad?include_prereleases&label=Release)](https://github.com/fusedmfg/automaton-freecad/releases)
[![PyPI](https://img.shields.io/pypi/v/automaton-freecad?include_prereleases&label=PyPI)](https://pypi.org/project/automaton-freecad/)
[![Official MCP Registry](https://img.shields.io/badge/MCP%20Registry-Official-10b981.svg)](https://registry.modelcontextprotocol.io/v0/servers?search=io.github.fusedmfg/automaton-freecad)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](pyproject.toml)
[![MCP Tools: 76](https://img.shields.io/badge/MCP%20Tools-76-0ea5e9.svg)](#current-tool-surface-76-mcp-tools)
[![18-Model Benchmark](https://img.shields.io/badge/Live%20Benchmark-18%2F18%20PASS-16a34a.svg)](docs/BENCHMARK.md)
[![Changelog](https://img.shields.io/badge/What's%20New-CHANGELOG.md-f59e0b.svg)](CHANGELOG.md)

## Why Automaton-FreeCAD?

Most FreeCAD MCP integrations expose a thin `execute_code` bridge that asks the LLM to write raw FreeCAD Python from scratch. **Automaton-FreeCAD** provides:

- **Typed, Deterministic Parametric Tools:** Strict Pydantic v2 contracts over `Sketcher`, `PartDesign`, `Assembly`, `TechDraw`, and pure-OpenCASCADE `SheetMetal` (zero `execute_code`).
- **Closed-Loop OpenCASCADE Verification:** Every mutating tool runs inside a document transaction, checks `obj.State`, B-rep validity (`shape.isValid()`), positive volume, bounding box, and non-empty export files, and rolls back automatically on failure.
- **Zero-Config Headless Execution:** Communicates with a persistent `FreeCADCmd` worker over an authenticated loopback TCP socket (`127.0.0.1:0` + per-session 256-bit token) so host Python versions stay decoupled from FreeCAD's bundled Python runtime.
- **18-Model Live CI Benchmark (Dual-Version Matrix):** Every pull request builds and verifies 18 engineering models across 7 domains live on both headless **FreeCAD 1.0.2 Stable** (Python 3.11) and **FreeCAD 26.3** (Python 3.13) on Linux ([docs/BENCHMARK.md](docs/BENCHMARK.md)).

## Live Showcase (18/18 Models Verified Headless)

Rendered directly from OpenCASCADE B-rep tessellation via `cad_capture_viewport` with zero GPU or GUI dependencies — see the full 18-model gallery and metrics in [docs/BENCHMARK.md](docs/BENCHMARK.md).

| ISO 53 Spur Gear + DIN 6885 Keyway | ANSI / AGMA 2001 Helical Pinion | Lofted Transition Duct |
| :---: | :---: | :---: |
| ![ISO Spur Gear](docs/showcase/01_iso_spur_gear.png) | ![ANSI Helical Pinion](docs/showcase/02_ansi_helical_pinion.png) | ![Lofted Transition Duct](docs/showcase/13_lofted_transition_duct.png) |
| **Swept Hydraulic Tube** | **Bent Sheet Metal Chassis (+ DXF)** | **2:1 Gearbox Assembly (+ TechDraw PDF)** |
| ![Swept Hydraulic Tube](docs/showcase/14_swept_hydraulic_tube.png) | ![Sheet Metal Chassis](docs/showcase/17_sheet_metal_chassis.png) | ![Gearbox Assembly](docs/showcase/18_gearbox_assembly_and_draft.png) |

## Typed Parametric Tools vs. Raw `execute_code`

| Dimension | Raw `execute_code` Bridges | Automaton-FreeCAD |
| :--- | :--- | :--- |
| **Contract & Validation** | Untyped Python strings generated per turn | 76 typed MCP tools with strict Pydantic v2 schemas |
| **Silent FreeCAD 26.x No-Ops** | Transforms/joints can return `Up-to-date` without moving geometry | Explicit `BaseFeature`/`Tip` wiring, JCS offsets, and geometric delta verification |
| **Failure Recovery** | Broken features linger in the document tree | Automatic document transaction rollback on invalid B-rep or failed recompute |
| **Standards Math** | LLM guesses gear/thread tables | Built-in ISO 68-1/261, ASME B1.1, ISO 53/DIN 3960, AGMA 2001, DIN 6885 engines |
| **CI Proof** | Rarely tested against live CAD | 18/18 engineering models built & checked live on Ubuntu FreeCAD 1.0.2 Stable & 26.3 CI |

## Quickstart

Install [FreeCAD 1.x / 26.x](https://www.freecad.org/downloads.php), then verify your environment:

```bash
uvx automaton-freecad doctor
```

Generate an MCP client configuration snippet:

```bash
uvx automaton-freecad configure claude     # also: cursor, vscode, windsurf, codex
```

For full per-client configuration (Claude Desktop/Code, Cursor, VS Code Copilot, Windsurf, OpenAI Codex/SDK, Google Gemini) and troubleshooting, see [docs/AI-CLIENT-SETUP.md](docs/AI-CLIENT-SETUP.md).

## Current Tool Surface (76 MCP Tools)

| Category | Tools |
| :--- | :--- |
| **Session & Documents** | `cad_status`, `cad_new_document`, `cad_open_document`, `cad_save_document`, `cad_list_documents`, `cad_close_document` |
| **Datum Planes & Sketches** | `cad_create_datum_plane`, `cad_create_sketch` (rectangle, circle, ellipse, polygon, slot, spline, polyline; multi-loop), `cad_list_sketches` |
| **Parametric Variables & Expressions** | `cad_add_variable`, `cad_set_variable`, `cad_list_variables`, `cad_bind_expression` (`App::VarSet` + typed expression validation) |
| **PartDesign Solids & Dress-Ups** | `cad_extrude_box`, `cad_extrude_cylinder`, `cad_extrude_from_sketch`, `cad_revolve_profile`, `cad_loft_profiles`, `cad_sweep_profile`, `cad_create_hole`, `cad_fillet_edges`, `cad_chamfer_edges`, `cad_shell_body`, `cad_add_draft`, `cad_circular_pattern`, `cad_linear_pattern`, `cad_mirror_features`, `cad_boolean_bodies` |
| **Feature Lifecycle & Multi-Body** | `cad_delete_feature`, `cad_set_feature_suppressed`, `cad_rename_feature`, `cad_scale_body`, `cad_mirror_body`, `cad_split_body` |
| **ISO/ANSI Standards Engines** | `cad_calculate_thread`, `cad_list_standard_threads`, `cad_create_thread` (physical 3D `SubtractiveHelix`), `cad_calculate_gear`, `cad_create_gear` (spur/helical involute + DIN 6885 keyway) |
| **Native Assemblies** | `cad_new_assembly`, `cad_add_component`, `cad_set_component_transform`, `cad_ground_component`, `cad_add_joint`, `cad_list_components`, `cad_check_interference`, `cad_extract_bom` |
| **Sheet Metal & Flat Pattern** | `cad_sheet_metal_base_wall`, `cad_sheet_metal_flange`, `cad_sheet_metal_hem`, `cad_sheet_metal_cutout`, `cad_sheet_metal_jog`, `cad_sheet_metal_bend_relief`, `cad_sheet_metal_multi_flange`, `cad_sheet_metal_capabilities`, `cad_export_flat_pattern_dxf` (pure-OCCT + optional `SheetMetalCmd` parity hooks) |
| **TechDraw 2D Drawings** | `cad_new_drawing`, `cad_add_drawing_views`, `cad_add_section_view`, `cad_add_detail_view`, `cad_add_drawing_center_mark`, `cad_add_drawing_center_line`, `cad_add_drawing_gdt`, `cad_add_drawing_surface_finish`, `cad_add_drawing_dimension`, `cad_add_bom_table`, `cad_export_drawing` (vector PDF 1.4, SVG, DXF R12) |
| **Inspection & Verification** | `cad_list_features` (includes suppression state), `cad_query_faces`, `cad_query_edges`, `cad_get_mass_properties`, `cad_get_bounding_box`, `cad_check_geometry` |
| **Interchange & Rendering** | `cad_export_model` (STEP, BREP, STL, 3MF), `cad_import_model` (STEP, BREP, STL, 3MF + optional watertight mesh-to-solid), `cad_capture_viewport` (headless shaded PNG) |

### Optional Live GUI Mode

To watch models build interactively inside FreeCAD's 3D viewport instead of headless mode, see [docs/AI-CLIENT-SETUP.md#4-live-gui-mode-walkthrough-addonautomatonfreecad](docs/AI-CLIENT-SETUP.md#4-live-gui-mode-walkthrough-addonautomatonfreecad) and [addon/AutomatonFreeCAD/README.md](addon/AutomatonFreeCAD/README.md).

See [docs/IMPLEMENTATION-PLAN.md](docs/IMPLEMENTATION-PLAN.md) for the verified Crux Lemmas and Phase 0–3 roadmap.

## Development

```bash
uv sync --group dev
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest -q --tb=short -m "not live_freecad"

# Run live headless FreeCAD tests (including 18-model benchmark)
AUTOMATON_FREECAD_LIVE_TESTS=1 uv run pytest -q --tb=short -m live_freecad

# Generate all 18 benchmark artifacts and showcase renders
uv run python scripts/run_benchmark.py --out-dir output/benchmark --showcase-dir docs/showcase
```

## Roadmap, Community & Support

- **Roadmap & Tracking:** [GitHub Project Board](https://github.com/users/fusedmfg/projects/4) • [Milestones](https://github.com/fusedmfg/automaton-freecad/milestones) • [Issues](https://github.com/fusedmfg/automaton-freecad/issues) • [Implementation Plan](docs/IMPLEMENTATION-PLAN.md)
- **Community:** [Discussions](https://github.com/fusedmfg/automaton-freecad/discussions) (Q&A, Ideas, Show & Tell) • [Welcome Post](https://github.com/fusedmfg/automaton-freecad/discussions/25)
- **Contributing & Security:** [CONTRIBUTING.md](CONTRIBUTING.md) • [SECURITY.md](SECURITY.md) *(private vulnerability reporting enabled)*
- **Sponsor:** [GitHub Sponsors](https://github.com/sponsors/fusedmfg) • [Ko-fi](https://ko-fi.com/getfused)

## Related Projects

- [`fusedmfg/solidedge-mcp`](https://github.com/fusedmfg/solidedge-mcp) — Sibling `.NET 10` / Windows COM parametric MCP server for **Siemens Solid Edge 2026** sharing the same 18-model engineering benchmark matrix and ISO/ANSI standards engines.

## License

MIT — see [LICENSE](LICENSE).

<!-- mcp-name: io.github.fusedmfg/automaton-freecad -->

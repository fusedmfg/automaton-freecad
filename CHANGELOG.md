# Changelog

All notable changes to **Automaton-FreeCAD** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
with PEP 440 pre-release tags (`0.1.0a1`).

## [Unreleased]

### Added
- **Phase 1 Batch 2 (15 new tools, 32 total):**
  - PartDesign solids & dress-ups: `cad_extrude_cylinder`, `cad_extrude_from_sketch` (Pad/Pocket), `cad_revolve_profile` (Revolution/Groove), `cad_loft_profiles`, `cad_sweep_profile`, `cad_create_hole` (plain/counterbore/countersink/counterdrill), `cad_fillet_edges`, `cad_chamfer_edges`, `cad_shell_body`, `cad_add_draft`, `cad_circular_pattern`, `cad_linear_pattern`, `cad_mirror_features`, `cad_boolean_bodies` (Fuse/Cut/Common).
  - Explicit `BaseFeature` + `body.Tip` wiring and Tip verification on transform features (`PolarPattern`, `LinearPattern`, `Mirrored`) to avoid FreeCAD 26.3 silent no-ops.
  - Added `.3mf` export support to `cad_export_model` via `Mesh.export`.
  - Added pure-stdlib headless shaded orthographic z-buffer renderer `cad_capture_viewport` (PNG output with zero GUI/Coin3D dependency).
- **Phase 1 Batch 1 (11 new tools, 17 total):**
  - Modularized pure-stdlib FreeCAD worker (`common`, `documents`, `sketches`, `inspection`, `solids`, `interchange`).
  - Document & datum plane tools: `cad_open_document`, `cad_save_document` (`.FCStd` round-trip with non-empty check), `cad_create_datum_plane` (offset + angled `PartDesign::Plane`).
  - Sketcher tools: `cad_create_sketch` (multi-loop `rectangle`, `circle`, `ellipse`, `polygon`, `slot`, `spline`, `polyline`) and `cad_list_sketches`.
  - Inspection & verification tools: `cad_list_features`, `cad_query_faces` (surface/normal/area filters), `cad_query_edges` (curve/length/Z filters), `cad_get_mass_properties` (volume, area, CoM, inertia, optional density/mass), `cad_get_bounding_box`, `cad_check_geometry` (B-rep validity + BOP check).
  - Updated `cad_extrude_box` to also accept custom `PartDesign::Plane` names.
- Phase 0 project scaffold (`pyproject.toml`, `uv.lock`, MIT license, governance, and CI).
- Cross-platform `FreeCADCmd` discovery (`AUTOMATON_FREECAD_BIN`, `PATH`, Windows/macOS/Linux standard install directories).
- Persistent authenticated loopback TCP JSON-RPC bridge (`127.0.0.1:0` + 256-bit per-session bearer token) with stdout/stderr ring-buffer capture, automatic crash recovery, and clean shutdown.
- Stdlib-only headless FreeCAD worker supporting FreeCAD 1.x / 26.x (`AttachmentSupport` with `Support` fallback) and transaction rollback on invalid features.
- Vertical-slice MCP tools: `cad_status`, `cad_new_document`, `cad_list_documents`, `cad_close_document`, `cad_extrude_box`, `cad_export_model` (STEP/BREP/STL).
- CLI utilities: `automaton-freecad --version`, `doctor`, and `configure <claude|cursor|vscode|windsurf|codex>`.
- GitHub Actions CI running hygiene checks, Ruff, strict Mypy, unit tests, and live headless FreeCAD 26.3 tests on Ubuntu.

# Changelog

All notable changes to **Automaton-FreeCAD** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
and PEP 440 versioning.

## [Unreleased]

## [0.1.0] - 2026-12-25

### Added
- **Phase 5 — Dual-Version FreeCAD 1.0.2 / 26.3 CI Matrix, TechDraw Advanced & Sheet Metal II (65 → 76 MCP tools):**
  - **Multi-Version FreeCAD CI Matrix & 1.0.x Compatibility (`#22`, PR `#33`):** Extended `.github/workflows/ci.yml` to run the live headless suite and 18-model benchmark against both **FreeCAD 1.0.2 Stable** (Python 3.11) and **FreeCAD 26.3** (Python 3.13) with a `fail-fast: false` matrix and required gate job `Live Headless FreeCAD Tests (Ubuntu)`. Added assembly joint compatibility shims (`App::PropertyXLinkSubHidden` assembly-rooted refs vs `App::PropertyXLinkSub` component-rooted refs, `Offset1/2` & `updateJCSPlacements` ordering, `Angle`→`Distance` degrees mapping, explicit `ValueError` rollback on unsupported `angle_deg`), `BaseFeature` helper filtering in `_assembly_components`, and `Hole` sketch `doc.recompute()` before `DepthType="ThroughAll"`.
  - **TechDraw Advanced Views, GD&T & DXF R12 Parity (`#23`, PR `#34`):** Added 6 typed MCP tools (`65 → 71`): `cad_add_section_view`, `cad_add_detail_view`, `cad_add_drawing_center_mark`, `cad_add_drawing_center_line`, `cad_add_drawing_gdt` (all 14 ISO/ASME geometric characteristics, `Ø`, `MMC`/`LMC`/`RFS`, 1–3 unique datums, datum feature box), and `cad_add_drawing_surface_finish` (ISO 1302 symbols, roughness `Ra`/`Rz`/`Rmax`/`Rt`/`Rq`, lay symbols). Extracted pure-stdlib `worker/techdraw_geometry.py` scene IR with unified vector **PDF 1.4**, **SVG 1.1**, and **DXF R12 (`AC1009`)** exports (replacing `TechDraw.writeDXFPage`), exact `TechDraw.projectEx` axis basis probing, sheet-space scanline hatching, analytical quadratic detail clipping, atomic export writes, and `Part.Conic.Location` support.
  - **Sheet Metal II & Optional `SheetMetalCmd` Parity (`#24`, PR `#35`):** Added 5 typed MCP tools (`71 → 76`): `cad_sheet_metal_cutout` (rectangular/circular/slot cutouts normal to `base`, flange/hem, or `jog` walls with capped overshoot and DXF `CUTOUTS` layer bulges), `cad_sheet_metal_jog` (double-bend offset with exact `H_min` guard and two bend lines), `cad_sheet_metal_bend_relief` (retroactive `rectangular`/`round`/`obround`/`tear` reliefs with 3D-to-2D DXF arc bulge parity), `cad_sheet_metal_multi_flange` (2–4 edges with shared-corner/overbend clearance), and `cad_sheet_metal_capabilities`. Added deterministic `_rebuild_sheet_metal_shape`, optional defaulted relief/inset/backend params on flange/hem/DXF export, and pure-stdlib `worker/sheetmetal_addon.py` adapter with strict `NaN`/multi-solid/stale-file/manifest-mix guards.
  - **Documentation (`PR #36`):** Updated `README.md` for all 76 typed MCP tools and the FreeCAD 1.0.2 Stable + 26.3 CI matrix.

## [0.1.0b1] - 2026-12-25

### Added
- **Phase 4 — Parametric `App::VarSet` Variables, Feature Lifecycle, Multi-Body Transforms, Import & Setup Guide (54 → 65 MCP tools):**
  - **Parametric `App::VarSet` Variables & Expression Binding (`#18`, PR `#28`):** Added `cad_add_variable`, `cad_set_variable`, `cad_list_variables`, and `cad_bind_expression` with strict `VariableValue` union contracts, pre-binding `obj.evalExpression()` unit/type validation, path-based unit inference (`.Base.x/y/z` → `mm`, `.Rotation.Angle` → `deg`), attribute/keyword shadowing guards (`Name`, `TypeId`, `PropertiesList`, `class`), `Constraints[idx]` ↔ `.Constraints.<Name>` normalization, non-negative `length` enforcement, `RecomputesFrozen` & error-snapshot diffing, expression-clearing persistence verification, and rollback failure diagnostics via `exc.add_note(...)`.
  - **Feature Lifecycle & Multi-Body Operations (`#19`, PR `#29`):** Added `cad_delete_feature`, `cad_set_feature_suppressed`, `cad_rename_feature`, `cad_scale_body` (uniform analytical + non-uniform affine matrix), `cad_mirror_body`, and `cad_split_body` (`both`/`positive`/`negative`, diagonal/custom planes, `AllowCompound=True` for multi-solid halves), plus `FeatureSummary.suppressed`. Hardened with `Originals` pattern guards, base-solid suppression chain guards, `PartDesign::FeatureBase` deletion guard, internal `*_Shape` helper filtering in multi-body `cad_list_features()`, and sibling helper name reservation.
  - **CAD & Mesh Import (`#20`, PR `#30`):** Added `cad_import_model` for `.step`/`.stp`, `.brep`/`.brp`, `.stl`, and `.3mf` with strict extension allowlist, format parity checks, 256 MiB file limit, `PartDesign::Body` wrapping (`as_body=False` for surfaces), `Mesh::Feature` import, and optional watertight `convert_mesh_to_solid=True` (with per-shell multi-shell conversion and ≤5% volume drift check). Hardened `.3mf` imports with a pure-stdlib `zipfile` pre-check blocking ZIP bombs (≤256 entries, ≤64/128 MiB uncompressed, ≤100× ratio), path traversal, and XML `<!DOCTYPE`/`<!ENTITY` declarations, plus automatic `<model unit="...">` scaling (`micron`/`millimeter`/`centimeter`/`inch`/`foot`/`meter` → `mm`).
  - **AI Client Setup Guide & README Update (`#21`, PR `#31`):** Added `docs/AI-CLIENT-SETUP.md` covering Claude Desktop/Code, Cursor, VS Code Copilot, Windsurf, OpenAI Codex/Agents SDK, Google Gemini (CLI/Antigravity/ADK), Linux AppImage setup, optional Live GUI Addon walkthrough (`addon/AutomatonFreeCAD`), environment variables, starter prompts, and troubleshooting. Updated `README.md` to reflect all 65 MCP tools.

## [0.1.0a2] - 2026-12-25

### Fixed
- Added `<!-- mcp-name: io.github.fusedmfg/automaton-freecad -->` ownership marker to `README.md` for Official MCP Registry PyPI validation.
- Enforced `mcp-name:` presence in `tests/test_release_metadata.py`.

## [0.1.0a1] - 2026-12-25

### Added
- **Phase 3 — 18-Model Live CI Benchmark, Automated Release Pipeline & Showcase:**
  - Added full `Assembly::AssemblyObject` support to `cad_capture_viewport` and `cad_export_model` (`STEP`, `BREP`, `STL`, and `3MF` preserving `App::Link` world transforms with guaranteed temporary object cleanup).
  - Fixed `cad_get_mass_properties` handling of `Part.Compound` shapes (`PartDesign::Body.Shape` in FreeCAD 26.3) by resolving solid(s) for center of mass and principal moments of inertia.
  - Added reusable 18-model live engineering benchmark suite (`tests/benchmark/`, `tests/test_live_benchmark_18.py`, `tests/test_benchmark_dryrun.py`, `scripts/run_benchmark.py`) covering 7 engineering domains and 45 unique MCP tools with independent semantic verification of STEP, BREP, 3MF, DXF R12, PDF 1.4, SVG, and shaded PNG outputs (`18/18 PASS` in ~30 s).
  - Wired 18-model benchmark summary reporting (`$GITHUB_STEP_SUMMARY`) and `benchmark-18-models` artifact uploads into `.github/workflows/ci.yml`.
  - Added `.github/workflows/release.yml` for tag-triggered automated releases (PEP 440 version sync check, full live FreeCAD verification, wheel smoke test, SLSA build provenance attestations, PyPI OIDC Trusted Publishing, GitHub Releases with `SHA256SUMS.txt`, and Official MCP Registry `server.json` OIDC publishing) plus `tests/test_release_metadata.py`.
  - **Phase 3 Cold-Context Adversarial Audit Hardening:** Implemented exact parallel-axis theorem + Jacobi 3×3 eigenvalue inertia for multi-solid `Part.Compound` shapes with finiteness validation (`inspection.py`), transient `_AutomatonExportTmp` document + atomic temp-file replace + single-assembly auto-resolution (`interchange.py`), blank-image rasterization guard (`viewport.py`), SHA-256 verification for `mcp-publisher` `v1.8.41` + `actions/attest-build-provenance@v4` + `hygiene-guard` + prerelease regex fix (`release.yml`), separated non-overlapping stiffening ribs & vent slots in model `15_molded_housing_draft_ribs`, and tightened analytical/artifact verification oracles across the benchmark suite.
  - Published live headless showcase renders (`docs/showcase/01_iso_spur_gear.png`–`18_gearbox_assembly_and_draft.png`), `docs/BENCHMARK.md` (measured metrics, gallery, and typed-tools vs. raw `execute_code` reliability matrix), and updated `README.md` with badges, 3×2 flagship showcase, and cross-link to `fusedmfg/solidedge-mcp`.
- **Phase 2 Cold-Context Adversarial Audit Hardening:**
  - Restricted `freecad_worker.py` auto-execution guard to `__main__` or `AUTOMATON_FREECAD_WORKER=1` (set by `FreeCADBridge`), registered GUI addon `aboutToQuit`/`atexit` shutdown hooks, added `addon/AutomatonFreeCAD/LICENSE`, and hardened `GuiBridgeServer` (`PySide6`/`PySide2`/`PySide` fallback, `SO_EXCLUSIVEADDRUSE` on Windows, `0o600` session file with `pid`, bounded reads, strict JSON/type validation, UTF-8 byte `compare_digest`, task cancellation on timeout, capped tick drain, read-only `ViewFit` skip, safe token-checked unlink).
  - Validated partial/invalid GUI config and malformed `gui-session.json` in `FreeCADBridge`.
  - Fixed antiparallel `-Z` rotation (`Rx(180°)`) in `assembly.py` so `flip=True` cancels cleanly to Identity, always inverted `source_obj.Placement` even for `App::Link` joints, preserved unspecified components in `set_component_transform`, validated joint offset/angle compatibility, extension allowlist & validity on imported components, duplicate ground prevention, finite interference volume guard, and BOM grouping by source `Name`.
  - Upgraded `sheetmetal.py` flat-pattern DXF export to DXF R12 (`AC1009`) with `LTYPE` table, closed `POLYLINE`/`VERTEX`/`SEQEND`, and exact notched cross/T contour corner reliefs; verified single solid after fuse and wrapped corrupt spec JSON errors; narrowed `SheetMetalResult.operation` literal.
  - Added dimensions, BOM, author, and scale rendering to TechDraw SVG export, parametric curve fallback for closed circles/arcs, zero-edge projection guards, per-view scale & non-stacking placement on repeated calls, positive dimension & `view_name` validation, non-ASCII symbol translation (`°`, `±`, `ø`/`Ø`) in PDF output, and annotation state error checks.
- **Phase 2 Batch 2 — TechDraw 2D Drawings & Dual-Mode GUI Addon (5 new tools, 54 total):**
  - `TechDraw` 2D engineering drawing suite: `cad_new_drawing`, `cad_add_drawing_views` (orthographic + isometric with auto-fit scaling), `cad_add_drawing_dimension`, `cad_add_bom_table`, and `cad_export_drawing` (vector PDF 1.4, SVG, and DXF with real OpenCASCADE HLR visible/hidden lines).
  - Optional `addon/AutomatonFreeCAD` live GUI workbench addon + dual-mode `FreeCADBridge` attach (`AUTOMATON_FREECAD_MODE=gui` / `AUTOMATON_FREECAD_GUI_PORT` + `AUTOMATON_FREECAD_GUI_TOKEN`), detaching cleanly without closing the user's FreeCAD GUI.
- **Phase 2 Batch 1 — Native Assembly & Sheet Metal (12 new tools, 49 total):**
  - Native FreeCAD 1.x / 26.x `Assembly` workbench tools: `cad_new_assembly`, `cad_add_component` (in-doc, `App::Link`, or STEP/BREP import), `cad_set_component_transform`, `cad_ground_component`, `cad_add_joint` (Fixed/Revolute/Cylindrical/Slider/Ball/Distance/Parallel/Perpendicular/Angle + `asm.solve()`), `cad_list_components`, `cad_check_interference`, `cad_extract_bom`.
  - Parametric sheet-metal tools (zero external addon required): `cad_sheet_metal_base_wall`, `cad_sheet_metal_flange` (K-factor bend allowance), `cad_sheet_metal_hem` (180° return hem), `cad_export_flat_pattern_dxf` (ASCII DXF R12 `OUTER` + `BEND_LINES`).
- **Phase 1 Batch 3 — ISO/ANSI Standards Engines (5 new tools, 37 total):**
  - Pure-Python ISO 68-1 / ISO 261 Metric and ANSI / ASME B1.1 Unified thread calculator (`cad_calculate_thread`, `cad_list_standard_threads`) and physical helical 3D thread builder (`cad_create_thread` via `PartDesign::SubtractiveHelix`).
  - Pure-Python ISO 53 / DIN 3960 and ANSI / AGMA 2001 involute spur/helical gear engine with DIN 6885 keyway lookup and mating center distance (`cad_calculate_gear`) and 3D gear builder (`cad_create_gear`).
- **Phase 1 Cold-Context Adversarial Audit Hardening:**
  - Disarmed idle socket timeout (`sock.settimeout(None)`) in `freecad_worker.py` and detached subprocess `stdin=subprocess.DEVNULL` in `bridge.py`.
  - Added strict JSON (`allow_nan=False`), `ParseError` handling, `ValidationError` stream cleanup, `atexit.unregister`, and pipe closing in `bridge.py` / `freecad_worker.py`.
  - Added geometric delta checks (`increase`/`decrease`/`change`) and `math.isfinite` validation to `verify_feature()`, and eliminated double `abortTransaction()` calls across all worker handlers.
  - Transformed world `origin_mm` into plane-local `(u, v, offset)` frame in `cad_extrude_box` for non-XY planes (`FrontXZ`/`RightYZ`).
  - Switched `cad_get_mass_properties` to true `PrincipalProperties["Moments"]` (rotation-invariant).
  - Corrected ISO 68-1 external/internal cutter flat widths (`P/12` external root, `P/16` internal root), helical gear profile-shift transverse tooth thickness (`tan(alpha_n)`), negative `helix_angle_deg` sign handling, pointed-tooth involute truncation, DIN 6885 bore bounds, export format/extension agreement, strict `SketchShape` fields, and Windows TOML escaping for `codex --local`.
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

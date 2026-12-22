# Automaton-FreeCAD — Implementation Plan

> **Automaton MCP Server for FreeCAD** — *Parametric engineering tools for your AI agent.*  
> Typed CAD operations, built-in ISO/ANSI standards, and closed-loop OpenCASCADE verification — zero hallucinated Python scripts.

---

## 1. Architecture & Differentiation

**Automaton-FreeCAD** (`fusedmfg/automaton-freecad`) is a cross-platform, MIT-licensed Model Context Protocol (MCP) server for **FreeCAD 1.x / 26.x** written in Python.

### Why Typed Parametric Tools Over Raw `execute_code`
- **Deterministic Parametric Tool Contracts:** Curated MCP tools with strict Pydantic schemas covering `Sketcher`, `PartDesign`, `Assembly`, `TechDraw`, and optional `SheetMetal` rather than arbitrary LLM-generated script execution.
- **Built-In ISO & ANSI Standards Engines:** Native ISO 68-1/261 Metric and ANSI/ASME B1.1 Unified thread calculators and ISO 53 / DIN 3960 and ANSI/AGMA 2001 involute spur/helical gear engines with DIN 6885 keyways.
- **Closed-Loop OpenCASCADE Verification:** Every mutating tool executes inside a document transaction, recomputes, verifies `obj.State`, B-rep validity (`shape.isValid()`), positive volume, bounding box, and non-empty export files, and rolls back automatically on kernel failure.
- **Zero-Config Dual Mode:** Works immediately headless via `FreeCADCmd` (no manual addon setup; live CAD tests run free in Ubuntu CI) and supports an optional GUI Addon using the exact same authenticated loopback JSON-RPC protocol.

### Process Topology
```text
AI Client (Claude, Cursor, VS Code, Windsurf, Codex)
   │  MCP over stdio (JSON-RPC, stderr-only logs)
   ▼
automaton-freecad  (host Python >= 3.11, mcp MCPServer + Pydantic v2)
   │  Loopback TCP 127.0.0.1:<ephemeral-port> (newline-delimited JSON-RPC)
   │  256-bit per-session bearer token via environment variable
   ▼
FreeCADCmd worker  (pure stdlib + FreeCAD bundled Python, e.g. 3.13)
   │  Direct OpenCASCADE / PartDesign / Sketcher / Assembly / TechDraw APIs
   ▼
Closed-Loop KernelVerification JSON Envelope
```

---

## 2. Crux Lemmas (Verified Empirically)

All three architectural assumptions were tested against **FreeCAD 26.3.0** (CalVer successor to FreeCAD 1.1, commit `bdfd04f95`, bundled Python `3.13.18`) on Windows x86_64 prior to Phase 0 scaffolding.

### Crux Lemma 1 — Persistent Headless `FreeCADCmd` Worker Bridge
- **Assumption:** A host MCP process on a different Python version (e.g., Python 3.14) can manage a persistent `FreeCADCmd` worker subprocess running FreeCAD's bundled Python (3.13) over authenticated loopback TCP without stdout banner corruption, hangs, or orphan processes.
- **Failure Mode if False:** High per-call process spawn overhead, corrupted JSON-RPC streams from FreeCAD startup banners, or hung subprocesses on exit.
- **Status:** **PASSED**
- **Empirical Evidence:**
  - Cold start to authenticated `hello` handshake: **1,147 ms**
  - Warm round-trip RPC latency (`ping`): **1.71 ms** first call, **0.05–0.13 ms** steady state
  - Combined CAD spike (`Body` + `Sketch` + `Pad` + STEP export + rollback + probes): **369.8 ms**
  - Clean shutdown: **0.13 ms** RPC + **82.6 ms** process exit, return code `0`
  - Decoupling IPC onto `127.0.0.1:<port>` isolated 30 lines of FreeCAD `stdout` banner noise and 2 lines of `stderr` error logs cleanly away from the JSON-RPC stream.

### Crux Lemma 2 — Closed-Loop Kernel Verification & Transaction Rollback
- **Assumption:** Headless `FreeCADCmd` can validate `PartDesign` features via `obj.State`, `body.Shape.isValid()`, exact volume/area/bounding box, export valid ISO-10303-21 `.step` files, and roll back invalid features cleanly without corrupting the document.
- **Failure Mode if False:** Failed recomputes silently report success or leave invalid objects inside the active `PartDesign::Body`.
- **Status:** **PASSED**
- **Empirical Evidence:**
  - 50 × 40 × 30 mm `PartDesign::Pad`: `State = ["Up-to-date"]`, `shape.isValid() = True`, `Volume = 60000.0 mm³`, `Area = 9400.0 mm²`, `BoundBox = [0, 0, 0, 50, 40, 30]`.
  - `Part.export([body], path)` wrote a **6,874-byte** file starting with `ISO-10303-21`.
  - `body.Shape.tessellate(0.1)` succeeded headless (`8` vertices, `12` facets), confirming an offscreen rendering fallback path without Coin3D/GUI.
  - **API quirk discovered:** FreeCAD 26.3 exposes `sketch.AttachmentSupport` (not the removed legacy `sketch.Support`).
  - **Transaction rollback verified:** `doc.UndoMode` defaults to `1` headless. An invalid zero-length `Pad` produced `State = ["Touched", "Invalid"]` with status `"Cannot create a pad with a total length of zero."`; `doc.abortTransaction()` restored both object count (`11 → 11`) and body volume (`60000.0 → 60000.0`).

### Crux Lemma 3 — FreeCAD 26.3 / 1.x Native Workbench APIs Headless
- **Assumption:** `Part`, `PartDesign`, `Sketcher`, `Assembly`, `TechDraw`, `Mesh`, and `MeshPart` are importable and usable headless, while optional addons like `SheetMetal` can be detected gracefully.
- **Failure Mode if False:** Core workbenches require GUI initialization, blocking Linux CI testing or Phase 1/2 tool design.
- **Status:** **PASSED (with 2 API findings to carry into Phase 2)**
- **Empirical Evidence:**
  - Importable headless: `Part`, `PartDesign`, `Sketcher`, `Assembly`, `TechDraw`, `Mesh`, `MeshPart`.
  - Confirmed `PartDesign` types include `Body`, `Pad`, `Pocket`, `Revolution`, `Groove`, `AdditiveLoft`, `SubtractiveLoft`, `AdditivePipe`, `SubtractivePipe`, `AdditiveHelix`, `SubtractiveHelix`, `Hole`, `Fillet`, `Chamfer`, `Draft`, `Thickness`, `LinearPattern`, `PolarPattern`, `CircularPattern`, `PathPattern`, `PointPattern`, `Mirrored`, `MultiTransform`, `Boolean`, `Defeaturing`, `Plane`, `Line`, `Point`.
  - **Assembly finding:** Top-level helper modules are `JointObject` and `UtilsAssembly` (not `Assembly.JointObject`), and `Assembly::AssemblyObject`, `Assembly::AssemblyLink`, `Assembly::BomObject`, `Assembly::JointGroup`, `Assembly::SimulationGroup`, `Assembly::SnapshotGroup` are all registered headless.
  - **TechDraw finding:** `TechDraw::DrawPage` requires a `TechDraw::DrawSVGTemplate` assigned to `Template` before adding views (`RuntimeError: Template not set for Page`). Headless SVG/PDF export verification will be gated by a dedicated Phase 2 spike.
  - **SheetMetal finding:** Not bundled by default; dynamically detected via `import SheetMetalCmd` / addon presence in `cad_status` and `doctor`.

---

## 3. Contract-Bounded Subgoal DAG (Phases 0–3)

### Phase 0 — Scaffold, Bridge Vertical Slice & CI Governance
| Unit | Blocked By | Contract / Invariant | Verification Exit Check |
| :--- | :--- | :--- | :--- |
| **P0-1 Package & Governance** | Crux 1–3 | `pyproject.toml` (PEP 440 `0.1.0a1`), `hatchling`, `uv.lock`, MIT `LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `server.json`, `.github/` hygiene files. Zero compiled binaries or private files tracked. | `uv sync --locked --group dev` exits `0`; Hygiene CI guard passes. |
| **P0-2 Discovery & Protocol** | P0-1 | `discover_freecad_cmd` honors `AUTOMATON_FREECAD_BIN`, `PATH`, and OS standard dirs (Windows/macOS/Linux). Pydantic v2 models enforce `KernelVerification` & RPC envelopes. | `uv run pytest -m "not live_freecad" tests/test_discovery.py tests/test_protocol.py` passes. |
| **P0-3 Loopback Worker Bridge** | P0-2 | Ephemeral `127.0.0.1:0` TCP server + 256-bit token via env var; stdlib-only `freecad_worker.py`; stdout/stderr ring buffer drain; auto-restart on crash; `atexit` cleanup. | `test_live_bridge.py` passes cold start, ping, crash recovery, and clean shutdown. |
| **P0-4 Vertical-Slice MCP Tools & CLI** | P0-3 | Stdio `MCPServer` exposing `cad_status`, `cad_new_document`, `cad_list_documents`, `cad_close_document`, `cad_extrude_box`, `cad_export_model`. CLI supports `serve` (default), `--version`, `doctor`, `configure <claude\|cursor\|vscode\|windsurf\|codex>`. | `uv run automaton-freecad doctor` exits `0`; live tests verify 60,000 mm³ box + ISO-10303-21 STEP export + rollback on invalid dims. |
| **P0-5 Linux CI & Branch Protection** | P0-4 | GitHub Actions runs Hygiene Guard, Ruff/Mypy/Unit Tests, and Live Headless FreeCAD 26.3 Tests (Ubuntu AppImage extract). `main` protected by PR + required CI checks ruleset. | All 3 CI jobs green on PR #1. |

### Phase 1 — Core Parametric Part Modeling & ISO/ANSI Standards (~25–30 Tools)
| Unit | Blocked By | Contract / Invariant | Verification Exit Check |
| :--- | :--- | :--- | :--- |
| **P1-1 Document & Plane Core** | P0-5 | `cad_open_document`, `cad_save_document`, `cad_create_datum_plane`, unified plane mapper (`TopXY`, `FrontXZ`, `RightYZ`), optional `document_name` targeting, `FCStd` round-trip persistence. | Live tests save/reopen `.FCStd` preserving feature tree and volume. |
| **P1-2 Sketcher Primitives** | P1-1 | `cad_create_sketch` (rectangle, circle, ellipse, regular polygon, obround slot, B-spline, multi-loop) + `cad_list_sketches`; uses `AttachmentSupport` with graceful fallback to `Support` on older 1.0 builds. | Live sketch DoF and closed-wire checks pass for every primitive. |
| **P1-3 PartDesign Solids & Dress-Ups** | P1-2 | `cad_extrude_cylinder`, `cad_extrude_from_sketch` (pad/pocket/symmetric/offset), `cad_revolve_profile`, `cad_loft_profiles`, `cad_sweep_profile`, `cad_create_hole`, `cad_fillet_edges`, `cad_chamfer_edges`, `cad_shell_body`, `cad_add_draft`, `cad_circular_pattern`, `cad_linear_pattern`, `cad_mirror_features`, `cad_boolean_bodies`. | Each tool returns `KernelVerification`, rolls back failed transactions, and passes live volume/topology assertions. |
| **P1-4 ISO/ANSI Thread & Gear Engines** | P0-5 | Pure-Python calculators + 3D builders (`cad_calculate_thread`, `cad_list_standard_threads`, `cad_create_thread`, `cad_calculate_gear`, `cad_create_gear`) implementing ISO 68-1/261, ASME B1.1, ISO 53 / DIN 3960, AGMA 2001, and DIN 6885 keyways. | Unit tests verify textbook/table dimensions; live tests build physical helical threads & involute gears with valid B-reps. |
| **P1-5 Inspection, Interchange & Headless Render** | P1-3 | `cad_list_features`, `cad_query_faces`, `cad_query_edges`, `cad_get_mass_properties`, `cad_get_bounding_box`, `cad_check_geometry`, `cad_export_model` (STEP/BREP/STL/3MF), `cad_capture_viewport` (tessellated offscreen render when headless). | Non-empty exports verified; PNG render generated headless on Linux CI. |

### Phase 2 — Assemblies, Sheet Metal, TechDraw & Optional GUI Addon
| Unit | Blocked By | Contract / Invariant | Verification Exit Check |
| :--- | :--- | :--- | :--- |
| **P2-1 Native Assembly Workbench** | P1-5 | `Assembly::AssemblyObject`, component links, `JointObject` joints/mates, interference checks, BOM extraction. | Multi-part gearbox assembly test passes interference & BOM checks headless. |
| **P2-2 SheetMetal Addon Integration** | P1-5 | Feature-gated tools for base wall, bends, flanges, hems, and flat-pattern DXF export when `SheetMetalCmd` is installed; clear actionable diagnostic when absent. | Gracefully reports missing addon in unit tests; passes live bend/DXF test when addon present. |
| **P2-3 TechDraw 2D Drawings & PDF** | P2-1 | Dedicated spike verifying headless `DrawSVGTemplate` + `DrawViewPart` + SVG/PDF export, followed by multi-sheet views, dimensions, BOM table, and PDF export tools. | Non-empty SVG/PDF output with expected view geometry verified live. |
| **P2-4 Optional FreeCAD GUI Addon** | P0-3 | Lightweight Workbench Addon hosting the identical authenticated loopback JSON-RPC protocol so users can watch live modeling interactively. | Manual + automated protocol parity test against headless worker. |

### Phase 3 — 18-Model Live CI Benchmark, Showcase & Automated Release
| Unit | Blocked By | Contract / Invariant | Verification Exit Check |
| :--- | :--- | :--- | :--- |
| **P3-1 18-Model Live CI Benchmark** | P2-3 | All 18 engineering benchmark models execute live against headless FreeCAD in CI, generating `.step`/`.brep`/`.stl`/`.png` artifacts and pass/fail metrics. | 18/18 green in GitHub Actions with published benchmark summary. |
| **P3-2 Automated Release Pipeline** | P3-1 | `release.yml` on `v*` tags: PyPI Trusted Publishing (OIDC), GitHub Release + SLSA provenance, Official MCP Registry (`server.json`) publish. | Tagged pre-release publishes cleanly via `uvx automaton-freecad`. |
| **P3-3 Showcase & Documentation** | P3-1 | Rendered model gallery, side-by-side reliability comparison vs. raw `execute_code`, README polish, and cross-linking with `fusedmfg/solidedge-mcp`. | All showcase renders and links verified live. |

---

## 4. Tool Surface & Conventions

- **Units:** Millimeters (`mm`) for lengths/positions, degrees (`deg`) for angles, `mm³` for volume, `mm²` for surface area.
- **Named Reference Planes:** `TopXY` → `XY_Plane`, `FrontXZ` → `XZ_Plane`, `RightYZ` → `YZ_Plane` (plus custom datum plane names in Phase 1).
- **Document Targeting:** Optional `document_name` parameter on modeling/export tools; defaults to the active document.
- **Closed-Loop Response Envelope (`KernelVerification`):**
  ```json
  {
    "valid": true,
    "feature_name": "Pad",
    "feature_state": ["Up-to-date"],
    "volume_mm3": 60000.0,
    "surface_area_mm2": 9400.0,
    "bounding_box_mm": {
      "x_min": 0.0, "y_min": 0.0, "z_min": 0.0,
      "x_max": 50.0, "y_max": 40.0, "z_max": 30.0
    },
    "recompute_errors": []
  }
  ```
- **Explicit Non-Goals:** Direct/synchronous face editing and 3D PMI/MBD are intentionally out of scope (FreeCAD is history-based parametric + 2D `TechDraw`).

---

## 5. 18-Model Engineering Benchmark Matrix

Adapted from `fusedmfg/solidedge-mcp` across 7 engineering domains (replacing Parasolid `.x_t` with `.step`/`.brep`, Draft with `TechDraw`, and Mates with native `Assembly` joints):

| ID | Domain | Model |
| :--- | :--- | :--- |
| `01_iso_spur_gear` | Power Transmission | ISO 53 Spur Gear (`Z=24, m=2.0`) + DIN 6885 Keyway |
| `02_ansi_helical_pinion` | Power Transmission | ANSI / AGMA 2001 Helical Pinion (`Z=18, DP=12, β=15°`) |
| `03_gear_reduction_plate` | Power Transmission | Matched 2:1 Gear Reduction Bearing Plate |
| `04_iso_m12_hex_bolt` | Fasteners & Threads | ISO `M12x1.75` Hex Machine Bolt (3D Physical Thread) |
| `05_ansi_quarter20_nut` | Fasteners & Threads | ANSI `1/4-20 UNC` Hex Nut (3D Internal Thread) |
| `06_stepped_drive_shaft` | Fasteners & Threads | Stepped Turned Drive Shaft + `M10x1.25` Fine End |
| `07_nema17_mount_plate` | Brackets & Enclosures | NEMA-17 Stepper Motor Mounting Plate |
| `08_gusseted_l_bracket` | Brackets & Enclosures | L-Bracket with M6 Tapped Holes & Chamfers |
| `09_electronics_enclosure` | Brackets & Enclosures | Electronics Enclosure Base with PCB Standoffs & Cable Gland |
| `10_six_bolt_pipe_flange` | Fluid & Aerospace | 6-Bolt Raised-Face Pipe Flange |
| `11_manifold_block` | Fluid & Aerospace | Cross-Drilled Hydraulic Manifold Block |
| `12_bearing_pillow_block` | Mechanical Housings | Parametric 608 Bearing Pillow Block |
| `13_lofted_transition_duct` | Aerospace & HVAC | Round-to-Square Lofted Transition Duct |
| `14_swept_hydraulic_tube` | Fluid & Aerospace | Bent Hydraulic Tube via 3D Sweep |
| `15_molded_housing_draft_ribs` | Injection Molding | Drafted & Shelled Housing with Stiffening Ribs & Slots |
| `16_spline_cam_pattern_mirror` | Aerospace & HVAC | B-Spline Cam Profile with Pattern, Mirror & Angled Datum |
| `17_sheet_metal_chassis` | Sheet Metal | Bent Sheet Metal Chassis with Flat Pattern DXF |
| `18_gearbox_assembly_and_draft` | Assemblies & Drawings | Multi-Part Gearbox Assembly & 2D `TechDraw` PDF |

---

## 6. CI, Distribution & Governance

- **Versioning:** Strict PEP 440 (`0.1.0a1` → `0.1.0b1` → `0.1.0`) synchronized across `pyproject.toml`, `__init__.py`, and `server.json`.
- **Distribution:** PyPI (`automaton-freecad`) via passwordless OIDC Trusted Publishing, run zero-install with `uvx automaton-freecad`, and listed in the Official MCP Registry (`io.github.fusedmfg/automaton-freecad`).
- **Linux CI FreeCAD Provisioning:** Extracts the official `FreeCAD_26.3-Linux-x86_64.AppImage` release asset on `ubuntu-latest` (`--appimage-extract`) so CI exercises the exact current FreeCAD release rather than Ubuntu's outdated 0.21 apt package.
- **Governance:** All changes go through feature branches → PR → required CI checks (`Hygiene & Binary Guard`, `Lint, Typecheck & Unit Tests`, `Live Headless FreeCAD Tests (Ubuntu)`) with maintainer-gated merges under `@fusedmfg`.

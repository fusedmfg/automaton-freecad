# 18-Model Live Engineering Benchmark

Automaton-FreeCAD validates its typed MCP tool surface against **18 engineering models** spanning **7 manufacturing domains** executed live against headless **FreeCAD 26.3.0** (`FreeCADCmd`) via the real `MCPServer.call_tool` interface.

Every recipe verifies:
- `cad_check_geometry(run_bop_check=True)` OpenCASCADE B-rep validity and BOP integrity
- Domain-specific analytical invariants (gear pitch/center distances, revolved/extruded volumes, material mass, bend allowances, zero assembly interference, grouped BOM totals)
- Non-empty semantic file verification for every exported format (`ISO-10303-21` STEP, `DBRep_DrawableShape` BREP, ZIP-packed 3MF, DXF R12 `AC1009`, `%PDF-1.4`, `<svg>`, and decoded shaded PNG coverage)

## Measured Run Summary (FreeCAD 26.3.0)

- **Pass Rate:** **18 / 18**
- **Total Runtime:** **29.30 s** (persistent headless worker bridge)
- **Unique MCP Tools Exercised:** **45** of 54
- **Total Tool Invocations:** **239**

| ID | Domain | Model | Status | Tools | Volume (mm³) | Size (mm) | Time (s) | Artifacts |
| :--- | :--- | :--- | :---: | :---: | ---: | :---: | ---: | :--- |
| `01_iso_spur_gear` | Power Transmission | ISO 53 Spur Gear (Z=24, m=2.0) + DIN 6885 Keyway | PASS | 9 | 19,293.0 | 52.0 × 52.0 × 12.0 | 3.24 | STEP, BREP, PNG |
| `02_ansi_helical_pinion` | Power Transmission | ANSI / AGMA 2001 Helical Pinion (Z=18, DP=12, β=15°) | PASS | 7 | 13,274.5 | 43.7 × 43.7 × 12.0 | 4.21 | STEP, BREP, PNG |
| `03_gear_reduction_plate` | Power Transmission | Matched 2:1 Gear Reduction Bearing Plate | PASS | 15 | 87,906.9 | 120.0 × 70.0 × 12.0 | 0.87 | STEP, PNG |
| `04_iso_m12_hex_bolt` | Fasteners & Threads | ISO M12x1.75 Hex Machine Bolt (3D Physical Thread) | PASS | 10 | 5,601.6 | 22.3 × 19.1 × 40.5 | 1.36 | STEP, PNG |
| `05_ansi_quarter20_nut` | Fasteners & Threads | ANSI 1/4-20 UNC Hex Nut (3D Internal Thread) | PASS | 9 | 664.6 | 12.8 × 11.1 × 8.0 | 0.78 | STEP, PNG |
| `06_stepped_drive_shaft` | Fasteners & Threads | Stepped Turned Drive Shaft + M10x1.25 Fine End | PASS | 9 | 17,918.6 | 24.0 × 24.0 × 68.2 | 1.19 | STEP, PNG |
| `07_nema17_mount_plate` | Brackets & Enclosures | NEMA-17 Stepper Motor Mounting Plate | PASS | 13 | 12,185.3 | 50.0 × 50.0 × 6.0 | 0.66 | STEP, PNG |
| `08_gusseted_l_bracket` | Brackets & Enclosures | L-Bracket with M6 Tapped Holes & Chamfers | PASS | 14 | 29,861.8 | 50.0 × 40.0 × 45.0 | 0.48 | STEP, PNG |
| `09_electronics_enclosure` | Brackets & Enclosures | Electronics Enclosure Base with PCB Standoffs & Cable Gland | PASS | 18 | 53,997.3 | 100.0 × 70.0 × 35.0 | 1.24 | STEP, 3MF, PNG |
| `10_six_bolt_pipe_flange` | Fluid & Aerospace | 6-Bolt Raised-Face Pipe Flange | PASS | 10 | 120,649.7 | 110.0 × 110.0 × 32.0 | 0.49 | STEP, BREP, PNG |
| `11_manifold_block` | Fluid & Aerospace | Cross-Drilled Hydraulic Manifold Block | PASS | 12 | 187,065.6 | 80.0 × 50.0 × 50.0 | 1.43 | STEP, PNG |
| `12_bearing_pillow_block` | Mechanical Housings | Parametric 608 Bearing Pillow Block | PASS | 14 | 31,878.1 | 70.0 × 24.0 × 46.0 | 0.82 | STEP, PNG |
| `13_lofted_transition_duct` | Aerospace & HVAC | Round-to-Square Lofted Transition Duct | PASS | 12 | 22,054.7 | 50.0 × 50.0 × 60.0 | 0.47 | STEP, BREP, PNG |
| `14_swept_hydraulic_tube` | Fluid & Aerospace | Bent Hydraulic Tube via 3D Sweep | PASS | 12 | 4,689.0 | 72.8 × 22.8 × 66.6 | 1.00 | STEP, PNG |
| `15_molded_housing_draft_ribs` | Injection Molding | Drafted & Shelled Housing with Stiffening Ribs & Slots | PASS | 17 | 24,852.0 | 70.0 × 50.0 × 28.2 | 0.91 | STEP, PNG |
| `16_spline_cam_pattern_mirror` | Aerospace & HVAC | B-Spline Cam Profile with Pattern, Mirror & Angled Datum | PASS | 15 | 16,984.1 | 52.5 × 43.0 × 18.0 | 0.75 | STEP, PNG |
| `17_sheet_metal_chassis` | Sheet Metal | Bent Sheet Metal Chassis with Flat Pattern DXF | PASS | 10 | 23,863.8 | 127.0 × 82.5 × 28.5 | 1.75 | STEP, PNG, DXF |
| `18_gearbox_assembly_and_draft` | Assemblies & Drawings | Multi-Part Gearbox Assembly & 2D TechDraw PDF | PASS | 33 | 208,685.1 | 180.0 × 90.0 × 26.0 | 7.65 | STEP, PNG, PDF, SVG |

## Visual Gallery (Headless Shaded PNG Renders)

All 18 images below are generated directly from OpenCASCADE B-rep tessellation via `cad_capture_viewport` with zero GPU, Coin3D, or GUI dependencies.

| | | |
| :---: | :---: | :---: |
| ![01_iso_spur_gear](showcase/01_iso_spur_gear.png)<br>`01_iso_spur_gear` | ![02_ansi_helical_pinion](showcase/02_ansi_helical_pinion.png)<br>`02_ansi_helical_pinion` | ![03_gear_reduction_plate](showcase/03_gear_reduction_plate.png)<br>`03_gear_reduction_plate` |
| ![04_iso_m12_hex_bolt](showcase/04_iso_m12_hex_bolt.png)<br>`04_iso_m12_hex_bolt` | ![05_ansi_quarter20_nut](showcase/05_ansi_quarter20_nut.png)<br>`05_ansi_quarter20_nut` | ![06_stepped_drive_shaft](showcase/06_stepped_drive_shaft.png)<br>`06_stepped_drive_shaft` |
| ![07_nema17_mount_plate](showcase/07_nema17_mount_plate.png)<br>`07_nema17_mount_plate` | ![08_gusseted_l_bracket](showcase/08_gusseted_l_bracket.png)<br>`08_gusseted_l_bracket` | ![09_electronics_enclosure](showcase/09_electronics_enclosure.png)<br>`09_electronics_enclosure` |
| ![10_six_bolt_pipe_flange](showcase/10_six_bolt_pipe_flange.png)<br>`10_six_bolt_pipe_flange` | ![11_manifold_block](showcase/11_manifold_block.png)<br>`11_manifold_block` | ![12_bearing_pillow_block](showcase/12_bearing_pillow_block.png)<br>`12_bearing_pillow_block` |
| ![13_lofted_transition_duct](showcase/13_lofted_transition_duct.png)<br>`13_lofted_transition_duct` | ![14_swept_hydraulic_tube](showcase/14_swept_hydraulic_tube.png)<br>`14_swept_hydraulic_tube` | ![15_molded_housing_draft_ribs](showcase/15_molded_housing_draft_ribs.png)<br>`15_molded_housing_draft_ribs` |
| ![16_spline_cam_pattern_mirror](showcase/16_spline_cam_pattern_mirror.png)<br>`16_spline_cam_pattern_mirror` | ![17_sheet_metal_chassis](showcase/17_sheet_metal_chassis.png)<br>`17_sheet_metal_chassis` | ![18_gearbox_assembly_and_draft](showcase/18_gearbox_assembly_and_draft.png)<br>`18_gearbox_assembly_and_draft` |

## Reliability Comparison: Typed Parametric MCP Tools vs. Raw `execute_code`

FreeCAD 1.x / 26.x exposes several subtle headless API behaviors where raw LLM-generated Python scripts silently fail or corrupt documents. Automaton-FreeCAD encodes deterministic mitigations directly in typed tool contracts:

| Failure Mode in FreeCAD 26.3 / 1.x | Typical Raw `execute_code` Outcome | Automaton-FreeCAD Typed Tool Guarantee |
| :--- | :--- | :--- |
| `sketch.Support` removed in favor of `sketch.AttachmentSupport` | `AttributeError` at runtime when attaching sketches | `attach_to_plane()` targets `AttachmentSupport` with fallback to `Support` on 1.0 builds |
| `PolarPattern` / `LinearPattern` / `Mirrored` omit automatic `BaseFeature` & `body.Tip` updates | Recomputes with `State=['Up-to-date']` as a **silent no-op** | Explicitly wires `BaseFeature`, advances `body.Tip`, and verifies geometric delta (`increase`/`decrease`/`change`) |
| `PartDesign::Pad` uses `UpToLast` instead of `ThroughAll` | Invalid enum error on through-all pads | Typed `ExtentType` maps `ThroughAll` cleanly to `UpToLast` on pads and `ThroughAll` on pockets |
| `PartDesign::Body.Shape` returns `Part.Compound` lacking `CenterOfMass` | `AttributeError` when querying mass properties | `cad_get_mass_properties` resolves solid(s) for exact CoM and principal moments |
| Headless `Assembly` `JointObject.Placement1`/`2` reset on `recompute()` | Joints silently snap back to identity `(0, 0, 0)` | Assigns local JCS offsets to `Offset1`/`Offset2`, invokes `updateJCSPlacements()`, and returns `solve_status` |
| `TechDraw::DrawPage` requires `DrawSVGTemplate` and drops closed circle/arc edges | `RuntimeError` or blank exported PDF/SVG sheets | Auto-binds SVG template, falls back to parametric `edge.valueAt(t)` discretization, and emits vector PDF 1.4/SVG/DXF |
| Failed B-rep operation leaves invalid feature in body tree | Downstream features cascade into broken geometry | Wraps every mutating tool in a document transaction, checks `shape.isValid()` + `obj.State`, and auto-rolls back on error |
| Arbitrary Python execution inside user's FreeCAD process | Unrestricted code execution & token/stdout corruption | Zero `execute_code` tool; authenticated loopback TCP JSON-RPC (`127.0.0.1:0` + 256-bit token) isolates banner noise |

## Reproducing Locally

Run the full 18-model benchmark with `pytest`:

```bash
AUTOMATON_FREECAD_LIVE_TESTS=1 uv run pytest -q --tb=short tests/test_live_benchmark_18.py
```

Export all CAD interchange artifacts, PNG renders, `summary.json`, and `summary.md`:

```bash
uv run python scripts/run_benchmark.py --out-dir output/benchmark --showcase-dir docs/showcase
```

Every pull request runs this exact 18-model benchmark live on Ubuntu with FreeCAD 26.3 and uploads the generated artifacts (`benchmark-18-models`) and step summary table.

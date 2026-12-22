# Changelog

All notable changes to **Automaton-FreeCAD** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
with PEP 440 pre-release tags (`0.1.0a1`).

## [Unreleased]

### Added
- Phase 0 project scaffold (`pyproject.toml`, `uv.lock`, MIT license, governance, and CI).
- Cross-platform `FreeCADCmd` discovery (`AUTOMATON_FREECAD_BIN`, `PATH`, Windows/macOS/Linux standard install directories).
- Persistent authenticated loopback TCP JSON-RPC bridge (`127.0.0.1:0` + 256-bit per-session bearer token) with stdout/stderr ring-buffer capture, automatic crash recovery, and clean shutdown.
- Stdlib-only headless FreeCAD worker supporting FreeCAD 1.x / 26.x (`AttachmentSupport` with `Support` fallback) and transaction rollback on invalid features.
- Vertical-slice MCP tools: `cad_status`, `cad_new_document`, `cad_list_documents`, `cad_close_document`, `cad_extrude_box`, `cad_export_model` (STEP/BREP/STL).
- CLI utilities: `automaton-freecad --version`, `doctor`, and `configure <claude|cursor|vscode|windsurf|codex>`.
- GitHub Actions CI running hygiene checks, Ruff, strict Mypy, unit tests, and live headless FreeCAD 26.3 tests on Ubuntu.

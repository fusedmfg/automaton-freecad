## Summary
<!-- Briefly describe what this PR changes and why. -->

Fixes / Relates to: #

## Roadmap Alignment
- [ ] Addresses an open GitHub issue or aligns with [docs/IMPLEMENTATION-PLAN.md](docs/IMPLEMENTATION-PLAN.md)

## Verification & Quality Checklist
- [ ] **Hygiene:** Zero compiled binaries, private briefings, workstation paths, or `output/` artifacts added.
- [ ] **Pure-stdlib worker:** `src/automaton_freecad/worker/` imports only Python stdlib + FreeCAD APIs (no `mcp` or `pydantic`).
- [ ] **Lint, format & typecheck:** `uv run ruff check .`, `uv run ruff format --check .`, and `uv run mypy src` pass locally.
- [ ] **Tests passing:** `uv run pytest -q --tb=short -m "not live_freecad"` passes locally.
- [ ] **Live FreeCAD verification (if touching worker/CAD code):** Describe the live tests run with `AUTOMATON_FREECAD_LIVE_TESTS=1` (including affected benchmark models) and verified geometric/export post-conditions.
- [ ] **Changelog:** Added a concise entry under `[Unreleased]` in `CHANGELOG.md` (if user-facing).

## Maintainer Review Notes
<!-- All external PRs are reviewed by @fusedmfg for security, code quality, and roadmap fit before merge. -->

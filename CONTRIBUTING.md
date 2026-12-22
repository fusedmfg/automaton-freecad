# Contributing to Automaton-FreeCAD

Thank you for your interest in **Automaton-FreeCAD**! Please read this guide before opening an issue or pull request.

## Contribution & Review Policy

- **Maintainer-Gated Merges:** All pull requests are reviewed and merged exclusively by the project maintainer (`@fusedmfg`). Every PR is evaluated for:
  1. **Security & Trust:** No obfuscated code, unexpected network calls, telemetry, arbitrary script-execution backdoors, or unsafe file side effects.
  2. **Code Quality & Verification:** Strict input validation, closed-loop OpenCASCADE post-condition checks (`isValid()`, `State`, non-empty exports, positive volume), and automated tests.
  3. **Roadmap Fit:** Changes should resolve an open issue or align with [docs/IMPLEMENTATION-PLAN.md](docs/IMPLEMENTATION-PLAN.md).
- **Becoming a Contributor:** Before starting large features, open an issue to align on scope and get explicit approval from `@fusedmfg`.

## Engineering Guidelines

1. **Zero Bundled FreeCAD Binaries:** Never commit FreeCAD binaries, `.AppImage`, `.dll`, `.so`, `.pyd`, or `.exe` files (enforced by CI).
2. **Stdlib-Only Worker Script:** Keep `src/automaton_freecad/worker/freecad_worker.py` pure Python stdlib + FreeCAD modules so it runs unmodified inside FreeCAD's bundled Python runtime across Windows, macOS, and Linux.
3. **Closed-Loop Kernel Verification:** Never treat "no Python exception raised" as success. Always check `obj.State` for errors, `body.Shape.isValid()`, expected volume/bounding box, and non-empty export files, and roll back failed features cleanly.
4. **Tests & Hygiene:**
   - Run `uv run ruff check .`, `uv run ruff format --check .`, and `uv run mypy src`.
   - Add fast unit tests for validation, discovery, protocol, and engineering math.
   - Add `@pytest.mark.live_freecad` tests for FreeCAD kernel behavior; Linux CI runs them live against headless FreeCAD.
5. **Changelog:** Add a concise bullet under `[Unreleased]` in [CHANGELOG.md](CHANGELOG.md) for user-facing changes.

## Local Verification Before Opening a PR

```bash
uv sync --group dev
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest -q --tb=short -m "not live_freecad"

# Live headless FreeCAD tests (requires FreeCAD 1.x / 26.x installed)
AUTOMATON_FREECAD_LIVE_TESTS=1 uv run pytest -q --tb=short -m live_freecad
```

## Security

Please report security issues privately per [SECURITY.md](SECURITY.md) rather than in public issues or PRs.

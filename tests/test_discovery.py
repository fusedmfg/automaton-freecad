"""Unit tests for cross-platform FreeCADCmd discovery."""

from __future__ import annotations

from pathlib import Path

import pytest

from automaton_freecad.discovery import ENV_FREECAD_BIN, _version_sort_key, discover_freecad_cmd


def test_explicit_path_takes_priority(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_exe = tmp_path / "FreeCADCmd.exe"
    fake_exe.write_text("", encoding="utf-8")
    monkeypatch.delenv(ENV_FREECAD_BIN, raising=False)

    inst = discover_freecad_cmd(str(fake_exe))
    assert inst is not None
    assert inst.cmd_path == fake_exe.resolve()
    assert inst.source == "explicit"


def test_env_override_takes_priority_over_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_exe = tmp_path / "freecadcmd"
    fake_exe.write_text("", encoding="utf-8")
    monkeypatch.setenv(ENV_FREECAD_BIN, str(fake_exe))

    inst = discover_freecad_cmd()
    assert inst is not None
    assert inst.cmd_path == fake_exe.resolve()
    assert inst.source == f"env:{ENV_FREECAD_BIN}"


def test_missing_env_override_returns_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = tmp_path / "does-not-exist" / "FreeCADCmd"
    monkeypatch.setenv(ENV_FREECAD_BIN, str(missing))

    assert discover_freecad_cmd() is None


def test_path_lookup_when_no_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_exe = tmp_path / "freecadcmd"
    fake_exe.write_text("", encoding="utf-8")
    monkeypatch.delenv(ENV_FREECAD_BIN, raising=False)
    monkeypatch.setattr(
        "automaton_freecad.discovery.shutil.which",
        lambda name: str(fake_exe) if name == "FreeCADCmd" else None,
    )

    inst = discover_freecad_cmd()
    assert inst is not None
    assert inst.cmd_path == fake_exe.resolve()
    assert inst.source == "PATH"


def test_returns_none_when_nothing_found(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_FREECAD_BIN, raising=False)
    monkeypatch.setattr("automaton_freecad.discovery.shutil.which", lambda _name: None)
    monkeypatch.setattr("automaton_freecad.discovery._platform_candidates", lambda: [])

    assert discover_freecad_cmd() is None


def test_version_sort_key_orders_newest_first() -> None:
    paths = [
        Path("C:/Program Files/FreeCAD 1.0/bin/FreeCADCmd.exe"),
        Path("C:/Program Files/FreeCAD 26.3/bin/FreeCADCmd.exe"),
        Path("C:/Program Files/FreeCAD 1.1/bin/FreeCADCmd.exe"),
    ]
    ordered = sorted(paths, key=_version_sort_key, reverse=True)
    assert "26.3" in ordered[0].as_posix()
    assert "1.1" in ordered[1].as_posix()
    assert "1.0" in ordered[2].as_posix()

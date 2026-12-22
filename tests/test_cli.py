"""Unit tests for automaton-freecad CLI commands."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from automaton_freecad import __version__
from automaton_freecad.cli import SUPPORTED_CLIENTS, main
from automaton_freecad.discovery import FreeCADInstallation
from automaton_freecad.protocol import WorkerHello


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["--version"])
    out = capsys.readouterr().out
    assert rc == 0
    assert f"automaton-freecad {__version__}" in out


@pytest.mark.parametrize("client", SUPPORTED_CLIENTS)
def test_configure_supported_clients(client: str, capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["configure", client])
    out = capsys.readouterr().out
    assert rc == 0
    if client == "codex":
        assert "[mcp_servers.automaton-freecad]" in out
        assert 'command = "uvx"' in out
    else:
        json_part = "\n".join(line for line in out.splitlines() if not line.startswith("#"))
        parsed = json.loads(json_part)
        root_key = "servers" if client == "vscode" else "mcpServers"
        entry = parsed[root_key]["automaton-freecad"]
        assert entry["command"] == "uvx"
        assert entry["args"] == ["automaton-freecad"]


def test_configure_invalid_client(capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["configure", "unknown-client"])
    err = capsys.readouterr().err
    assert rc == 1
    assert "Unsupported client" in err


def test_configure_codex_local_escapes_windows_backslashes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    win_exe = r"C:\Users\example\.venv\Scripts\automaton-freecad.exe"
    monkeypatch.setattr("automaton_freecad.cli.shutil.which", lambda _name: win_exe)
    rc = main(["configure", "codex", "--local"])
    out = capsys.readouterr().out
    assert rc == 0
    parsed = tomllib.loads(out)
    assert parsed["mcp_servers"]["automaton-freecad"]["command"] == win_exe
    assert parsed["mcp_servers"]["automaton-freecad"]["args"] == []


def test_doctor_reports_pass_with_mocked_bridge(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_inst = FreeCADInstallation(cmd_path=Path("/usr/bin/freecadcmd"), source="PATH")
    monkeypatch.setattr("automaton_freecad.cli.discover_freecad_cmd", lambda: fake_inst)

    class _FakeBridge:
        def __init__(self, _cmd: Path) -> None:
            pass

        def ensure_started(self) -> WorkerHello:
            return WorkerHello(
                type="hello",
                token="tok",
                freecad_version="26.3.0",
                python_version="3.13.18 (test)",
                workbenches={"Part": True, "PartDesign": True, "SheetMetalCmd": False},
            )

        def call(self, method: str) -> dict[str, bool]:
            assert method == "ping"
            return {"pong": True}

        def close(self) -> None:
            pass

    monkeypatch.setattr("automaton_freecad.cli.FreeCADBridge", _FakeBridge)
    rc = main(["doctor"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "All critical checks passed." in out
    assert "FreeCAD 26.3.0" in out


def test_doctor_fails_when_freecad_missing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("automaton_freecad.cli.discover_freecad_cmd", lambda: None)
    rc = main(["doctor"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "[FAIL] FreeCADCmd not found" in out

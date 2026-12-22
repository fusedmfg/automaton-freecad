"""Unit tests for dual-mode GUI bridge attach, GuiBridgeServer, and optional addon."""

from __future__ import annotations

import ast
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest

from automaton_freecad.bridge import FreeCADBridge
from automaton_freecad.protocol import BridgeError

REPO_ROOT = Path(__file__).resolve().parent.parent
ADDON_DIR = REPO_ROOT / "addon" / "AutomatonFreeCAD"


class _FakeTimer:
    def __init__(self, callback: Any, interval_s: float = 0.01) -> None:
        self._callback = callback
        self._interval_s = interval_s
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(self._interval_s):
            self._callback()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2.0)


class _ManualTimer:
    """Does not drain automatically so timeout cancellation can be tested deterministically."""

    def __init__(self, callback: Any) -> None:
        self.callback = callback
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True


def _load_gui_bridge_cls() -> Any:
    if str(ADDON_DIR) not in sys.path:
        sys.path.insert(0, str(ADDON_DIR))
    import automaton_gui_bridge  # type: ignore[import-not-found]

    return automaton_gui_bridge.GuiBridgeServer


def _send_raw_rpc(port: int, token: str, lines: list[str]) -> list[dict[str, Any]]:
    responses: list[dict[str, Any]] = []
    with socket.create_connection(("127.0.0.1", port), timeout=5.0) as conn:
        rfile = conn.makefile("r", encoding="utf-8", newline="\n")
        try:
            conn.sendall((json.dumps({"type": "auth", "token": token}) + "\n").encode("utf-8"))
            hello = json.loads(rfile.readline())
            assert hello["type"] == "hello"
            for line in lines:
                conn.sendall((line + "\n").encode("utf-8"))
                resp_raw = rfile.readline()
                assert resp_raw, f"Connection closed early after sending {line!r}"
                responses.append(json.loads(resp_raw))
        finally:
            rfile.close()
    return responses


def test_gui_bridge_server_direct_auth_validation_and_viewfit(tmp_path: Path) -> None:
    GuiBridgeServer = _load_gui_bridge_cls()
    fit_calls: list[int] = []
    session_file = tmp_path / "gui-session.json"
    handlers = {
        "ping": lambda _p: {"pong": True},
        "extrude_box": lambda p: {"created": p.get("name", "box")},
    }
    srv = GuiBridgeServer(
        handlers,
        port=0,
        session_file=session_file,
        timer_factory=lambda cb: _FakeTimer(cb),
        freecad_version="26.3.0.gui",
        view_fit_callback=lambda: fit_calls.append(1),
    )
    port, written_file = srv.start()
    try:
        assert written_file == session_file
        assert session_file.is_file()
        meta = json.loads(session_file.read_text(encoding="utf-8"))
        assert meta["port"] == port
        assert meta["pid"] == os.getpid()
        assert meta["token"] == srv.token

        # Non-ASCII token fails cleanly without raising TypeError in compare_digest
        with socket.create_connection(("127.0.0.1", port), timeout=5.0) as conn:
            conn.sendall(
                (json.dumps({"type": "auth", "token": "bad-\u00e9-token"}) + "\n").encode("utf-8")
            )
            assert conn.recv(1024) == b""

        # Malformed, non-dict, unhashable method, non-dict params, and read-only ping
        resps = _send_raw_rpc(
            port,
            srv.token,
            [
                "{not-json",
                "[]",
                json.dumps({"id": 1, "method": [], "params": {}}),
                json.dumps({"id": 2, "method": "ping", "params": []}),
                json.dumps({"id": 3, "method": "ping", "params": {}}),
            ],
        )
        assert resps[0]["error"]["type"] == "ParseError"
        assert resps[1]["error"]["type"] == "ParseError"
        assert resps[2]["error"]["type"] == "InvalidRequest"
        assert resps[3]["error"]["type"] == "InvalidParams"
        assert resps[4]["result"] == {"pong": True}
        assert len(fit_calls) == 0  # ping must NOT trigger ViewFit

        # Mutating method must trigger ViewFit
        mut_resps = _send_raw_rpc(
            port,
            srv.token,
            [json.dumps({"id": 4, "method": "extrude_box", "params": {"name": "Box1"}})],
        )
        assert mut_resps[0]["result"] == {"created": "Box1"}
        assert len(fit_calls) == 1  # mutating method triggers ViewFit

        # Replace session file token and verify stop() does NOT unlink someone else's session
        session_file.write_text(
            json.dumps({"host": "127.0.0.1", "port": port, "token": "other-server-token"}),
            encoding="utf-8",
        )
    finally:
        srv.stop()

    assert session_file.is_file()
    assert json.loads(session_file.read_text(encoding="utf-8"))["token"] == "other-server-token"

    # Normal stop() unlinks its own matching session file
    srv2 = GuiBridgeServer(
        handlers,
        port=0,
        session_file=session_file,
        timer_factory=lambda cb: _FakeTimer(cb),
        freecad_version="26.3.0.gui",
    )
    srv2.start()
    assert json.loads(session_file.read_text(encoding="utf-8"))["token"] == srv2.token
    srv2.stop()
    assert not session_file.is_file()


def test_gui_bridge_server_timeout_cancels_queued_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if str(ADDON_DIR) not in sys.path:
        sys.path.insert(0, str(ADDON_DIR))
    import automaton_gui_bridge  # type: ignore[import-not-found]

    monkeypatch.setattr(automaton_gui_bridge, "TASK_TIMEOUT_S", 0.15)
    executed: list[str] = []
    timers: list[_ManualTimer] = []

    def make_timer(cb: Any) -> _ManualTimer:
        t = _ManualTimer(cb)
        timers.append(t)
        return t

    srv = automaton_gui_bridge.GuiBridgeServer(
        {"extrude_box": lambda _p: executed.append("ran") or {"ok": True}},
        port=0,
        session_file=tmp_path / "timeout-session.json",
        timer_factory=make_timer,
        freecad_version="26.3.0.gui",
    )
    port, _ = srv.start()
    try:
        resps = _send_raw_rpc(
            port,
            srv.token,
            [json.dumps({"id": 10, "method": "extrude_box", "params": {}})],
        )
        assert resps[0]["error"]["type"] == "TimeoutError"
        # Now drain manually: timed-out task must be skipped (no ghost mutation!)
        time.sleep(0.02)
        timers[0].callback()
        assert executed == []
    finally:
        srv.stop()


def test_gui_bridge_attaches_and_detaches_without_shutdown(tmp_path: Path) -> None:
    GuiBridgeServer = _load_gui_bridge_cls()
    session_file = tmp_path / "attach-session.json"
    srv = GuiBridgeServer(
        {"ping": lambda _p: {"pong": True}},
        port=0,
        session_file=session_file,
        timer_factory=lambda cb: _FakeTimer(cb),
        freecad_version="26.3.0.gui",
    )
    port, _ = srv.start()
    try:
        bad_bridge = FreeCADBridge(gui_port=port, gui_token="wrong-token")
        try:
            with pytest.raises(BridgeError):
                bad_bridge.ensure_started()
        finally:
            bad_bridge.close()

        bridge = FreeCADBridge(gui_port=port, gui_token=srv.token)
        try:
            hello = bridge.ensure_started()
            assert hello.freecad_version == "26.3.0.gui"
            assert bridge.call("ping") == {"pong": True}
        finally:
            bridge.close()

        # GUI server must remain alive and accept a second client after detach
        assert srv.is_running
        resps = _send_raw_rpc(port, srv.token, [json.dumps({"id": 99, "method": "ping"})])
        assert resps[0]["result"] == {"pong": True}
    finally:
        srv.stop()


def test_partial_and_invalid_gui_config_raises_bridge_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(BridgeError, match="Partial GUI bridge"):
        FreeCADBridge(gui_port=17845).ensure_started()
    with pytest.raises(BridgeError, match="Partial GUI bridge"):
        FreeCADBridge(gui_token="abc").ensure_started()
    with pytest.raises(BridgeError, match="out of range"):
        FreeCADBridge(gui_port=0, gui_token="abc").ensure_started()
    with pytest.raises(BridgeError, match="out of range"):
        FreeCADBridge(gui_port=70000, gui_token="abc").ensure_started()
    with pytest.raises(BridgeError, match="non-empty"):
        FreeCADBridge(gui_port=17845, gui_token="   ").ensure_started()

    monkeypatch.setenv("AUTOMATON_FREECAD_GUI_PORT", "not-a-port")
    monkeypatch.setenv("AUTOMATON_FREECAD_GUI_TOKEN", secrets.token_hex(8))
    with pytest.raises(BridgeError, match="Invalid GUI bridge port"):
        FreeCADBridge().ensure_started()
    monkeypatch.setenv("AUTOMATON_FREECAD_GUI_PORT", "17845")
    monkeypatch.delenv("AUTOMATON_FREECAD_GUI_TOKEN")
    with pytest.raises(BridgeError, match="Partial GUI bridge env"):
        FreeCADBridge().ensure_started()
    monkeypatch.delenv("AUTOMATON_FREECAD_GUI_PORT")

    import automaton_freecad.bridge as bridge_mod

    bad_session = tmp_path / "bad-gui-session.json"
    bad_session.write_text("{corrupt-json", encoding="utf-8")
    monkeypatch.setattr(bridge_mod, "DEFAULT_GUI_SESSION_FILE", bad_session)
    monkeypatch.setenv("AUTOMATON_FREECAD_MODE", "gui")
    with pytest.raises(BridgeError, match="Malformed GUI session file"):
        FreeCADBridge().ensure_started()


def test_importing_freecad_worker_does_not_autostart_without_env_flag() -> None:
    worker_dir = REPO_ROOT / "src" / "automaton_freecad" / "worker"
    code = f"""
import sys, types
sys.path.insert(0, {str(worker_dir)!r})
for name in (
    "FreeCAD", "Part", "PartDesign", "Sketcher", "Mesh", "MeshPart",
    "JointObject", "TechDraw",
):
    mod = types.ModuleType(name)
    mod.Version = lambda: ["26", "3", "0", "test"]
    sys.modules[name] = mod
import freecad_worker
assert "ping" in freecad_worker.HANDLERS
print("IMPORT_OK")
"""
    env = os.environ.copy()
    env.pop("AUTOMATON_FREECAD_WORKER", None)
    proc = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        timeout=10.0,
        check=False,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr!r} stdout={proc.stdout!r}"
    assert "IMPORT_OK" in proc.stdout


def test_addon_metadata_license_and_scripts_are_valid() -> None:
    pkg_xml = ADDON_DIR / "package.xml"
    assert pkg_xml.is_file()
    assert (ADDON_DIR / "LICENSE").is_file()
    root = ET.parse(pkg_xml).getroot()
    assert root.tag.endswith("package")

    for py_name in ("automaton_gui_bridge.py", "InitGui.py"):
        src = (ADDON_DIR / py_name).read_text(encoding="utf-8")
        ast.parse(src, filename=py_name)

"""Command-line interface for automaton-freecad (`serve`, `doctor`, `configure`, `--version`)."""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sys
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path

from automaton_freecad import __version__
from automaton_freecad.bridge import FreeCADBridge
from automaton_freecad.discovery import discover_freecad_cmd
from automaton_freecad.protocol import BridgeError

SUPPORTED_CLIENTS = ("claude", "cursor", "vscode", "windsurf", "codex")


def _print_version() -> int:
    py_ver = platform.python_version()
    sys_name = platform.system()
    arch = platform.machine()
    print(f"automaton-freecad {__version__} (Python {py_ver}, {sys_name} {arch})")
    return 0


def _run_doctor() -> int:
    print(f"automaton-freecad doctor ({__version__})")
    print("-" * 56)
    failures = 0

    print(
        f"[PASS] Python runtime: {platform.python_version()} "
        f"({platform.system()} {platform.machine()})"
    )

    inst = discover_freecad_cmd()
    if inst is None:
        print("[FAIL] FreeCADCmd not found. Install FreeCAD 1.x/26.x or set AUTOMATON_FREECAD_BIN.")
        failures += 1
    else:
        print(f"[PASS] FreeCADCmd found ({inst.source}): {inst.cmd_path}")
        t0 = time.perf_counter()
        bridge = FreeCADBridge(inst.cmd_path)
        try:
            hello = bridge.ensure_started()
            startup_ms = (time.perf_counter() - t0) * 1000.0
            t1 = time.perf_counter()
            bridge.call("ping")
            ping_ms = (time.perf_counter() - t1) * 1000.0

            py_short = hello.python_version.split()[0]
            print(
                f"[PASS] Worker handshake: FreeCAD {hello.freecad_version} "
                f"(Python {py_short}) in {startup_ms:.0f} ms (ping {ping_ms:.2f} ms)"
            )
            present = sorted(k for k, v in hello.workbenches.items() if v)
            missing = sorted(k for k, v in hello.workbenches.items() if not v)
            print(f"[PASS] Workbenches available: {', '.join(present) or 'none'}")
            if missing:
                print(f"[INFO] Optional/missing modules: {', '.join(missing)}")
        except BridgeError as exc:
            print(f"[FAIL] Worker handshake failed: {exc}")
            failures += 1
        finally:
            bridge.close()

    try:
        with tempfile.TemporaryDirectory(prefix="automaton_freecad_doctor_") as tmp:
            probe = Path(tmp) / ".write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        print(f"[PASS] Temp directory writable: {tempfile.gettempdir()}")
    except OSError as exc:
        print(f"[FAIL] Temp directory not writable: {exc}")
        failures += 1

    print("-" * 56)
    if failures == 0:
        print("All critical checks passed.")
        return 0
    print(f"{failures} critical check(s) failed.")
    return 1


def _run_configure(client: str, *, local: bool) -> int:
    normalized = client.strip().lower()
    if normalized not in SUPPORTED_CLIENTS:
        supported = ", ".join(SUPPORTED_CLIENTS)
        print(
            f"Unsupported client '{client}'. Expected one of: {supported}.",
            file=sys.stderr,
        )
        return 1

    if local:
        command = shutil.which("automaton-freecad") or sys.executable
        is_script = command.endswith(("automaton-freecad", "automaton-freecad.exe"))
        args: list[str] = [] if is_script else ["-m", "automaton_freecad"]
    else:
        command = "uvx"
        args = ["automaton-freecad"]

    if normalized == "codex":
        args_toml = ", ".join(json.dumps(a) for a in args)
        print(f"# MCP configuration snippet for '{normalized}' (~/.codex/config.toml):")
        print("[mcp_servers.automaton-freecad]")
        print(f"command = {json.dumps(command)}")
        print(f"args = [{args_toml}]")
        return 0

    if normalized == "vscode":
        snippet: dict[str, object] = {
            "servers": {
                "automaton-freecad": {
                    "type": "stdio",
                    "command": command,
                    "args": args,
                }
            }
        }
    else:
        snippet = {
            "mcpServers": {
                "automaton-freecad": {
                    "command": command,
                    "args": args,
                }
            }
        }

    print(f"# MCP configuration snippet for '{normalized}':")
    print(json.dumps(snippet, indent=2))
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="automaton-freecad",
        description="Parametric MCP server for FreeCAD with closed-loop OpenCASCADE verification.",
    )
    parser.add_argument(
        "--version",
        "-V",
        action="store_true",
        help="Show version and runtime info.",
    )

    sub = parser.add_subparsers(dest="command")
    sub.add_parser("serve", help="Start the MCP server over stdio (default).")
    sub.add_parser("doctor", help="Verify Python, FreeCADCmd discovery, and live worker RPC.")

    configure = sub.add_parser(
        "configure",
        help="Print MCP client configuration snippet.",
    )
    configure.add_argument(
        "client",
        help="Target AI client (claude | cursor | vscode | windsurf | codex).",
    )
    configure.add_argument(
        "--local",
        action="store_true",
        help="Emit the current local executable instead of `uvx automaton-freecad`.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    ns = parser.parse_args(argv)

    if ns.version:
        return _print_version()
    if ns.command in (None, "serve"):
        from automaton_freecad.server import run_stdio_server

        run_stdio_server()
        return 0
    if ns.command == "doctor":
        return _run_doctor()
    if ns.command == "configure":
        return _run_configure(ns.client, local=bool(ns.local))

    parser.print_help()
    return 1

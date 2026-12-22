"""FreeCAD GUI workbench registering Start/Stop commands for Automaton-FreeCAD."""

from __future__ import annotations

import atexit
import sys
from pathlib import Path
from typing import Any

import FreeCAD  # type: ignore[import-not-found]
import FreeCADGui  # type: ignore[import-not-found]

_ADDON_DIR = str(Path(__file__).resolve().parent)
if _ADDON_DIR not in sys.path:
    sys.path.insert(0, _ADDON_DIR)

_BRIDGE: Any = None
_SHUTDOWN_HOOK_REGISTERED = False


def _stop_bridge_safe() -> None:
    if _BRIDGE is not None:
        _BRIDGE.stop()


def _register_shutdown_hooks() -> None:
    global _SHUTDOWN_HOOK_REGISTERED
    if _SHUTDOWN_HOOK_REGISTERED:
        return
    atexit.register(_stop_bridge_safe)
    for mod_name in ("PySide6", "PySide2", "PySide"):
        try:
            qt_widgets = __import__(f"{mod_name}.QtWidgets", fromlist=["QApplication"])
            app = qt_widgets.QApplication.instance()
            if app is not None and hasattr(app, "aboutToQuit"):
                app.aboutToQuit.connect(_stop_bridge_safe)
                break
        except Exception:
            continue
    _SHUTDOWN_HOOK_REGISTERED = True


def _ensure_worker_handlers() -> dict[str, Any]:
    try:
        from automaton_freecad.worker import freecad_worker  # type: ignore[import-not-found]

        return dict(freecad_worker.HANDLERS)
    except ImportError:
        pass

    addon_dir = Path(__file__).resolve().parent
    repo_worker = addon_dir.parent.parent / "src" / "automaton_freecad" / "worker"
    if repo_worker.is_dir() and str(repo_worker) not in sys.path:
        sys.path.insert(0, str(repo_worker))
    import freecad_worker  # type: ignore[import-not-found]

    return dict(freecad_worker.HANDLERS)


class _StartBridgeCommand:
    def GetResources(self) -> dict[str, str]:
        return {
            "MenuText": "Start Automaton Bridge",
            "ToolTip": "Start authenticated loopback JSON-RPC bridge for automaton-freecad MCP.",
        }

    def Activated(self) -> None:
        global _BRIDGE
        from automaton_gui_bridge import GuiBridgeServer  # type: ignore[import-not-found]

        if _BRIDGE is None:
            _BRIDGE = GuiBridgeServer(_ensure_worker_handlers())
        _register_shutdown_hooks()
        port, session_file = _BRIDGE.start()
        FreeCAD.Console.PrintMessage(
            f"[AutomatonFreeCAD] Bridge listening on 127.0.0.1:{port} ({session_file})\n"
        )

    def IsActive(self) -> bool:
        return True


class _StopBridgeCommand:
    def GetResources(self) -> dict[str, str]:
        return {
            "MenuText": "Stop Automaton Bridge",
            "ToolTip": "Stop the Automaton-FreeCAD loopback JSON-RPC bridge.",
        }

    def Activated(self) -> None:
        if _BRIDGE is not None:
            _BRIDGE.stop()
            FreeCAD.Console.PrintMessage("[AutomatonFreeCAD] Bridge stopped.\n")

    def IsActive(self) -> bool:
        return _BRIDGE is not None and bool(_BRIDGE.is_running)


class AutomatonFreeCADWorkbench(FreeCADGui.Workbench):
    MenuText = "Automaton FreeCAD"
    ToolTip = "Live GUI bridge for the automaton-freecad MCP server"

    def Initialize(self) -> None:
        FreeCADGui.addCommand("Automaton_StartBridge", _StartBridgeCommand())
        FreeCADGui.addCommand("Automaton_StopBridge", _StopBridgeCommand())
        self.appendToolbar("Automaton", ["Automaton_StartBridge", "Automaton_StopBridge"])
        self.appendMenu("Automaton", ["Automaton_StartBridge", "Automaton_StopBridge"])


FreeCADGui.addWorkbench(AutomatonFreeCADWorkbench())

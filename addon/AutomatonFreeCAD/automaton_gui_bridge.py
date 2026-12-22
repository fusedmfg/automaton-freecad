"""Loopback authenticated JSON-RPC bridge hosted inside FreeCAD GUI.

Shares the exact same HANDLERS contract as the headless FreeCADCmd worker so users
can watch MCP tool calls build models interactively in the FreeCAD 3D viewport.
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import secrets
import socket
import sys
import threading
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_PORT = 17845
SESSION_FILE = Path.home() / ".automaton-freecad" / "gui-session.json"
AUTH_TIMEOUT_S = 10.0
READ_TIMEOUT_S = 60.0
TASK_TIMEOUT_S = 60.0
MAX_LINE_BYTES = 16 * 1024 * 1024
MAX_TASKS_PER_TICK = 16

_READ_ONLY_METHODS = frozenset({"ping", "get_status"})
_READ_ONLY_PREFIXES = ("list_", "query_", "check_", "extract_", "calculate_")


def _is_mutating_method(method: str) -> bool:
    if method in _READ_ONLY_METHODS:
        return False
    return not method.startswith(_READ_ONLY_PREFIXES)


def _import_qt_core() -> Any:
    last_exc: Exception | None = None
    for mod_name in ("PySide6", "PySide2", "PySide"):
        try:
            return __import__(f"{mod_name}.QtCore", fromlist=["QTimer"])
        except Exception as exc:
            last_exc = exc
    raise RuntimeError(
        f"PySide6/PySide2/PySide QtCore is required to run GuiBridgeServer: {last_exc}"
    )


@dataclass
class _QueuedTask:
    method: str
    handler: Any
    params: dict[str, Any]
    done: threading.Event
    cancelled: threading.Event
    box: dict[str, Any]


def _write_session_file(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload).encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    mode = 0o600 if os.name == "posix" else 0o666
    fd = os.open(str(path), flags, mode)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
    except Exception:
        with contextlib.suppress(OSError):
            path.unlink()
        raise
    if os.name == "posix":
        with contextlib.suppress(OSError):
            os.chmod(path, 0o600)


def _read_bounded_line(rfile: Any, max_bytes: int = MAX_LINE_BYTES) -> bytes | None:
    raw = rfile.readline(max_bytes + 1)
    if not raw:
        return None
    if len(raw) > max_bytes:
        raise ValueError(f"RPC frame exceeds maximum length of {max_bytes} bytes.")
    return bytes(raw)


def _send_json(conn: socket.socket, payload: dict[str, Any]) -> None:
    encoded = (json.dumps(payload, allow_nan=False) + "\n").encode("utf-8")
    conn.sendall(encoded)


class GuiBridgeServer:
    """Thread-safe loopback server marshaling worker RPC calls onto FreeCAD's GUI thread."""

    def __init__(
        self,
        handlers: dict[str, Any],
        *,
        port: int = DEFAULT_PORT,
        session_file: Path | None = None,
        timer_factory: Callable[[Callable[[], None]], Any] | None = None,
        freecad_version: str | None = None,
        view_fit_callback: Callable[[], None] | None = None,
    ) -> None:
        self._handlers = handlers
        self._port = port
        self._session_file = session_file if session_file is not None else SESSION_FILE
        self._timer_factory = timer_factory
        self._freecad_version = freecad_version
        self._view_fit_callback = view_fit_callback
        self._token = secrets.token_hex(32)
        self._srv: socket.socket | None = None
        self._conn_lock = threading.Lock()
        self._active_conn: socket.socket | None = None
        self._running = False
        self._thread: threading.Thread | None = None
        self._tasks: queue.Queue[_QueuedTask] = queue.Queue()
        self._timer: Any = None
        self._cached_version = "unknown"

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def token(self) -> str:
        return self._token

    @property
    def port(self) -> int:
        return self._port

    def _resolve_freecad_version(self) -> str:
        if self._freecad_version is not None:
            return self._freecad_version
        try:
            import FreeCAD  # type: ignore[import-not-found]

            return ".".join(FreeCAD.Version()[:4])
        except Exception:
            return "unknown"

    def _fit_view(self) -> None:
        if self._view_fit_callback is not None:
            self._view_fit_callback()
            return
        with contextlib.suppress(Exception):
            import FreeCADGui  # type: ignore[import-not-found]

            FreeCADGui.SendMsgToActiveView("ViewFit")

    def start(self) -> tuple[int, Path]:
        if self._running:
            return self._port, self._session_file

        # Resolve Qt timer (or injectable factory) before binding socket so failures leave no leak.
        qt_core: Any = None
        if self._timer_factory is None:
            qt_core = _import_qt_core()

        self._cached_version = self._resolve_freecad_version()

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", self._port))
            srv.listen(1)
            srv.settimeout(1.0)
            self._port = int(srv.getsockname()[1])
            self._srv = srv
            self._running = True

            _write_session_file(
                self._session_file,
                {
                    "host": "127.0.0.1",
                    "port": self._port,
                    "token": self._token,
                    "pid": os.getpid(),
                },
            )

            if self._timer_factory is not None:
                self._timer = self._timer_factory(self._drain_gui_queue)
            else:
                timer = qt_core.QTimer()
                timer.timeout.connect(self._drain_gui_queue)
                timer.start(25)
                self._timer = timer

            self._thread = threading.Thread(target=self._accept_loop, daemon=True)
            self._thread.start()
            return self._port, self._session_file
        except Exception:
            self._running = False
            if self._timer is not None:
                with contextlib.suppress(Exception):
                    self._timer.stop()
                self._timer = None
            with contextlib.suppress(OSError):
                srv.close()
            self._srv = None
            self._unlink_own_session_file()
            raise

    def _unlink_own_session_file(self) -> None:
        if not self._session_file.is_file():
            return
        try:
            data = json.loads(self._session_file.read_text(encoding="utf-8"))
            stored_token = data.get("token") if isinstance(data, dict) else None
            if isinstance(stored_token, str) and secrets.compare_digest(
                stored_token.encode("utf-8"), self._token.encode("utf-8")
            ):
                self._session_file.unlink()
        except Exception:
            pass

    def stop(self) -> None:
        self._running = False
        if self._timer is not None:
            with contextlib.suppress(Exception):
                self._timer.stop()
            self._timer = None
        if self._srv is not None:
            with contextlib.suppress(OSError):
                self._srv.close()
            self._srv = None
        with self._conn_lock:
            active_conn = self._active_conn
            self._active_conn = None
        if active_conn is not None:
            with contextlib.suppress(OSError):
                active_conn.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                active_conn.close()

        while True:
            try:
                task = self._tasks.get_nowait()
            except queue.Empty:
                break
            task.cancelled.set()
            task.box["error"] = {
                "type": "ShutdownError",
                "message": "GUI bridge stopped before task executed.",
            }
            task.done.set()

        thread = self._thread
        self._thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5.0)

        self._unlink_own_session_file()

    def _drain_gui_queue(self) -> None:
        processed = 0
        while processed < MAX_TASKS_PER_TICK:
            try:
                task = self._tasks.get_nowait()
            except queue.Empty:
                break
            if task.cancelled.is_set():
                task.done.set()
                continue
            processed += 1
            try:
                task.box["result"] = task.handler(task.params)
                if _is_mutating_method(task.method):
                    self._fit_view()
            except Exception as exc:
                task.box["error"] = {
                    "type": exc.__class__.__name__,
                    "message": str(exc),
                    "traceback": traceback.format_exc(),
                }
            finally:
                task.done.set()

    def _accept_loop(self) -> None:
        srv = self._srv
        if srv is None:
            return
        while self._running:
            try:
                conn, _addr = srv.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with self._conn_lock:
                self._active_conn = conn
            try:
                self._handle_client(conn)
            finally:
                with self._conn_lock:
                    if self._active_conn is conn:
                        self._active_conn = None
                with contextlib.suppress(OSError):
                    conn.close()

    def _handle_client(self, conn: socket.socket) -> None:
        rfile = conn.makefile("rb")
        try:
            conn.settimeout(AUTH_TIMEOUT_S)
            try:
                auth_raw = _read_bounded_line(rfile)
                if not auth_raw:
                    return
                auth = json.loads(auth_raw.decode("utf-8"))
            except Exception:
                return
            if not isinstance(auth, dict) or auth.get("type") != "auth":
                return
            auth_token = auth.get("token")
            if not isinstance(auth_token, str):
                return
            if not secrets.compare_digest(auth_token.encode("utf-8"), self._token.encode("utf-8")):
                return

            hello = {
                "type": "hello",
                "token": self._token,
                "freecad_version": self._cached_version,
                "python_version": sys.version,
                "workbenches": {},
            }
            _send_json(conn, hello)
            conn.settimeout(READ_TIMEOUT_S)

            while self._running:
                try:
                    raw_line = _read_bounded_line(rfile)
                except ValueError as exc:
                    _send_json(
                        conn,
                        {
                            "id": None,
                            "error": {"type": "ParseError", "message": str(exc)},
                        },
                    )
                    return
                except OSError:
                    return
                if raw_line is None:
                    return
                line_str = raw_line.strip()
                if not line_str:
                    continue

                try:
                    req = json.loads(line_str.decode("utf-8"))
                    if not isinstance(req, dict):
                        raise ValueError("RPC request frame must be a JSON object.")
                except Exception as exc:
                    _send_json(
                        conn,
                        {
                            "id": None,
                            "error": {
                                "type": "ParseError",
                                "message": f"Invalid JSON-RPC request: {exc}",
                            },
                        },
                    )
                    continue

                req_id = req.get("id")
                method = req.get("method")
                if not isinstance(method, str) or not method:
                    _send_json(
                        conn,
                        {
                            "id": req_id,
                            "error": {
                                "type": "InvalidRequest",
                                "message": "RPC method must be a non-empty string.",
                            },
                        },
                    )
                    continue

                params_raw = req.get("params")
                if params_raw is None:
                    params: dict[str, Any] = {}
                elif isinstance(params_raw, dict):
                    params = params_raw
                else:
                    _send_json(
                        conn,
                        {
                            "id": req_id,
                            "error": {
                                "type": "InvalidParams",
                                "message": "RPC params must be a JSON object.",
                            },
                        },
                    )
                    continue

                handler = self._handlers.get(method)
                if handler is None:
                    resp: dict[str, Any] = {
                        "id": req_id,
                        "error": {
                            "type": "MethodNotFound",
                            "message": f"Unknown RPC method: {method}",
                        },
                    }
                else:
                    done = threading.Event()
                    cancelled = threading.Event()
                    box: dict[str, Any] = {}
                    self._tasks.put(_QueuedTask(method, handler, params, done, cancelled, box))
                    completed = done.wait(timeout=TASK_TIMEOUT_S)
                    if not completed:
                        cancelled.set()
                        resp = {
                            "id": req_id,
                            "error": {
                                "type": "TimeoutError",
                                "message": f"GUI thread timed out executing '{method}'.",
                            },
                        }
                    elif "error" in box:
                        resp = {"id": req_id, "error": box["error"]}
                    elif "result" in box:
                        resp = {"id": req_id, "result": box["result"]}
                    else:
                        resp = {
                            "id": req_id,
                            "error": {
                                "type": "InternalError",
                                "message": (
                                    f"Task for '{method}' completed without result or error."
                                ),
                            },
                        }

                try:
                    _send_json(conn, resp)
                except ValueError as ser_exc:
                    _send_json(
                        conn,
                        {
                            "id": req_id,
                            "error": {
                                "type": "SerializationError",
                                "message": f"Failed to serialize RPC response: {ser_exc}",
                            },
                        },
                    )
        except OSError:
            pass
        finally:
            with contextlib.suppress(OSError):
                rfile.close()

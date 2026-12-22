"""Persistent authenticated loopback JSON-RPC bridge to headless FreeCADCmd."""

from __future__ import annotations

import atexit
import contextlib
import math
import os
import secrets
import socket
import subprocess
import threading
from collections import deque
from pathlib import Path
from typing import IO, Any, Self

from pydantic import ValidationError

from automaton_freecad.discovery import FreeCADInstallation, discover_freecad_cmd
from automaton_freecad.protocol import BridgeError, RpcRequest, RpcResponse, WorkerHello

WORKER_SCRIPT = Path(__file__).resolve().parent / "worker" / "freecad_worker.py"
DEFAULT_STARTUP_TIMEOUT_S = 30.0
DEFAULT_REQUEST_TIMEOUT_S = 60.0
MAX_LOG_LINES = 200


class FreeCADBridge:
    """Manages a long-lived FreeCADCmd subprocess over loopback TCP."""

    def __init__(
        self,
        freecad_cmd: str | Path | None = None,
        *,
        startup_timeout_s: float = DEFAULT_STARTUP_TIMEOUT_S,
        request_timeout_s: float = DEFAULT_REQUEST_TIMEOUT_S,
    ) -> None:
        self._explicit_cmd = str(freecad_cmd) if freecad_cmd is not None else None
        self._startup_timeout_s = startup_timeout_s
        self._request_timeout_s = request_timeout_s

        self._lock = threading.RLock()
        self._installation: FreeCADInstallation | None = None
        self._proc: subprocess.Popen[str] | None = None
        self._sock: socket.socket | None = None
        self._rfile: IO[str] | None = None
        self._hello: WorkerHello | None = None
        self._next_id = 1
        self._stdout_tail: deque[str] = deque(maxlen=MAX_LOG_LINES)
        self._stderr_tail: deque[str] = deque(maxlen=MAX_LOG_LINES)
        self._atexit_registered = False

    @property
    def worker_pid(self) -> int | None:
        with self._lock:
            return self._proc.pid if self._proc is not None and self._proc.poll() is None else None

    @property
    def hello(self) -> WorkerHello | None:
        with self._lock:
            return self._hello

    @property
    def installation(self) -> FreeCADInstallation | None:
        with self._lock:
            return self._installation

    def stdout_tail(self) -> list[str]:
        with self._lock:
            return list(self._stdout_tail)

    def stderr_tail(self) -> list[str]:
        with self._lock:
            return list(self._stderr_tail)

    def is_alive(self) -> bool:
        with self._lock:
            return (
                self._proc is not None
                and self._proc.poll() is None
                and self._sock is not None
                and self._rfile is not None
            )

    def _drain_stream(self, stream: IO[str] | None, target: deque[str]) -> None:
        if stream is None:
            return
        try:
            for line in stream:
                target.append(line.rstrip("\r\n"))
        except Exception:
            pass

    def ensure_started(self) -> WorkerHello:
        """Start the persistent FreeCADCmd worker if not already running and healthy."""
        with self._lock:
            if self.is_alive() and self._hello is not None:
                return self._hello

            self._cleanup_locked(send_shutdown=False)
            installation = discover_freecad_cmd(self._explicit_cmd)
            if installation is None:
                raise BridgeError(
                    "FreeCADCmd executable not found. Install FreeCAD 1.x/26.x or set "
                    "AUTOMATON_FREECAD_BIN to the path of FreeCADCmd."
                )
            if not WORKER_SCRIPT.is_file():
                raise BridgeError(f"Worker script missing: {WORKER_SCRIPT}")

            self._installation = installation
            self._stdout_tail.clear()
            self._stderr_tail.clear()

            token = secrets.token_hex(32)
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                srv.bind(("127.0.0.1", 0))
                srv.listen(1)
                srv.settimeout(self._startup_timeout_s)
                host, port = srv.getsockname()

                env = os.environ.copy()
                env["AUTOMATON_FREECAD_HOST"] = host
                env["AUTOMATON_FREECAD_PORT"] = str(port)
                env["AUTOMATON_FREECAD_TOKEN"] = token

                proc = subprocess.Popen(
                    [str(installation.cmd_path), str(WORKER_SCRIPT)],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                self._proc = proc

                threading.Thread(
                    target=self._drain_stream,
                    args=(proc.stdout, self._stdout_tail),
                    daemon=True,
                ).start()
                threading.Thread(
                    target=self._drain_stream,
                    args=(proc.stderr, self._stderr_tail),
                    daemon=True,
                ).start()

                conn, _addr = srv.accept()
                conn.settimeout(self._startup_timeout_s)
                rfile = conn.makefile("r", encoding="utf-8", newline="\n")
                hello_line = rfile.readline()
                if not hello_line:
                    raise BridgeError(self._format_exit_error("Worker closed before handshake"))

                hello = WorkerHello.model_validate_json(hello_line)
                if not secrets.compare_digest(hello.token, token):
                    with contextlib.suppress(OSError):
                        rfile.close()
                    with contextlib.suppress(OSError):
                        conn.close()
                    raise BridgeError("Worker handshake authentication token mismatch.")

                conn.settimeout(self._request_timeout_s)
                self._sock = conn
                self._rfile = rfile
                self._hello = hello

                if not self._atexit_registered:
                    atexit.register(self.close)
                    self._atexit_registered = True

                return hello
            except BridgeError:
                self._cleanup_locked(send_shutdown=False)
                raise
            except TimeoutError as exc:
                msg = self._format_exit_error(
                    f"Timed out waiting for FreeCADCmd worker handshake after "
                    f"{self._startup_timeout_s:.1f}s"
                )
                self._cleanup_locked(send_shutdown=False)
                raise BridgeError(msg) from exc
            except Exception as exc:
                msg = self._format_exit_error(f"Failed to start FreeCADCmd worker: {exc}")
                self._cleanup_locked(send_shutdown=False)
                raise BridgeError(msg) from exc
            finally:
                srv.close()

    def _format_exit_error(self, prefix: str) -> str:
        tail = list(self._stderr_tail)[-10:] or list(self._stdout_tail)[-10:]
        if tail:
            return f"{prefix}. Worker output tail: {' | '.join(tail)}"
        return prefix

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> Any:
        """Invoke an RPC method on the persistent worker, auto-starting on demand."""
        with self._lock:
            self.ensure_started()
            assert self._sock is not None and self._rfile is not None

            req_id = self._next_id
            self._next_id += 1
            request = RpcRequest(id=req_id, method=method, params=params or {})
            payload = (request.model_dump_json() + "\n").encode("utf-8")

            effective_timeout = timeout_s if timeout_s is not None else self._request_timeout_s
            if not math.isfinite(effective_timeout) or effective_timeout <= 0.0:
                raise BridgeError(
                    f"RPC timeout must be finite and positive (got {effective_timeout})."
                )
            self._sock.settimeout(effective_timeout)
            try:
                self._sock.sendall(payload)
                resp_line = self._rfile.readline()
            except OSError as exc:
                msg = self._format_exit_error(f"IPC error during '{method}': {exc}")
                self._cleanup_locked(send_shutdown=False)
                raise BridgeError(msg) from exc

            if not resp_line:
                msg = self._format_exit_error(f"Worker terminated during '{method}'")
                self._cleanup_locked(send_shutdown=False)
                raise BridgeError(msg)

            try:
                response = RpcResponse.model_validate_json(resp_line)
            except ValidationError as exc:
                self._cleanup_locked(send_shutdown=False)
                raise BridgeError(
                    f"Malformed RPC response from worker during '{method}': {exc}"
                ) from exc
            if response.id != req_id:
                self._cleanup_locked(send_shutdown=False)
                raise BridgeError(
                    f"RPC id mismatch for '{method}': expected {req_id}, got {response.id}."
                )
            if response.error is not None:
                raise BridgeError(
                    f"{response.error.type}: {response.error.message}",
                    error_type=response.error.type,
                    remote_traceback=response.error.traceback,
                )
            return response.result

    def close(self) -> None:
        """Gracefully shut down the FreeCADCmd worker and release socket resources."""
        with self._lock:
            self._cleanup_locked(send_shutdown=True)
            if self._atexit_registered:
                atexit.unregister(self.close)
                self._atexit_registered = False

    def _cleanup_locked(self, *, send_shutdown: bool) -> None:
        sock = self._sock
        rfile = self._rfile
        proc = self._proc

        self._sock = None
        self._rfile = None
        self._proc = None
        self._hello = None

        if send_shutdown and sock is not None and rfile is not None and proc is not None:
            try:
                req = RpcRequest(id=self._next_id, method="shutdown")
                self._next_id += 1
                sock.settimeout(3.0)
                sock.sendall((req.model_dump_json() + "\n").encode("utf-8"))
                rfile.readline()
            except OSError:
                pass

        if rfile is not None:
            with contextlib.suppress(OSError):
                rfile.close()
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.close()

        if proc is not None:
            if proc.poll() is None:
                try:
                    proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        proc.wait(timeout=5.0)
            if proc.stdout is not None:
                with contextlib.suppress(OSError):
                    proc.stdout.close()
            if proc.stderr is not None:
                with contextlib.suppress(OSError):
                    proc.stderr.close()

    def __enter__(self) -> Self:
        self.ensure_started()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

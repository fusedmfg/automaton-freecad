"""Cross-platform discovery of the FreeCADCmd executable."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ENV_FREECAD_BIN = "AUTOMATON_FREECAD_BIN"


@dataclass(frozen=True, slots=True)
class FreeCADInstallation:
    """Resolved location and metadata for a FreeCADCmd binary."""

    cmd_path: Path
    source: str
    version: str | None = None


def _version_sort_key(path: Path) -> tuple[int, ...]:
    """Extract numeric version tokens from a path for newest-first sorting."""
    nums = [int(m) for m in re.findall(r"\d+", path.as_posix())]
    return tuple(nums) if nums else (0,)


def _platform_candidates(platform: str | None = None) -> list[Path]:
    """Return standard FreeCADCmd install locations for the current platform."""
    plat = platform or sys.platform
    candidates: list[Path] = []

    if plat == "win32":
        roots: list[Path] = []
        for env_key in ("ProgramFiles", "ProgramW6432"):
            val = os.environ.get(env_key)
            if val:
                roots.append(Path(val))
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            roots.append(Path(local_app_data) / "Programs")

        found: list[Path] = []
        for root in roots:
            if not root.is_dir():
                continue
            for entry in root.glob("FreeCAD*"):
                exe = entry / "bin" / "FreeCADCmd.exe"
                if exe.is_file():
                    found.append(exe)
        candidates.extend(sorted(set(found), key=_version_sort_key, reverse=True))
    elif plat == "darwin":
        mac_paths = [
            Path("/Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd"),
            Path("/Applications/FreeCAD.app/Contents/Resources/bin/FreeCADCmd"),
            Path.home() / "Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd",
        ]
        candidates.extend(mac_paths)
    else:
        linux_paths = [
            Path("/usr/bin/freecadcmd"),
            Path("/usr/bin/FreeCADCmd"),
            Path("/usr/local/bin/freecadcmd"),
            Path("/usr/local/bin/FreeCADCmd"),
            Path("/snap/bin/freecad.cmd"),
        ]
        candidates.extend(linux_paths)

    return candidates


def probe_freecad_version(cmd_path: Path, timeout_s: float = 10.0) -> str | None:
    """Invoke ``FreeCADCmd --version`` and return the first non-empty line, if available."""
    try:
        completed = subprocess.run(
            [str(cmd_path), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    output = (completed.stdout or "") + "\n" + (completed.stderr or "")
    for line in output.splitlines():
        cleaned = line.strip()
        if cleaned:
            return cleaned
    return None


def discover_freecad_cmd(
    explicit_path: str | None = None,
    *,
    probe_version: bool = False,
) -> FreeCADInstallation | None:
    """Locate ``FreeCADCmd`` using explicit override, env var, PATH, then standard install dirs."""
    checked: list[tuple[str, str]] = []
    if explicit_path:
        checked.append((explicit_path, "explicit"))
    env_override = os.environ.get(ENV_FREECAD_BIN)
    if env_override:
        checked.append((env_override, f"env:{ENV_FREECAD_BIN}"))

    for raw_path, source in checked:
        candidate = Path(raw_path).expanduser()
        if candidate.is_file():
            resolved = candidate.resolve()
            version = probe_freecad_version(resolved) if probe_version else None
            return FreeCADInstallation(cmd_path=resolved, source=source, version=version)
        return None

    for exe_name in ("FreeCADCmd", "freecadcmd", "FreeCADCmd.exe"):
        found = shutil.which(exe_name)
        if found:
            resolved = Path(found).resolve()
            version = probe_freecad_version(resolved) if probe_version else None
            return FreeCADInstallation(cmd_path=resolved, source="PATH", version=version)

    for candidate in _platform_candidates():
        if candidate.is_file():
            resolved = candidate.resolve()
            version = probe_freecad_version(resolved) if probe_version else None
            return FreeCADInstallation(cmd_path=resolved, source="standard_dir", version=version)

    return None

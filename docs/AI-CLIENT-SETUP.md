# Installing & Using Automaton-FreeCAD Across Major AI Clients

This guide covers installing **Automaton-FreeCAD** (`automaton-freecad`), verifying your local **FreeCAD 1.x / 26.x** environment, connecting any major MCP-compatible AI client (Claude, Cursor, VS Code Copilot, Windsurf, OpenAI Codex / Agents SDK, and Google Gemini), and optionally attaching to the **Live GUI Addon** (`addon/AutomatonFreeCAD`) so you can watch models build interactively in the 3D viewport.

---

## 1. Prerequisites & Verification

### Requirements
- **FreeCAD 1.x / 26.x**: [https://www.freecad.org/downloads.php](https://www.freecad.org/downloads.php) (Windows, macOS, or Linux)
- **Python 3.11+** or **[`uv`](https://docs.astral.sh/uv/)** (recommended for zero-install `uvx automaton-freecad`)

### Option A — Zero-Install with `uvx` (Recommended)

Verify FreeCAD discovery and run a live worker handshake + ping:

```bash
uvx automaton-freecad --version
uvx automaton-freecad doctor
```

Expected output ends with:

```text
[PASS] FreeCADCmd found (standard_dir): ...
[PASS] Worker handshake: FreeCAD 26.3.x (...) in ... ms (ping ... ms)
[PASS] Workbenches available: Assembly, Mesh, MeshPart, Part, PartDesign, Sketcher, TechDraw
[PASS] Temp directory writable: ...
--------------------------------------------------------
All critical checks passed.
```

> **Linux AppImage tip:** If you use the official FreeCAD AppImage rather than a system package, extract it once and point `AUTOMATON_FREECAD_BIN` at the bundled `freecadcmd` binary:
>
> ```bash
> ./FreeCAD_26.3-Linux-x86_64.AppImage --appimage-extract
> export AUTOMATON_FREECAD_BIN="$PWD/squashfs-root/usr/bin/freecadcmd"
> uvx automaton-freecad doctor
> ```

### Option B — Local Package or Source Checkout

```bash
# PyPI install into an active environment
pip install automaton-freecad

# Or editable install from a cloned repository
git clone https://github.com/fusedmfg/automaton-freecad.git
cd automaton-freecad
uv sync --group dev
uv run automaton-freecad doctor
```

---

## 2. One-Command Config Generator

`automaton-freecad` can print ready-to-paste MCP client configuration snippets for five clients:

```bash
uvx automaton-freecad configure claude     # Claude Desktop / Claude Code style
uvx automaton-freecad configure cursor     # Cursor mcp.json
uvx automaton-freecad configure vscode     # VS Code / GitHub Copilot mcp.json
uvx automaton-freecad configure windsurf   # Windsurf mcp_config.json
uvx automaton-freecad configure codex      # OpenAI Codex CLI config.toml
```

Add `--local` to emit your current local executable (`automaton-freecad` or `python -m automaton_freecad`) instead of `uvx automaton-freecad`:

```bash
uvx automaton-freecad configure vscode --local
```

---

## 3. Client-by-Client Configuration

All snippets below launch **headless mode** by default (zero GUI setup required). To attach to the optional FreeCAD Live GUI Addon instead, see [Section 4](#4-live-gui-mode-walkthrough-addonautomatonfreecad) and add `"AUTOMATON_FREECAD_MODE": "gui"` under `env`.

### A. Anthropic Claude

#### Claude Desktop
Edit your Claude Desktop config file:
- **Windows:** `%APPDATA%\Claude\claude_desktop_config.json`
- **macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`
- **Linux:** `~/.config/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "automaton-freecad": {
      "command": "uvx",
      "args": [
        "automaton-freecad"
      ]
    }
  }
}
```

Restart Claude Desktop. You should see **65 tools** registered under the MCP tools menu.

#### Claude Code CLI
```bash
claude mcp add automaton-freecad -- uvx automaton-freecad
claude mcp list
```

### B. Cursor

Create `.cursor/mcp.json` in your workspace (or edit `~/.cursor/mcp.json` globally):

```json
{
  "mcpServers": {
    "automaton-freecad": {
      "command": "uvx",
      "args": [
        "automaton-freecad"
      ]
    }
  }
}
```

### C. VS Code & GitHub Copilot

Create `.vscode/mcp.json` in your workspace (or run **MCP: Open User Configuration** from the Command Palette):

```json
{
  "servers": {
    "automaton-freecad": {
      "type": "stdio",
      "command": "uvx",
      "args": [
        "automaton-freecad"
      ]
    }
  }
}
```

Open **GitHub Copilot Chat**, switch to **Agent** mode, and open the **Tools** picker to confirm `automaton-freecad` is enabled.

### D. Windsurf

Edit `~/.codeium/windsurf/mcp_config.json`:

```json
{
  "mcpServers": {
    "automaton-freecad": {
      "command": "uvx",
      "args": [
        "automaton-freecad"
      ]
    }
  }
}
```

### E. OpenAI Codex CLI & Agents SDK

#### Codex CLI (`~/.codex/config.toml`)
```toml
[mcp_servers.automaton-freecad]
command = "uvx"
args = ["automaton-freecad"]
```

#### OpenAI Agents SDK (Python)
```python
from agents import Agent, Runner
from agents.mcp import MCPServerStdio

async with MCPServerStdio(
    params={
        "command": "uvx",
        "args": ["automaton-freecad"],
    }
) as cad_mcp:
    agent = Agent(
        name="CAD Engineer",
        instructions="Design parametric parts in FreeCAD using the typed MCP tools.",
        mcp_servers=[cad_mcp],
    )
    result = await Runner.run(
        agent,
        "Create a 60x40x20 mm box driven by an App::VarSet Params object, then export STEP.",
    )
    print(result.final_output)
```

### F. Google Gemini

#### Gemini CLI (`~/.gemini/settings.json`)
```json
{
  "mcpServers": {
    "automaton-freecad": {
      "command": "uvx",
      "args": [
        "automaton-freecad"
      ]
    }
  }
}
```

Verify inside Gemini CLI with `/mcp`.

#### Google Antigravity (`mcp_config.json`)
Open **MCP Servers → Manage MCP Servers → View raw config** and add:

```json
{
  "mcpServers": {
    "automaton-freecad": {
      "command": "uvx",
      "args": [
        "automaton-freecad"
      ]
    }
  }
}
```

#### Google ADK (Python)
```python
from google.adk.tools.mcp_tool.mcp_toolset import MCPToolset, StdioServerParameters

tools, exit_stack = await MCPToolset.from_server(
    connection_params=StdioServerParameters(
        command="uvx",
        args=["automaton-freecad"],
    )
)
```

---

## 4. Live GUI Mode Walkthrough (`addon/AutomatonFreeCAD`)

By default, `automaton-freecad` spawns a persistent headless `FreeCADCmd` worker. Install the optional workbench addon if you want AI tool calls executed live inside FreeCAD's 3D viewport with automatic `ViewFit` after mutating operations.

### Step 1 — Install the Addon into FreeCAD's `Mod/` Directory

Copy or symlink `addon/AutomatonFreeCAD` from this repository into your FreeCAD user `Mod/` folder:

| OS | Destination Path |
| :--- | :--- |
| **Windows** | `%APPDATA%\FreeCAD\Mod\AutomatonFreeCAD` |
| **macOS** | `~/Library/Application Support/FreeCAD/Mod/AutomatonFreeCAD` |
| **Linux** | `~/.local/share/FreeCAD/Mod/AutomatonFreeCAD` |

> **Worker module resolution:** When FreeCAD starts the bridge, `InitGui.py` imports `automaton_freecad.worker.freecad_worker` if the package is installed inside FreeCAD's Python environment, or automatically falls back to `<repo>/src/automaton_freecad/worker` when symlinked/copied in place from a repository checkout. If you copy the addon directory standalone outside the repo, install `automaton-freecad` into FreeCAD's bundled Python or keep a symlink to the checkout.

### Step 2 — Start the Bridge Inside FreeCAD GUI

1. Restart **FreeCAD**.
2. Switch to the **Automaton FreeCAD** workbench from the workbench selector.
3. Click **Start Automaton Bridge** in the **Automaton** toolbar (or menu).
4. Check the Report View for:
   ```text
   [AutomatonFreeCAD] Bridge listening on 127.0.0.1:17845 (<home>/.automaton-freecad/gui-session.json)
   ```

The bridge binds strictly to loopback (`127.0.0.1:17845`), generates a fresh 256-bit per-session bearer token, writes it to `~/.automaton-freecad/gui-session.json` (mode `0600` on POSIX), and marshals all RPC calls onto FreeCAD's Qt main thread on a 25 ms `QTimer` tick.

### Step 3 — Point Your AI Client to GUI Mode

Add `"AUTOMATON_FREECAD_MODE": "gui"` to your MCP server's `env` block. Example for Claude / Cursor / Windsurf:

```json
{
  "mcpServers": {
    "automaton-freecad": {
      "command": "uvx",
      "args": [
        "automaton-freecad"
      ],
      "env": {
        "AUTOMATON_FREECAD_MODE": "gui"
      }
    }
  }
}
```

Or run directly from a shell:

```bash
# POSIX (macOS / Linux)
AUTOMATON_FREECAD_MODE=gui uvx automaton-freecad

# PowerShell (Windows)
$env:AUTOMATON_FREECAD_MODE = "gui"
uvx automaton-freecad
```

Call `cad_status` from your AI client to confirm it attached to the running GUI instance. When you close the MCP client, **your FreeCAD GUI window stays open**.

### Step 4 — Stop the Bridge Cleanly

Click **Stop Automaton Bridge** in the **Automaton** toolbar (or simply close FreeCAD — the addon unlinks its own session file on exit). Remove `AUTOMATON_FREECAD_MODE=gui` from your client config to return to headless mode.

---

## 5. Environment Variables Reference

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `AUTOMATON_FREECAD_BIN` | *(auto-discovered)* | Explicit path to `FreeCADCmd` / `freecadcmd`. Highest priority before `PATH` and OS standard directories. |
| `AUTOMATON_FREECAD_MODE` | `headless` | Set to `gui` to connect to the live GUI addon via `~/.automaton-freecad/gui-session.json`. |
| `AUTOMATON_FREECAD_GUI_PORT` | *(from session file)* | Explicit loopback TCP port (`1..65535`) for GUI mode. Must be paired with `AUTOMATON_FREECAD_GUI_TOKEN`. |
| `AUTOMATON_FREECAD_GUI_TOKEN` | *(from session file)* | Explicit bearer token for GUI mode. Must be paired with `AUTOMATON_FREECAD_GUI_PORT`. |

*(For CI/development tests only, `AUTOMATON_FREECAD_LIVE_TESTS=1` turns skipped live tests into required failures if `FreeCADCmd` is missing.)*

---

## 6. Starter Prompts

Once connected, try one of these prompts:

1. **Parametric `App::VarSet` part:**
   > Create a new document and an `App::VarSet` named `Params` with `Length=80 mm`, `Width=50 mm`, and `Height=12 mm`. Build a box bound to `Params`, add a centered Ø10 mm through hole, resize `Height` to `20 mm`, and report the updated mass properties.
2. **ISO gear + 2D drawing:**
   > Create an ISO 53 spur gear with 24 teeth, module 2.0 mm, face width 12 mm, 10 mm bore, and DIN 6885 keyway. Generate a 2D TechDraw `A3_Landscape` drawing with front, top, and isometric views and export it to `gear.pdf`.
3. **Import, inspect, and split:**
   > Import `bracket.step` as a `PartDesign::Body`, inspect its bounding box and face count, split it across `RightYZ` at `offset_mm=20`, and export the positive half to `bracket_half.step`.

---

## 7. Troubleshooting

| Symptom | Fix |
| :--- | :--- |
| `FreeCADCmd not found` | Install FreeCAD 1.x / 26.x, or set `AUTOMATON_FREECAD_BIN` in your MCP client's `env` block to the full path of `FreeCADCmd.exe` (Windows) or `freecadcmd` (macOS/Linux). |
| Linux AppImage fails to run `FreeCADCmd` | Extract the AppImage with `--appimage-extract` and point `AUTOMATON_FREECAD_BIN` at `squashfs-root/usr/bin/freecadcmd`. |
| `AUTOMATON_FREECAD_MODE=gui set, but session file not found` | Launch FreeCAD GUI, switch to the **Automaton FreeCAD** workbench, and click **Start Automaton Bridge** before calling MCP tools. |
| `Partial GUI bridge env configuration` | Set **both** `AUTOMATON_FREECAD_GUI_PORT` and `AUTOMATON_FREECAD_GUI_TOKEN`, or remove both and use `AUTOMATON_FREECAD_MODE=gui` with the session file. |
| `Invalid variable/object name` errors | FreeCAD silently rewrites spaces/punctuation in object names; use ASCII identifiers matching `^[A-Za-z_][A-Za-z0-9_]*$`. Use `cad_rename_feature` for human-readable labels. |
| Need to confirm which mode is active | Run `cad_status` — headless mode reports a live `worker_pid` and discovered `freecad_cmd_path`, while GUI mode connects without spawning `FreeCADCmd`. |
| More details on the addon | See [addon/AutomatonFreeCAD/README.md](../addon/AutomatonFreeCAD/README.md). |

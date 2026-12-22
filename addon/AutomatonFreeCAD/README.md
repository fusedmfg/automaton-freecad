# AutomatonFreeCAD GUI Addon (Optional Live Mode)

By default, **automaton-freecad** runs zero-config in headless mode via `FreeCADCmd`.  
If you want to watch AI-driven CAD operations build interactively inside FreeCAD's 3D viewport:

1. Copy or symlink `addon/AutomatonFreeCAD` into your FreeCAD `Mod/` directory:
   - **Windows:** `%APPDATA%\FreeCAD\Mod\AutomatonFreeCAD`
   - **macOS:** `~/Library/Application Support/FreeCAD/Mod/AutomatonFreeCAD`
   - **Linux:** `~/.local/share/FreeCAD/Mod/AutomatonFreeCAD`
2. Restart FreeCAD, switch to the **Automaton FreeCAD** workbench, and click **Start Automaton Bridge**.
3. The addon writes a private session token to `~/.automaton-freecad/gui-session.json` and listens on `127.0.0.1:17845`.
4. Launch the MCP server with:
   ```bash
   AUTOMATON_FREECAD_MODE=gui uvx automaton-freecad
   ```
   When you close the MCP client, your FreeCAD GUI window remains open.

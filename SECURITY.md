# Security Policy

## Supported Versions

Only the latest preview/alpha/release of **Automaton-FreeCAD** (`0.1.0a*` / latest tag) is actively supported with security updates.

## Security Model & Scope

Automaton-FreeCAD is a **local-only cross-platform stdio MCP server** that automates a locally installed FreeCAD (`FreeCADCmd`) process over an authenticated loopback TCP socket (`127.0.0.1` on an ephemeral port using a per-session 256-bit random bearer token passed via environment variable). It does not expose network listeners to external interfaces, upload CAD geometry to external servers, or redistribute FreeCAD binaries.

Because MCP tools read/write local CAD files and invoke FreeCAD APIs on behalf of the user's AI client, please report any of the following privately:
- Path traversal or unintended file overwrite/deletion outside caller-specified paths
- Command injection, unsafe deserialization, or arbitrary code execution via malformed CAD/JSON inputs
- IPC authentication bypass or token leakage
- Supply-chain or dependency vulnerabilities

## Privacy Policy

**Automaton-FreeCAD** is a 100% local stdio Model Context Protocol (MCP) server. It collects no telemetry, analytics, crash reports, or CAD geometry, and makes no outbound network connections.

## Reporting a Vulnerability

**Please do not open a public GitHub issue for security vulnerabilities.**

Instead, report vulnerabilities privately via **GitHub Private Vulnerability Reporting** (`Security` tab → `Report a vulnerability` on [fusedmfg/automaton-freecad](https://github.com/fusedmfg/automaton-freecad/security/advisories/new)).

You can expect an initial acknowledgement within **72 hours** and coordinated disclosure once a fix is verified and released.

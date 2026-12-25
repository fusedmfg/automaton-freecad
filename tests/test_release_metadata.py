"""Unit tests validating PEP 440 version sync, server.json schema, and release workflow."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from automaton_freecad import __version__

ROOT = Path(__file__).resolve().parent.parent
_PEP440_RE = re.compile(r"^(?:\d+!)?\d+(?:\.\d+)*(?:(?:a|b|rc)\d+)?(?:\.post\d+)?(?:\.dev\d+)?$")


def test_version_synchronized_across_metadata() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    server_json = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))

    py_ver = pyproject["project"]["version"]
    assert _PEP440_RE.match(py_ver), f"Version is not valid PEP 440: {py_ver}"
    assert py_ver == __version__
    assert py_ver == server_json["version"]
    assert py_ver == server_json["packages"][0]["version"]


def test_server_json_mcp_registry_contract() -> None:
    server_json = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    assert server_json["$schema"].startswith("https://static.modelcontextprotocol.io/schemas/")
    assert server_json["name"] == "io.github.fusedmfg/automaton-freecad"
    assert server_json["repository"]["url"] == "https://github.com/fusedmfg/automaton-freecad"
    assert server_json["repository"]["source"] == "github"
    pkg = server_json["packages"][0]
    assert pkg["registryType"] == "pypi"
    assert pkg["identifier"] == "automaton-freecad"
    assert pkg["transport"]["type"] == "stdio"
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"mcp-name: {server_json['name']}" in readme, (
        f"README.md missing Official MCP Registry marker 'mcp-name: {server_json['name']}'"
    )


def test_release_workflow_contains_oidc_slsa_and_registry_steps() -> None:
    wf_path = ROOT / ".github" / "workflows" / "release.yml"
    assert wf_path.is_file(), "Missing .github/workflows/release.yml"
    text = wf_path.read_text(encoding="utf-8")
    for token in (
        "hygiene-guard:",
        "pypa/gh-action-pypi-publish@release/v1",
        "actions/attest-build-provenance@v4",
        "softprops/action-gh-release@v2",
        "sha256sum -c",
        "rm -f dist/SHA256SUMS.txt",
        "MCP_PUBLISHER_SHA256",
        "validate server.json",
        "login github-oidc",
        '"${PUB_BIN}" publish',
        "id-token: write",
        "attestations: write",
        "SHA256SUMS.txt",
        "environment:",
    ):
        assert token in text, f"release.yml missing expected token: {token}"

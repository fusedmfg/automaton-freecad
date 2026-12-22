"""Unit tests verifying MCPServer registration of all Phase 1 Batch 1 tools."""

from __future__ import annotations

import asyncio

from automaton_freecad.server import create_server

EXPECTED_TOOLS = {
    "cad_status",
    "cad_new_document",
    "cad_open_document",
    "cad_save_document",
    "cad_list_documents",
    "cad_close_document",
    "cad_create_datum_plane",
    "cad_create_sketch",
    "cad_list_sketches",
    "cad_extrude_box",
    "cad_export_model",
    "cad_list_features",
    "cad_query_faces",
    "cad_query_edges",
    "cad_get_mass_properties",
    "cad_get_bounding_box",
    "cad_check_geometry",
}


def test_create_server_registers_all_expected_tools() -> None:
    server = create_server()
    tools = asyncio.run(server.list_tools())
    registered = {t.name for t in tools}
    assert registered == EXPECTED_TOOLS

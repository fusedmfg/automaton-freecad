"""Live headless FreeCAD integration tests for Phase 4 cad_import_model (STEP/BREP/STL/3MF)."""

from __future__ import annotations

import math
import os
import subprocess
import zipfile
from pathlib import Path

import pytest

from automaton_freecad.bridge import FreeCADBridge
from automaton_freecad.discovery import discover_freecad_cmd
from automaton_freecad.protocol import (
    BridgeError,
    DocumentSummary,
    ExportModelResult,
    ExtrudeBoxResult,
    FeatureOperationResult,
    FeatureSummary,
    ImportModelResult,
    MassPropertiesResult,
    SaveDocumentResult,
)


def _require_freecad() -> None:
    inst = discover_freecad_cmd()
    live_required = os.environ.get("AUTOMATON_FREECAD_LIVE_TESTS") == "1"
    if inst is None:
        if live_required:
            pytest.fail("AUTOMATON_FREECAD_LIVE_TESTS=1 is set, but FreeCADCmd could not be found.")
        pytest.skip("FreeCADCmd not installed (set AUTOMATON_FREECAD_LIVE_TESTS=1 to require).")


@pytest.mark.live_freecad
def test_import_step_brep_and_multisolid_roundtrip(tmp_path: Path) -> None:
    _require_freecad()
    inst = discover_freecad_cmd()
    assert inst is not None

    multi_step = tmp_path / "multi.step"
    setup_script = tmp_path / "setup_multi_step.py"
    setup_script.write_text(
        f"""
import FreeCAD as App, Part
b1 = Part.makeBox(40.0, 30.0, 20.0)
b2 = Part.makeBox(10.0, 10.0, 10.0, App.Vector(60.0, 0.0, 0.0))
Part.makeCompound([b1, b2]).exportStep({str(multi_step)!r})
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [str(inst.cmd_path), str(setup_script)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"Setup failed: {proc.stdout}\n{proc.stderr}"

    bridge = FreeCADBridge()
    try:
        src_doc = DocumentSummary.model_validate(
            bridge.call("new_document", {"name": "ImportSrcDoc"})
        )
        ExtrudeBoxResult.model_validate(
            bridge.call(
                "extrude_box",
                {
                    "length_mm": 40.0,
                    "width_mm": 30.0,
                    "height_mm": 20.0,
                    "document_name": src_doc.name,
                },
            )
        )
        p_step = tmp_path / "box.step"
        p_brep = tmp_path / "box.brep"
        ExportModelResult.model_validate(
            bridge.call(
                "export_model",
                {"output_path": str(p_step), "format": "step", "document_name": src_doc.name},
            )
        )
        ExportModelResult.model_validate(
            bridge.call(
                "export_model",
                {"output_path": str(p_brep), "format": "brep", "document_name": src_doc.name},
            )
        )
        bridge.call("close_document", {"name": src_doc.name})

        # Import STEP as PartDesign::Body and perform a follow-up cut.
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "ImportDstDoc"}))
        imp_step = ImportModelResult.model_validate(
            bridge.call(
                "import_model",
                {"file_path": str(p_step), "object_name": "StepBody", "document_name": doc.name},
            )
        )
        assert imp_step.object_name == "StepBody"
        assert imp_step.object_type == "PartDesign::Body"
        assert imp_step.format == "step"
        assert imp_step.valid is True
        assert imp_step.solid_count == 1
        assert imp_step.face_count == 6
        assert imp_step.volume_mm3 == pytest.approx(24000.0, rel=1e-5)
        assert imp_step.size_mm == [
            pytest.approx(40.0, abs=1e-4),
            pytest.approx(30.0, abs=1e-4),
            pytest.approx(20.0, abs=1e-4),
        ]

        cut = FeatureOperationResult.model_validate(
            bridge.call(
                "extrude_cylinder",
                {
                    "radius_mm": 4.0,
                    "height_mm": 20.0,
                    "plane": "TopXY",
                    "center_mm": [20.0, 15.0],
                    "cut": True,
                    "reversed": True,
                    "body_name": "StepBody",
                    "document_name": doc.name,
                },
            )
        )
        assert cut.verification.volume_mm3 == pytest.approx(
            24000.0 - (math.pi * 16.0 * 20.0), rel=1e-4
        )

        # Import BREP as raw Part::Feature (as_body=False).
        imp_brep = ImportModelResult.model_validate(
            bridge.call(
                "import_model",
                {
                    "file_path": str(p_brep),
                    "object_name": "BrepPart",
                    "as_body": False,
                    "document_name": doc.name,
                },
            )
        )
        assert imp_brep.object_type == "Part::Feature"
        assert imp_brep.format == "brep"
        assert imp_brep.volume_mm3 == pytest.approx(24000.0, rel=1e-5)

        # Multi-solid STEP wraps cleanly with AllowCompound=True, and re-importing auto-suffixes.
        imp_multi = ImportModelResult.model_validate(
            bridge.call(
                "import_model",
                {"file_path": str(multi_step), "document_name": doc.name},
            )
        )
        assert imp_multi.object_type == "PartDesign::Body"
        assert imp_multi.solid_count == 2
        assert imp_multi.volume_mm3 == pytest.approx(25000.0, rel=1e-4)

        imp_multi_2 = ImportModelResult.model_validate(
            bridge.call(
                "import_model",
                {"file_path": str(multi_step), "document_name": doc.name},
            )
        )
        assert imp_multi_2.object_name == f"{imp_multi.object_name}_1"

        # Helpers stay hidden in multi-body list_features (non-vacuous check).
        doc_feats = [
            FeatureSummary.model_validate(f)
            for f in bridge.call("list_features", {"document_name": doc.name})
        ]
        assert len(doc_feats) >= 4
        assert not any(f.name.endswith("_Shape") for f in doc_feats)

        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_import_stl_3mf_mesh_and_convert_to_solid(tmp_path: Path) -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        src_doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "MeshSrc"}))
        ExtrudeBoxResult.model_validate(
            bridge.call(
                "extrude_box",
                {
                    "length_mm": 40.0,
                    "width_mm": 30.0,
                    "height_mm": 20.0,
                    "document_name": src_doc.name,
                },
            )
        )
        p_stl = tmp_path / "box.stl"
        p_3mf = tmp_path / "box.3mf"
        ExportModelResult.model_validate(
            bridge.call(
                "export_model",
                {"output_path": str(p_stl), "format": "stl", "document_name": src_doc.name},
            )
        )
        ExportModelResult.model_validate(
            bridge.call(
                "export_model",
                {"output_path": str(p_3mf), "format": "3mf", "document_name": src_doc.name},
            )
        )
        bridge.call("close_document", {"name": src_doc.name})

        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "MeshDst"}))
        imp_stl = ImportModelResult.model_validate(
            bridge.call(
                "import_model",
                {"file_path": str(p_stl), "object_name": "StlMesh", "document_name": doc.name},
            )
        )
        assert imp_stl.object_type == "Mesh::Feature"
        assert imp_stl.format == "stl"
        assert imp_stl.is_watertight is True
        assert (imp_stl.facet_count or 0) > 0
        assert (imp_stl.point_count or 0) > 0
        assert imp_stl.volume_mm3 == pytest.approx(24000.0, rel=1e-4)

        imp_3mf = ImportModelResult.model_validate(
            bridge.call(
                "import_model",
                {"file_path": str(p_3mf), "object_name": "ThreeMfMesh", "document_name": doc.name},
            )
        )
        assert imp_3mf.object_type == "Mesh::Feature"
        assert imp_3mf.format == "3mf"
        assert imp_3mf.is_watertight is True
        assert imp_3mf.volume_mm3 == pytest.approx(24000.0, rel=1e-4)

        # Convert watertight STL to solid PartDesign::Body and export back to STEP.
        imp_solid = ImportModelResult.model_validate(
            bridge.call(
                "import_model",
                {
                    "file_path": str(p_stl),
                    "object_name": "SolidFromStl",
                    "convert_mesh_to_solid": True,
                    "document_name": doc.name,
                },
            )
        )
        assert imp_solid.object_type == "PartDesign::Body"
        assert imp_solid.solid_count == 1
        assert imp_solid.is_watertight is True
        assert imp_solid.volume_mm3 == pytest.approx(24000.0, rel=1e-4)

        p_roundtrip_step = tmp_path / "from_stl.step"
        exp = ExportModelResult.model_validate(
            bridge.call(
                "export_model",
                {
                    "output_path": str(p_roundtrip_step),
                    "format": "step",
                    "object_name": "SolidFromStl",
                    "document_name": doc.name,
                },
            )
        )
        assert exp.size_bytes > 500

        # Verify FCStd save & reopen preserves imported solid body.
        fcstd = tmp_path / "imported.FCStd"
        SaveDocumentResult.model_validate(
            bridge.call("save_document", {"file_path": str(fcstd), "document_name": doc.name})
        )
        bridge.call("close_document", {"name": doc.name})

        reopened = DocumentSummary.model_validate(
            bridge.call("open_document", {"file_path": str(fcstd)})
        )
        mass = MassPropertiesResult.model_validate(
            bridge.call(
                "get_mass_properties",
                {"body_name": "SolidFromStl", "document_name": reopened.name},
            )
        )
        assert mass.volume_mm3 == pytest.approx(24000.0, rel=1e-4)
        bridge.call("close_document", {"name": reopened.name})
    finally:
        bridge.close()


@pytest.mark.live_freecad
def test_import_security_allowlist_and_error_guards(tmp_path: Path) -> None:
    _require_freecad()
    bridge = FreeCADBridge()
    try:
        doc = DocumentSummary.model_validate(bridge.call("new_document", {"name": "ImportGuards"}))

        p_txt = tmp_path / "notes.txt"
        p_txt.write_text("hello", encoding="utf-8")
        p_empty_stl = tmp_path / "empty.stl"
        p_empty_stl.write_bytes(b"")
        p_empty_step = tmp_path / "empty.step"
        p_empty_step.write_bytes(b"")
        p_corrupt_step = tmp_path / "corrupt.step"
        p_corrupt_step.write_text("NOT A VALID STEP FILE", encoding="utf-8")
        p_corrupt_3mf = tmp_path / "corrupt.3mf"
        p_corrupt_3mf.write_bytes(b"not-a-zip")
        # 2-facet open ASCII STL (FreeCAD silently drops 1-facet ASCII STLs).
        p_open_stl = tmp_path / "open_quad.stl"
        p_open_stl.write_text(
            "solid open\n"
            "  facet normal 0 0 1\n"
            "    outer loop\n"
            "      vertex 0 0 0\n"
            "      vertex 10 0 0\n"
            "      vertex 0 10 0\n"
            "    endloop\n"
            "  endfacet\n"
            "  facet normal 0 0 1\n"
            "    outer loop\n"
            "      vertex 10 0 0\n"
            "      vertex 10 10 0\n"
            "      vertex 0 10 0\n"
            "    endloop\n"
            "  endfacet\n"
            "endsolid open\n",
            encoding="utf-8",
        )

        # 3MF with unit="inch" must scale 1.0 in -> 25.4 mm.
        p_inch_3mf = tmp_path / "cube_inch.3mf"
        _ct = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType='
            '"application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="model" ContentType='
            '"application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
            "</Types>"
        )
        _rels = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="rel0" Type='
            '"http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
            "</Relationships>"
        )
        _inch_model = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<model unit="inch" xml:lang="en-US" '
            'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
            '<resources><object id="1" type="model"><mesh><vertices>'
            '<vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/>'
            '<vertex x="1" y="1" z="0"/><vertex x="0" y="1" z="0"/>'
            '<vertex x="0" y="0" z="1"/><vertex x="1" y="0" z="1"/>'
            '<vertex x="1" y="1" z="1"/><vertex x="0" y="1" z="1"/>'
            "</vertices><triangles>"
            '<triangle v1="0" v2="2" v3="1"/><triangle v1="0" v2="3" v3="2"/>'
            '<triangle v1="4" v2="5" v3="6"/><triangle v1="4" v2="6" v3="7"/>'
            '<triangle v1="0" v2="1" v3="5"/><triangle v1="0" v2="5" v3="4"/>'
            '<triangle v1="2" v2="3" v3="7"/><triangle v1="2" v2="7" v3="6"/>'
            '<triangle v1="0" v2="4" v3="7"/><triangle v1="0" v2="7" v3="3"/>'
            '<triangle v1="1" v2="2" v3="6"/><triangle v1="1" v2="6" v3="5"/>'
            "</triangles></mesh></object></resources>"
            '<build><item objectid="1"/></build></model>'
        )
        with zipfile.ZipFile(p_inch_3mf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", _ct)
            zf.writestr("_rels/.rels", _rels)
            zf.writestr("3D/3dmodel.model", _inch_model)

        # 3MF with XML DTD/ENTITY must be rejected.
        p_dtd_3mf = tmp_path / "dtd.3mf"
        with zipfile.ZipFile(p_dtd_3mf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", _ct)
            zf.writestr("_rels/.rels", _rels)
            zf.writestr(
                "3D/3dmodel.model",
                '<?xml version="1.0"?><!DOCTYPE model [<!ENTITY x "1">]><model unit="millimeter"/>',
            )

        # 3MF ZIP bomb (> 100x compression ratio) must be rejected.
        p_bomb_3mf = tmp_path / "bomb.3mf"
        with zipfile.ZipFile(p_bomb_3mf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", _ct)
            zf.writestr("_rels/.rels", _rels)
            zf.writestr("3D/3dmodel.model", "<model>" + ("A" * 500_000) + "</model>")

        # Disallowed extensions rejected.
        for bad_ext in ("notes.txt", "script.py", "model.fcstd"):
            p = tmp_path / bad_ext
            p.write_text("x", encoding="utf-8")
            with pytest.raises(BridgeError, match="Unsupported import file extension"):
                bridge.call("import_model", {"file_path": str(p), "document_name": doc.name})

        # Missing file and directory rejected.
        with pytest.raises(BridgeError, match="not found"):
            bridge.call(
                "import_model",
                {"file_path": str(tmp_path / "missing.step"), "document_name": doc.name},
            )
        dir_step = tmp_path / "folder.step"
        dir_step.mkdir()
        with pytest.raises(BridgeError, match="not a regular file"):
            bridge.call("import_model", {"file_path": str(dir_step), "document_name": doc.name})

        # Empty and corrupt files rejected.
        with pytest.raises(BridgeError, match="empty"):
            bridge.call("import_model", {"file_path": str(p_empty_stl), "document_name": doc.name})
        with pytest.raises(BridgeError, match="empty"):
            bridge.call("import_model", {"file_path": str(p_empty_step), "document_name": doc.name})
        with pytest.raises(BridgeError, match=r"Error reading|Failed to read|STEP"):
            bridge.call(
                "import_model", {"file_path": str(p_corrupt_step), "document_name": doc.name}
            )
        with pytest.raises(BridgeError, match=r"empty|Invalid|zip|3MF|Error|cannot"):
            bridge.call(
                "import_model", {"file_path": str(p_corrupt_3mf), "document_name": doc.name}
            )

        # Format/extension mismatch and invalid flag combinations rejected.
        with pytest.raises(BridgeError, match="does not match"):
            bridge.call(
                "import_model",
                {"file_path": str(p_corrupt_step), "format": "stl", "document_name": doc.name},
            )
        with pytest.raises(BridgeError, match="only valid for mesh formats"):
            bridge.call(
                "import_model",
                {
                    "file_path": str(p_corrupt_step),
                    "convert_mesh_to_solid": True,
                    "document_name": doc.name,
                },
            )
        with pytest.raises(BridgeError, match="requires convert_mesh_to_solid=True"):
            bridge.call(
                "import_model",
                {"file_path": str(p_open_stl), "as_body": True, "document_name": doc.name},
            )
        with pytest.raises(BridgeError, match="Invalid object_name"):
            bridge.call(
                "import_model",
                {
                    "file_path": str(p_open_stl),
                    "object_name": "Bad Name",
                    "document_name": doc.name,
                },
            )

        # Non-watertight open STL cannot be converted to solid.
        with pytest.raises(BridgeError, match="non-watertight"):
            bridge.call(
                "import_model",
                {
                    "file_path": str(p_open_stl),
                    "convert_mesh_to_solid": True,
                    "document_name": doc.name,
                },
            )

        # 3MF XML DTD/ENTITY and ZIP bomb rejected before Mesh.Mesh parses them.
        with pytest.raises(BridgeError, match="DTD/ENTITY"):
            bridge.call("import_model", {"file_path": str(p_dtd_3mf), "document_name": doc.name})
        with pytest.raises(BridgeError, match="compression ratio"):
            bridge.call("import_model", {"file_path": str(p_bomb_3mf), "document_name": doc.name})

        # Zero objects should exist after all failed imports.
        listed = DocumentSummary.model_validate(bridge.call("list_documents")[0])
        assert listed.object_count == 0

        # 3MF unit="inch" scales 1.0 in -> 25.4 mm cleanly.
        imp_inch = ImportModelResult.model_validate(
            bridge.call(
                "import_model",
                {
                    "file_path": str(p_inch_3mf),
                    "object_name": "InchCube",
                    "document_name": doc.name,
                },
            )
        )
        assert imp_inch.size_mm == [
            pytest.approx(25.4, abs=1e-4),
            pytest.approx(25.4, abs=1e-4),
            pytest.approx(25.4, abs=1e-4),
        ]
        assert imp_inch.volume_mm3 == pytest.approx(25.4**3, rel=1e-4)

        # Multi-shell watertight STL converts to 2-solid compound body (M4).
        inst = discover_freecad_cmd()
        assert inst is not None
        p_multi_stl = tmp_path / "two_boxes.stl"
        p_mixed_step = tmp_path / "mixed.step"
        prep = tmp_path / "prep_m1_m4.py"
        prep.write_text(
            f"""
import FreeCAD as App, Part, MeshPart
b1 = Part.makeBox(10.0, 10.0, 10.0)
b2 = Part.makeBox(10.0, 10.0, 10.0, App.Vector(30.0, 0.0, 0.0))
c = Part.makeCompound([b1, b2])
m = MeshPart.meshFromShape(Shape=c, LinearDeflection=0.1, AngularDeflection=0.5, Relative=False)
m.write({str(p_multi_stl)!r})
face = Part.makePlane(5.0, 5.0, App.Vector(25.0, 0.0, 0.0))
Part.makeCompound([b1, face]).exportStep({str(p_mixed_step)!r})
""",
            encoding="utf-8",
        )
        proc = subprocess.run(
            [str(inst.cmd_path), str(prep)],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert proc.returncode == 0, f"Setup failed: {proc.stdout}\n{proc.stderr}"

        imp_multi_stl = ImportModelResult.model_validate(
            bridge.call(
                "import_model",
                {
                    "file_path": str(p_multi_stl),
                    "object_name": "TwoBoxesSolid",
                    "convert_mesh_to_solid": True,
                    "document_name": doc.name,
                },
            )
        )
        assert imp_multi_stl.object_type == "PartDesign::Body"
        assert imp_multi_stl.solid_count == 2
        assert imp_multi_stl.volume_mm3 == pytest.approx(2000.0, rel=1e-4)

        # Mixed solid + loose face STEP rejected when wrap_body=True (M1).
        with pytest.raises(BridgeError, match="mixes solid and free surface"):
            bridge.call(
                "import_model",
                {"file_path": str(p_mixed_step), "document_name": doc.name},
            )

        bridge.call("close_document", {"name": doc.name})
    finally:
        bridge.close()

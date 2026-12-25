"""18-model live engineering benchmark recipes covering 7 CAD domains."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from .runner import (
    BenchmarkModelSpec,
    McpToolClient,
    ModelBuildOutput,
    verify_3mf_file,
    verify_brep_file,
    verify_dxf_r12_file,
    verify_pdf_file,
    verify_png_shaded,
    verify_step_file,
    verify_svg_file,
)


def _check_body(client: McpToolClient, doc_name: str, body_name: str) -> dict[str, Any]:
    chk = client.call(
        "cad_check_geometry",
        body_name=body_name,
        document_name=doc_name,
        run_bop_check=True,
    )
    assert chk["valid"] is True, (
        f"Geometry check failed for {body_name}: "
        f"bop={chk['bop_errors']}, feat={chk['feature_errors']}"
    )
    return chk


def _export_and_render(
    client: McpToolClient,
    out_dir: Path,
    model_id: str,
    doc_name: str,
    target_name: str,
    png_width: int,
    png_height: int,
    *,
    extra_formats: tuple[str, ...] = (),
    view: str = "isometric",
    expected_object_count: int | None = None,
) -> list[str]:
    artifacts: list[str] = []

    step_path = out_dir / f"{model_id}.step"
    step_res = client.call(
        "cad_export_model",
        output_path=str(step_path),
        format="step",
        object_name=target_name,
        document_name=doc_name,
    )
    assert step_res["size_bytes"] > 500
    if expected_object_count is not None:
        assert len(step_res["object_names"]) == expected_object_count
    verify_step_file(step_path)
    artifacts.append(str(step_path))

    for fmt in extra_formats:
        ext_path = out_dir / f"{model_id}.{fmt}"
        ext_res = client.call(
            "cad_export_model",
            output_path=str(ext_path),
            format=fmt,
            object_name=target_name,
            document_name=doc_name,
        )
        assert ext_res["size_bytes"] > 200
        if fmt == "brep":
            verify_brep_file(ext_path)
        elif fmt == "3mf":
            verify_3mf_file(ext_path)
        artifacts.append(str(ext_path))

    png_path = out_dir / f"{model_id}.png"
    shot = client.call(
        "cad_capture_viewport",
        output_path=str(png_path),
        view=view,
        width=png_width,
        height=png_height,
        body_name=target_name,
        document_name=doc_name,
    )
    assert shot["size_bytes"] > 500
    verify_png_shaded(png_path)
    artifacts.append(str(png_path))
    return artifacts


def _approx(actual: float, expected: float, *, abs_tol: float = 0.0, rel_tol: float = 0.0) -> bool:
    return math.isclose(actual, expected, rel_tol=rel_tol, abs_tol=abs_tol)


def _build_01_iso_spur_gear(c: McpToolClient, out_dir: Path, w: int, h: int) -> ModelBuildOutput:
    doc = c.call("cad_new_document", name="M01_SpurGear")["name"]
    spec = c.call(
        "cad_calculate_gear",
        teeth=24,
        module_or_dp=2.0,
        face_width_mm=12.0,
        standard="ISO",
        bore_diameter_mm=14.0,
        include_keyway=True,
    )
    assert _approx(spec["pitch_diameter_mm"], 48.0, abs_tol=1e-4)
    gear = c.call(
        "cad_create_gear",
        teeth=24,
        module_or_dp=2.0,
        face_width_mm=12.0,
        standard="ISO",
        bore_diameter_mm=14.0,
        include_keyway=True,
        body_name="SpurGear",
        document_name=doc,
    )
    assert gear["verification"]["valid"] is True
    _check_body(c, doc, "SpurGear")
    mass = c.call(
        "cad_get_mass_properties",
        body_name="SpurGear",
        document_name=doc,
        density_g_cm3=7.85,
    )
    assert mass["mass_grams"] > 120.0
    bbox = c.call("cad_get_bounding_box", body_name="SpurGear", document_name=doc)
    assert _approx(bbox["size_mm"][0], spec["tip_diameter_mm"], abs_tol=0.2)
    assert _approx(bbox["size_mm"][1], spec["tip_diameter_mm"], abs_tol=0.2)
    assert _approx(bbox["size_mm"][2], 12.0, abs_tol=1e-3)
    artifacts = _export_and_render(
        c, out_dir, "01_iso_spur_gear", doc, "SpurGear", w, h, extra_formats=("brep",)
    )
    return ModelBuildOutput(
        volume_mm3=mass["volume_mm3"],
        size_mm=bbox["size_mm"],
        artifacts=artifacts,
        notes=f"pitch_d={spec['pitch_diameter_mm']:.1f} mm, keyway={spec['keyway_width_mm']} mm",
    )


def _build_02_ansi_helical_pinion(
    c: McpToolClient, out_dir: Path, w: int, h: int
) -> ModelBuildOutput:
    doc = c.call("cad_new_document", name="M02_HelicalPinion")["name"]
    gear = c.call(
        "cad_create_gear",
        teeth=18,
        module_or_dp=12.0,
        face_width_mm=12.0,
        standard="ANSI",
        helix_angle_deg=15.0,
        bore_diameter_mm=10.0,
        include_keyway=True,
        points_per_flank=5,
        body_name="HelicalPinion",
        document_name=doc,
    )
    assert gear["verification"]["valid"] is True
    expected_lead = math.pi * gear["spec"]["pitch_diameter_mm"] / math.tan(math.radians(15.0))
    assert _approx(gear["spec"]["helical_lead_mm"], expected_lead, rel_tol=1e-3)
    _check_body(c, doc, "HelicalPinion")
    bbox = c.call("cad_get_bounding_box", body_name="HelicalPinion", document_name=doc)
    assert _approx(bbox["size_mm"][0], gear["spec"]["tip_diameter_mm"], abs_tol=0.8)
    assert _approx(bbox["size_mm"][1], gear["spec"]["tip_diameter_mm"], abs_tol=0.8)
    assert _approx(bbox["size_mm"][2], 12.0, abs_tol=1e-3)
    artifacts = _export_and_render(
        c, out_dir, "02_ansi_helical_pinion", doc, "HelicalPinion", w, h, extra_formats=("brep",)
    )
    return ModelBuildOutput(
        volume_mm3=gear["verification"]["volume_mm3"],
        size_mm=bbox["size_mm"],
        artifacts=artifacts,
        notes=f"lead={gear['spec']['helical_lead_mm']:.1f} mm",
    )


def _build_03_gear_reduction_plate(
    c: McpToolClient, out_dir: Path, w: int, h: int
) -> ModelBuildOutput:
    doc = c.call("cad_new_document", name="M03_ReductionPlate")["name"]
    gear_pair = c.call(
        "cad_calculate_gear",
        teeth=16,
        module_or_dp=2.5,
        mating_teeth=32,
        standard="ISO",
    )
    cd = float(gear_pair["mating_center_distance_mm"])
    assert _approx(cd, 60.0, abs_tol=1e-4)
    m6 = c.call("cad_calculate_thread", designation="M6")
    tap_d = float(m6["recommended_tap_drill_mm"])

    c.call(
        "cad_extrude_box",
        length_mm=120.0,
        width_mm=70.0,
        height_mm=12.0,
        origin_mm=[-60.0, -35.0, 0.0],
        body_name="ReductionPlate",
        document_name=doc,
    )
    for bore_x, bore_d in ((-cd / 2.0, 22.0), (cd / 2.0, 28.0)):
        c.call(
            "cad_create_hole",
            diameter_mm=bore_d,
            through_all=True,
            center_mm=[bore_x, 0.0],
            offset_mm=12.0,
            body_name="ReductionPlate",
            document_name=doc,
        )
    for sx in (-50.0, 50.0):
        for sy in (-25.0, 25.0):
            c.call(
                "cad_create_hole",
                diameter_mm=tap_d,
                through_all=True,
                center_mm=[sx, sy],
                offset_mm=12.0,
                body_name="ReductionPlate",
                document_name=doc,
            )

    _check_body(c, doc, "ReductionPlate")
    mass = c.call(
        "cad_get_mass_properties",
        body_name="ReductionPlate",
        document_name=doc,
        density_g_cm3=2.70,
    )
    expected_vol = (
        120.0 * 70.0 - math.pi * (11.0**2 + 14.0**2) - 4.0 * math.pi * (tap_d / 2.0) ** 2
    ) * 12.0
    assert _approx(mass["volume_mm3"], expected_vol, rel_tol=1e-3)
    assert _approx(mass["mass_grams"], expected_vol / 1000.0 * 2.70, rel_tol=1e-3)
    bbox = c.call("cad_get_bounding_box", body_name="ReductionPlate", document_name=doc)
    artifacts = _export_and_render(
        c, out_dir, "03_gear_reduction_plate", doc, "ReductionPlate", w, h
    )
    return ModelBuildOutput(
        volume_mm3=mass["volume_mm3"],
        size_mm=bbox["size_mm"],
        artifacts=artifacts,
        notes=f"CD={cd:.1f} mm, Al6061={mass['mass_grams']:.1f} g",
    )


def _build_04_iso_m12_hex_bolt(c: McpToolClient, out_dir: Path, w: int, h: int) -> ModelBuildOutput:
    doc = c.call("cad_new_document", name="M04_M12Bolt")["name"]
    spec = c.call("cad_calculate_thread", designation="M12x1.75")
    head_sk = c.call(
        "cad_create_sketch",
        sketch_name="HexHeadSk",
        body_name="M12Bolt",
        document_name=doc,
        shapes=[{"kind": "polygon", "sides": 6, "radius_mm": 11.0}],
    )
    c.call(
        "cad_extrude_from_sketch",
        sketch_name=head_sk["sketch_name"],
        length_mm=7.5,
        body_name="M12Bolt",
        document_name=doc,
    )
    shank = c.call(
        "cad_extrude_cylinder",
        radius_mm=spec["major_diameter_mm"] / 2.0,
        height_mm=32.0,
        offset_mm=7.5,
        body_name="M12Bolt",
        document_name=doc,
    )
    v_blank = float(shank["verification"]["volume_mm3"])
    threaded = c.call(
        "cad_create_thread",
        designation="M12x1.75",
        thread_length_mm=20.0,
        axial_start_mm=19.5,
        internal=False,
        body_name="M12Bolt",
        document_name=doc,
    )
    assert threaded["verification"]["valid"] is True
    assert threaded["verification"]["volume_mm3"] < v_blank
    _check_body(c, doc, "M12Bolt")
    bbox = c.call("cad_get_bounding_box", body_name="M12Bolt", document_name=doc)
    # SubtractiveHelix B-spline envelope can extend slightly beyond nominal shank length
    assert _approx(bbox["size_mm"][2], 39.5, abs_tol=1.5)
    artifacts = _export_and_render(c, out_dir, "04_iso_m12_hex_bolt", doc, "M12Bolt", w, h)
    return ModelBuildOutput(
        volume_mm3=threaded["verification"]["volume_mm3"],
        size_mm=bbox["size_mm"],
        artifacts=artifacts,
        notes=f"pitch={spec['pitch_mm']} mm",
    )


def _build_05_ansi_quarter20_nut(
    c: McpToolClient, out_dir: Path, w: int, h: int
) -> ModelBuildOutput:
    doc = c.call("cad_new_document", name="M05_Quarter20Nut")["name"]
    spec = c.call("cad_calculate_thread", designation="1/4-20 UNC")
    sk = c.call(
        "cad_create_sketch",
        sketch_name="NutProfile",
        body_name="HexNut",
        document_name=doc,
        shapes=[
            {"kind": "polygon", "sides": 6, "radius_mm": 6.4},
            {"kind": "circle", "radius_mm": spec["internal_minor_diameter_mm"] / 2.0},
        ],
    )
    blank = c.call(
        "cad_extrude_from_sketch",
        sketch_name=sk["sketch_name"],
        length_mm=8.0,
        body_name="HexNut",
        document_name=doc,
    )
    v_blank = float(blank["verification"]["volume_mm3"])
    threaded = c.call(
        "cad_create_thread",
        designation="1/4-20 UNC",
        thread_length_mm=6.0,
        internal=True,
        body_name="HexNut",
        document_name=doc,
    )
    assert threaded["verification"]["valid"] is True
    assert threaded["verification"]["volume_mm3"] < v_blank
    _check_body(c, doc, "HexNut")
    bbox = c.call("cad_get_bounding_box", body_name="HexNut", document_name=doc)
    assert _approx(bbox["size_mm"][2], 8.0, abs_tol=0.1)
    artifacts = _export_and_render(c, out_dir, "05_ansi_quarter20_nut", doc, "HexNut", w, h)
    return ModelBuildOutput(
        volume_mm3=threaded["verification"]["volume_mm3"],
        size_mm=bbox["size_mm"],
        artifacts=artifacts,
        notes=f"pitch={spec['pitch_mm']:.3f} mm",
    )


def _build_06_stepped_drive_shaft(
    c: McpToolClient, out_dir: Path, w: int, h: int
) -> ModelBuildOutput:
    doc = c.call("cad_new_document", name="M06_DriveShaft")["name"]
    m10 = c.call("cad_calculate_thread", designation="M10x1.25")
    assert _approx(m10["pitch_mm"], 1.25, abs_tol=1e-4)
    profile = [
        [0.0, 0.0],
        [12.0, 0.0],
        [12.0, 20.0],
        [9.0, 20.0],
        [9.0, 50.0],
        [5.0, 50.0],
        [5.0, 68.0],
        [0.0, 68.0],
    ]
    sk = c.call(
        "cad_create_sketch",
        plane="FrontXZ",
        sketch_name="ShaftSk",
        body_name="DriveShaft",
        document_name=doc,
        shapes=[{"kind": "polyline", "closed": True, "points_mm": profile}],
    )
    rev = c.call(
        "cad_revolve_profile",
        sketch_name=sk["sketch_name"],
        axis="Z",
        angle_deg=360.0,
        body_name="DriveShaft",
        document_name=doc,
    )
    expected_blank = math.pi * (12.0**2 * 20.0 + 9.0**2 * 30.0 + 5.0**2 * 18.0)
    assert _approx(rev["verification"]["volume_mm3"], expected_blank, rel_tol=1e-3)
    threaded = c.call(
        "cad_create_thread",
        designation="M10x1.25",
        thread_length_mm=15.0,
        axial_start_mm=52.0,
        internal=False,
        body_name="DriveShaft",
        document_name=doc,
    )
    assert threaded["verification"]["valid"] is True
    assert threaded["verification"]["volume_mm3"] < expected_blank
    _check_body(c, doc, "DriveShaft")
    bbox = c.call("cad_get_bounding_box", body_name="DriveShaft", document_name=doc)
    # SubtractiveHelix B-spline envelope can extend slightly beyond nominal shaft length
    assert _approx(bbox["size_mm"][2], 68.0, abs_tol=1.0)
    artifacts = _export_and_render(c, out_dir, "06_stepped_drive_shaft", doc, "DriveShaft", w, h)
    return ModelBuildOutput(
        volume_mm3=threaded["verification"]["volume_mm3"],
        size_mm=bbox["size_mm"],
        artifacts=artifacts,
        notes="M10x1.25 fine thread end",
    )


def _build_07_nema17_mount_plate(
    c: McpToolClient, out_dir: Path, w: int, h: int
) -> ModelBuildOutput:
    doc = c.call("cad_new_document", name="M07_Nema17")["name"]
    c.call(
        "cad_extrude_box",
        length_mm=50.0,
        width_mm=50.0,
        height_mm=6.0,
        origin_mm=[-25.0, -25.0, 0.0],
        body_name="Nema17Plate",
        document_name=doc,
    )
    c.call(
        "cad_create_hole",
        diameter_mm=22.2,
        through_all=True,
        center_mm=[0.0, 0.0],
        offset_mm=6.0,
        body_name="Nema17Plate",
        document_name=doc,
    )
    for sx in (-15.5, 15.5):
        for sy in (-15.5, 15.5):
            c.call(
                "cad_create_hole",
                diameter_mm=3.4,
                through_all=True,
                cut_type="Counterbore",
                cut_diameter_mm=6.0,
                cut_depth_mm=2.5,
                center_mm=[sx, sy],
                offset_mm=6.0,
                body_name="Nema17Plate",
                document_name=doc,
            )
    edges = c.call_list(
        "cad_query_edges",
        body_name="Nema17Plate",
        document_name=doc,
        curve_type="Line",
        min_length_mm=5.5,
        max_length_mm=6.5,
    )
    corner_edges = [
        e["name"]
        for e in edges
        if abs(abs(e["midpoint_mm"][0]) - 25.0) < 0.2 and abs(abs(e["midpoint_mm"][1]) - 25.0) < 0.2
    ]
    assert len(corner_edges) == 4, f"Expected 4 corner edges, got {corner_edges}"
    fil = c.call(
        "cad_fillet_edges",
        radius_mm=4.0,
        edge_names=corner_edges,
        body_name="Nema17Plate",
        document_name=doc,
    )
    assert fil["verification"]["valid"] is True
    _check_body(c, doc, "Nema17Plate")
    bbox = c.call("cad_get_bounding_box", body_name="Nema17Plate", document_name=doc)
    assert all(
        _approx(a, b, abs_tol=0.1) for a, b in zip(bbox["size_mm"], [50.0, 50.0, 6.0], strict=True)
    )
    expected_max = (50.0 * 50.0 - math.pi * 11.1**2) * 6.0
    assert 0.0 < fil["verification"]["volume_mm3"] < expected_max
    artifacts = _export_and_render(c, out_dir, "07_nema17_mount_plate", doc, "Nema17Plate", w, h)
    return ModelBuildOutput(
        volume_mm3=fil["verification"]["volume_mm3"],
        size_mm=bbox["size_mm"],
        artifacts=artifacts,
    )


def _build_08_gusseted_l_bracket(
    c: McpToolClient, out_dir: Path, w: int, h: int
) -> ModelBuildOutput:
    doc = c.call("cad_new_document", name="M08_LBracket")["name"]
    m6 = c.call("cad_calculate_thread", designation="M6")
    tap_d = float(m6["recommended_tap_drill_mm"])
    l_sk = c.call(
        "cad_create_sketch",
        plane="FrontXZ",
        sketch_name="LProfile",
        body_name="LBracket",
        document_name=doc,
        shapes=[
            {
                "kind": "polyline",
                "closed": True,
                "points_mm": [
                    [0.0, 0.0],
                    [50.0, 0.0],
                    [50.0, 8.0],
                    [8.0, 8.0],
                    [8.0, 45.0],
                    [0.0, 45.0],
                ],
            }
        ],
    )
    base_pad = c.call(
        "cad_extrude_from_sketch",
        sketch_name=l_sk["sketch_name"],
        length_mm=40.0,
        symmetric=True,
        body_name="LBracket",
        document_name=doc,
    )
    g_sk = c.call(
        "cad_create_sketch",
        plane="FrontXZ",
        sketch_name="GussetSk",
        body_name="LBracket",
        document_name=doc,
        shapes=[
            {
                "kind": "polyline",
                "closed": True,
                "points_mm": [[8.0, 8.0], [36.0, 8.0], [8.0, 36.0]],
            }
        ],
    )
    gusset = c.call(
        "cad_extrude_from_sketch",
        sketch_name=g_sk["sketch_name"],
        length_mm=6.0,
        symmetric=True,
        body_name="LBracket",
        document_name=doc,
    )
    assert gusset["verification"]["volume_mm3"] > base_pad["verification"]["volume_mm3"]
    for hy in (-12.0, 12.0):
        c.call(
            "cad_create_hole",
            diameter_mm=tap_d,
            through_all=True,
            center_mm=[35.0, hy],
            offset_mm=8.0,
            body_name="LBracket",
            document_name=doc,
        )
    edges = c.call_list(
        "cad_query_edges",
        body_name="LBracket",
        document_name=doc,
        curve_type="Line",
        min_length_mm=7.5,
        max_length_mm=8.5,
    )
    tip_edges = [
        e["name"]
        for e in edges
        if (abs(e["midpoint_mm"][0] - 50.0) < 0.2 and abs(e["midpoint_mm"][2] - 4.0) < 0.2)
        or (abs(e["midpoint_mm"][0] - 4.0) < 0.2 and abs(e["midpoint_mm"][2] - 45.0) < 0.2)
    ]
    assert len(tip_edges) == 4, f"Expected 4 outer tip edges, got {tip_edges}"
    chamf = c.call(
        "cad_chamfer_edges",
        size_mm=1.0,
        edge_names=tip_edges,
        body_name="LBracket",
        document_name=doc,
    )
    assert 0.0 < chamf["verification"]["volume_mm3"] < gusset["verification"]["volume_mm3"]
    _check_body(c, doc, "LBracket")
    bbox = c.call("cad_get_bounding_box", body_name="LBracket", document_name=doc)
    assert all(
        _approx(a, b, abs_tol=0.1) for a, b in zip(bbox["size_mm"], [50.0, 40.0, 45.0], strict=True)
    )
    artifacts = _export_and_render(c, out_dir, "08_gusseted_l_bracket", doc, "LBracket", w, h)
    return ModelBuildOutput(
        volume_mm3=chamf["verification"]["volume_mm3"],
        size_mm=bbox["size_mm"],
        artifacts=artifacts,
    )


def _build_09_electronics_enclosure(
    c: McpToolClient, out_dir: Path, w: int, h: int
) -> ModelBuildOutput:
    doc = c.call("cad_new_document", name="M09_Enclosure")["name"]
    c.call(
        "cad_extrude_box",
        length_mm=100.0,
        width_mm=70.0,
        height_mm=35.0,
        origin_mm=[-50.0, -35.0, 0.0],
        body_name="Enclosure",
        document_name=doc,
    )
    top_faces = c.call_list(
        "cad_query_faces",
        body_name="Enclosure",
        document_name=doc,
        normal_axis="+Z",
    )
    c.call(
        "cad_shell_body",
        thickness_mm=3.0,
        face_names=[top_faces[0]["name"]],
        inward=True,
        body_name="Enclosure",
        document_name=doc,
    )
    for sx in (-38.0, 38.0):
        for sy in (-23.0, 23.0):
            c.call(
                "cad_extrude_cylinder",
                radius_mm=4.0,
                height_mm=10.0,
                center_mm=[sx, sy],
                offset_mm=3.0,
                body_name="Enclosure",
                document_name=doc,
            )
            c.call(
                "cad_create_hole",
                diameter_mm=2.5,
                through_all=False,
                depth_mm=8.0,
                center_mm=[sx, sy],
                offset_mm=13.0,
                body_name="Enclosure",
                document_name=doc,
            )
    gland = c.call(
        "cad_extrude_cylinder",
        radius_mm=6.0,
        height_mm=10.0,
        plane="RightYZ",
        center_mm=[0.0, 18.0],
        offset_mm=50.0,
        cut=True,
        body_name="Enclosure",
        document_name=doc,
    )
    _check_body(c, doc, "Enclosure")
    bbox = c.call("cad_get_bounding_box", body_name="Enclosure", document_name=doc)
    assert all(
        _approx(a, b, abs_tol=0.1)
        for a, b in zip(bbox["size_mm"], [100.0, 70.0, 35.0], strict=True)
    )
    artifacts = _export_and_render(
        c, out_dir, "09_electronics_enclosure", doc, "Enclosure", w, h, extra_formats=("3mf",)
    )
    return ModelBuildOutput(
        volume_mm3=gland["verification"]["volume_mm3"],
        size_mm=bbox["size_mm"],
        artifacts=artifacts,
        notes="3MF + 4 PCB standoffs + side cable gland",
    )


def _build_10_six_bolt_pipe_flange(
    c: McpToolClient, out_dir: Path, w: int, h: int
) -> ModelBuildOutput:
    doc = c.call("cad_new_document", name="M10_PipeFlange")["name"]
    profile = [
        [20.0, 0.0],
        [36.0, 0.0],
        [36.0, 2.0],
        [55.0, 2.0],
        [55.0, 14.0],
        [28.0, 14.0],
        [28.0, 32.0],
        [20.0, 32.0],
    ]
    sk = c.call(
        "cad_create_sketch",
        plane="FrontXZ",
        sketch_name="FlangeSk",
        body_name="PipeFlange",
        document_name=doc,
        shapes=[{"kind": "polyline", "closed": True, "points_mm": profile}],
    )
    rev = c.call(
        "cad_revolve_profile",
        sketch_name=sk["sketch_name"],
        axis="Z",
        angle_deg=360.0,
        body_name="PipeFlange",
        document_name=doc,
    )
    v_rev = math.pi * (
        (36.0**2 - 20.0**2) * 2.0 + (55.0**2 - 20.0**2) * 12.0 + (28.0**2 - 20.0**2) * 18.0
    )
    assert _approx(rev["verification"]["volume_mm3"], v_rev, rel_tol=1e-3)
    hole = c.call(
        "cad_create_hole",
        diameter_mm=10.0,
        through_all=True,
        center_mm=[45.0, 0.0],
        offset_mm=14.0,
        body_name="PipeFlange",
        document_name=doc,
    )
    pat = c.call(
        "cad_circular_pattern",
        occurrences=6,
        axis="Z",
        angle_deg=360.0,
        feature_names=[hole["feature_name"]],
        body_name="PipeFlange",
        document_name=doc,
    )
    expected = v_rev - 6.0 * math.pi * (5.0**2) * 12.0
    assert _approx(pat["verification"]["volume_mm3"], expected, rel_tol=1e-3)
    _check_body(c, doc, "PipeFlange")
    bbox = c.call("cad_get_bounding_box", body_name="PipeFlange", document_name=doc)
    artifacts = _export_and_render(
        c, out_dir, "10_six_bolt_pipe_flange", doc, "PipeFlange", w, h, extra_formats=("brep",)
    )
    return ModelBuildOutput(
        volume_mm3=pat["verification"]["volume_mm3"],
        size_mm=bbox["size_mm"],
        artifacts=artifacts,
    )


def _build_11_manifold_block(c: McpToolClient, out_dir: Path, w: int, h: int) -> ModelBuildOutput:
    doc = c.call("cad_new_document", name="M11_Manifold")["name"]
    unc = c.call("cad_calculate_thread", designation="3/8-16 UNC")
    tap_d = float(unc["recommended_tap_drill_mm"])
    c.call(
        "cad_extrude_box",
        length_mm=80.0,
        width_mm=50.0,
        height_mm=50.0,
        origin_mm=[-40.0, -25.0, 0.0],
        body_name="Manifold",
        document_name=doc,
    )
    # Through longitudinal gallery along X axis
    c.call(
        "cad_extrude_cylinder",
        radius_mm=6.0,
        height_mm=80.0,
        plane="RightYZ",
        center_mm=[0.0, 25.0],
        offset_mm=40.0,
        cut=True,
        body_name="Manifold",
        document_name=doc,
    )
    # 3 cross-drilled vertical ports intersecting gallery
    port = c.call(
        "cad_create_hole",
        diameter_mm=8.0,
        through_all=False,
        depth_mm=25.0,
        center_mm=[-20.0, 0.0],
        offset_mm=50.0,
        body_name="Manifold",
        document_name=doc,
    )
    c.call(
        "cad_linear_pattern",
        occurrences=3,
        length_mm=40.0,
        axis="X",
        feature_names=[port["feature_name"]],
        body_name="Manifold",
        document_name=doc,
    )
    # Side 3/8-16 UNC tap-drill port on FrontXZ
    c.call(
        "cad_create_hole",
        diameter_mm=tap_d,
        through_all=False,
        depth_mm=25.0,
        plane="FrontXZ",
        center_mm=[0.0, 25.0],
        offset_mm=25.0,
        body_name="Manifold",
        document_name=doc,
    )
    _check_body(c, doc, "Manifold")
    mass = c.call(
        "cad_get_mass_properties",
        body_name="Manifold",
        document_name=doc,
        density_g_cm3=2.70,
    )
    # Expect material removed by gallery, 3 cross-drilled ports, and side 3/8-16 port
    assert 170_000.0 < mass["volume_mm3"] < 195_000.0
    assert _approx(mass["mass_grams"], mass["volume_mm3"] / 1000.0 * 2.70, rel_tol=1e-3)
    bbox = c.call("cad_get_bounding_box", body_name="Manifold", document_name=doc)
    assert all(
        _approx(a, b, abs_tol=0.1) for a, b in zip(bbox["size_mm"], [80.0, 50.0, 50.0], strict=True)
    )
    artifacts = _export_and_render(c, out_dir, "11_manifold_block", doc, "Manifold", w, h)
    return ModelBuildOutput(
        volume_mm3=mass["volume_mm3"],
        size_mm=bbox["size_mm"],
        artifacts=artifacts,
        notes=f"Al6061={mass['mass_grams']:.1f} g, side 3/8-16 UNC port",
    )


def _build_12_bearing_pillow_block(
    c: McpToolClient, out_dir: Path, w: int, h: int
) -> ModelBuildOutput:
    doc = c.call("cad_new_document", name="M12_PillowBlock")["name"]
    m5 = c.call("cad_calculate_thread", designation="M5")
    clear_d = float(m5["clearance_hole_normal_mm"])
    c.call(
        "cad_extrude_box",
        length_mm=70.0,
        width_mm=24.0,
        height_mm=10.0,
        origin_mm=[-35.0, -12.0, 0.0],
        body_name="PillowBlock",
        document_name=doc,
    )
    ped_sk = c.call(
        "cad_create_sketch",
        plane="FrontXZ",
        sketch_name="PedestalSk",
        body_name="PillowBlock",
        document_name=doc,
        shapes=[
            {"kind": "rectangle", "center_mm": [0.0, 19.0], "width_mm": 36.0, "height_mm": 18.0}
        ],
    )
    c.call(
        "cad_extrude_from_sketch",
        sketch_name=ped_sk["sketch_name"],
        length_mm=20.0,
        symmetric=True,
        body_name="PillowBlock",
        document_name=doc,
    )
    c.call(
        "cad_extrude_cylinder",
        radius_mm=18.0,
        height_mm=20.0,
        plane="FrontXZ",
        center_mm=[0.0, 28.0],
        symmetric=True,
        body_name="PillowBlock",
        document_name=doc,
    )
    c.call(
        "cad_extrude_cylinder",
        radius_mm=11.0,
        height_mm=30.0,
        plane="FrontXZ",
        center_mm=[0.0, 28.0],
        symmetric=True,
        cut=True,
        body_name="PillowBlock",
        document_name=doc,
    )
    mnt = c.call(
        "cad_create_hole",
        diameter_mm=clear_d,
        through_all=True,
        center_mm=[26.0, 0.0],
        offset_mm=10.0,
        body_name="PillowBlock",
        document_name=doc,
    )
    mir = c.call(
        "cad_mirror_features",
        mirror_plane="RightYZ",
        feature_names=[mnt["feature_name"]],
        body_name="PillowBlock",
        document_name=doc,
    )
    feats = c.call_list("cad_list_features", body_name="PillowBlock", document_name=doc)
    assert len(feats) >= 10, f"Expected >= 10 features, got {len(feats)}"
    assert 20_000.0 < mir["verification"]["volume_mm3"] < 40_000.0
    _check_body(c, doc, "PillowBlock")
    bbox = c.call("cad_get_bounding_box", body_name="PillowBlock", document_name=doc)
    assert all(
        _approx(a, b, abs_tol=0.15)
        for a, b in zip(bbox["size_mm"], [70.0, 24.0, 46.0], strict=True)
    )
    artifacts = _export_and_render(c, out_dir, "12_bearing_pillow_block", doc, "PillowBlock", w, h)
    return ModelBuildOutput(
        volume_mm3=mir["verification"]["volume_mm3"],
        size_mm=bbox["size_mm"],
        artifacts=artifacts,
        notes=f"{len(feats)} features, 608 bearing bore Ø22 mm",
    )


def _build_13_lofted_transition_duct(
    c: McpToolClient, out_dir: Path, w: int, h: int
) -> ModelBuildOutput:
    doc = c.call("cad_new_document", name="M13_LoftDuct")["name"]
    s1 = c.call(
        "cad_create_sketch",
        sketch_name="BaseSquare",
        body_name="TransitionDuct",
        document_name=doc,
        shapes=[{"kind": "rectangle", "width_mm": 50.0, "height_mm": 50.0}],
    )
    s2 = c.call(
        "cad_create_sketch",
        sketch_name="TopCircle",
        offset_mm=60.0,
        body_name="TransitionDuct",
        document_name=doc,
        shapes=[{"kind": "circle", "radius_mm": 18.0}],
    )
    loft = c.call(
        "cad_loft_profiles",
        sketch_names=[s1["sketch_name"], s2["sketch_name"]],
        body_name="TransitionDuct",
        document_name=doc,
    )
    v_solid = float(loft["verification"]["volume_mm3"])
    # Hollow the transition duct via an inward-offset SubtractiveLoft (open at both ends)
    in1 = c.call(
        "cad_create_sketch",
        sketch_name="InnerBaseSquare",
        body_name="TransitionDuct",
        document_name=doc,
        shapes=[{"kind": "rectangle", "width_mm": 45.0, "height_mm": 45.0}],
    )
    in2 = c.call(
        "cad_create_sketch",
        sketch_name="InnerTopCircle",
        offset_mm=60.0,
        body_name="TransitionDuct",
        document_name=doc,
        shapes=[{"kind": "circle", "radius_mm": 15.5}],
    )
    shell = c.call(
        "cad_loft_profiles",
        sketch_names=[in1["sketch_name"], in2["sketch_name"]],
        cut=True,
        body_name="TransitionDuct",
        document_name=doc,
    )
    assert 0.0 < shell["verification"]["volume_mm3"] < v_solid
    _check_body(c, doc, "TransitionDuct")
    bbox = c.call("cad_get_bounding_box", body_name="TransitionDuct", document_name=doc)
    assert all(
        _approx(a, b, abs_tol=0.3) for a, b in zip(bbox["size_mm"], [50.0, 50.0, 60.0], strict=True)
    )
    artifacts = _export_and_render(
        c,
        out_dir,
        "13_lofted_transition_duct",
        doc,
        "TransitionDuct",
        w,
        h,
        extra_formats=("brep",),
    )
    return ModelBuildOutput(
        volume_mm3=shell["verification"]["volume_mm3"],
        size_mm=bbox["size_mm"],
        artifacts=artifacts,
    )


def _build_14_swept_hydraulic_tube(
    c: McpToolClient, out_dir: Path, w: int, h: int
) -> ModelBuildOutput:
    doc = c.call("cad_new_document", name="M14_HydTube")["name"]
    path_sk = c.call(
        "cad_create_sketch",
        plane="FrontXZ",
        sketch_name="SpinePath",
        body_name="HydraulicTube",
        document_name=doc,
        shapes=[
            {
                "kind": "spline",
                "closed": False,
                "points_mm": [[0.0, 0.0], [0.0, 25.0], [18.0, 45.0], [45.0, 50.0]],
            }
        ],
    )
    outer_sk = c.call(
        "cad_create_sketch",
        plane="TopXY",
        sketch_name="OuterProfile",
        body_name="HydraulicTube",
        document_name=doc,
        shapes=[{"kind": "circle", "radius_mm": 6.0}],
    )
    outer = c.call(
        "cad_sweep_profile",
        profile_sketch=outer_sk["sketch_name"],
        path_sketch=path_sk["sketch_name"],
        body_name="HydraulicTube",
        document_name=doc,
    )
    inner_sk = c.call(
        "cad_create_sketch",
        plane="TopXY",
        sketch_name="InnerProfile",
        body_name="HydraulicTube",
        document_name=doc,
        shapes=[{"kind": "circle", "radius_mm": 4.0}],
    )
    hollow = c.call(
        "cad_sweep_profile",
        profile_sketch=inner_sk["sketch_name"],
        path_sketch=path_sk["sketch_name"],
        cut=True,
        body_name="HydraulicTube",
        document_name=doc,
    )
    assert 0.0 < hollow["verification"]["volume_mm3"] < outer["verification"]["volume_mm3"]
    # Swept tube end loops along a B-spline spine report as BSplineCurve edges of length ~2*pi*R
    end_edges = c.call_list(
        "cad_query_edges",
        body_name="HydraulicTube",
        document_name=doc,
        min_length_mm=37.0,
        max_length_mm=38.5,
    )
    assert len(end_edges) == 2, f"Expected 2 outer end edges, got {end_edges}"
    chamf = c.call(
        "cad_chamfer_edges",
        size_mm=0.4,
        edge_names=[e["name"] for e in end_edges],
        body_name="HydraulicTube",
        document_name=doc,
    )
    assert 0.0 < chamf["verification"]["volume_mm3"] < hollow["verification"]["volume_mm3"]
    _check_body(c, doc, "HydraulicTube")
    bbox = c.call("cad_get_bounding_box", body_name="HydraulicTube", document_name=doc)
    assert bbox["size_mm"][0] > 50.0 and bbox["size_mm"][2] > 50.0
    artifacts = _export_and_render(
        c, out_dir, "14_swept_hydraulic_tube", doc, "HydraulicTube", w, h
    )
    return ModelBuildOutput(
        volume_mm3=chamf["verification"]["volume_mm3"],
        size_mm=bbox["size_mm"],
        artifacts=artifacts,
    )


def _build_15_molded_housing_draft_ribs(
    c: McpToolClient, out_dir: Path, w: int, h: int
) -> ModelBuildOutput:
    doc = c.call("cad_new_document", name="M15_MoldedHousing")["name"]
    c.call(
        "cad_extrude_box",
        length_mm=70.0,
        width_mm=50.0,
        height_mm=28.0,
        origin_mm=[-35.0, -25.0, 0.0],
        body_name="MoldedHousing",
        document_name=doc,
    )
    faces = c.call_list("cad_query_faces", body_name="MoldedHousing", document_name=doc)
    bot_face = next(f["name"] for f in faces if f["normal"][2] < -0.99)
    side_faces = [f["name"] for f in faces if abs(f["normal"][2]) < 0.1]
    c.call(
        "cad_add_draft",
        angle_deg=3.0,
        face_names=side_faces,
        neutral_plane_face=bot_face,
        body_name="MoldedHousing",
        document_name=doc,
    )
    corner_edges = c.call_list(
        "cad_query_edges",
        body_name="MoldedHousing",
        document_name=doc,
        curve_type="Line",
        min_length_mm=27.0,
        max_length_mm=29.5,
    )
    assert len(corner_edges) == 4
    c.call(
        "cad_fillet_edges",
        radius_mm=3.0,
        edge_names=[e["name"] for e in corner_edges],
        body_name="MoldedHousing",
        document_name=doc,
    )
    top_faces = c.call_list(
        "cad_query_faces", body_name="MoldedHousing", document_name=doc, normal_axis="+Z"
    )
    c.call(
        "cad_shell_body",
        thickness_mm=2.5,
        face_names=[top_faces[0]["name"]],
        inward=True,
        body_name="MoldedHousing",
        document_name=doc,
    )
    # Two stiffening ribs at y = +/-7 mm (clear of vent slots at y = -14, 0, +14 mm)
    rib_sk = c.call(
        "cad_create_sketch",
        sketch_name="RibSk",
        offset_mm=2.5,
        body_name="MoldedHousing",
        document_name=doc,
        shapes=[
            {"kind": "rectangle", "center_mm": [0.0, -7.0], "width_mm": 54.0, "height_mm": 2.0},
            {"kind": "rectangle", "center_mm": [0.0, 7.0], "width_mm": 54.0, "height_mm": 2.0},
        ],
    )
    c.call(
        "cad_extrude_from_sketch",
        sketch_name=rib_sk["sketch_name"],
        length_mm=12.0,
        body_name="MoldedHousing",
        document_name=doc,
    )
    slot_sk = c.call(
        "cad_create_sketch",
        sketch_name="VentSlotSk",
        offset_mm=2.5,
        body_name="MoldedHousing",
        document_name=doc,
        shapes=[{"kind": "slot", "center_mm": [0.0, -14.0], "length_mm": 18.0, "width_mm": 4.0}],
    )
    slot_cut = c.call(
        "cad_extrude_from_sketch",
        sketch_name=slot_sk["sketch_name"],
        cut=True,
        extent_type="ThroughAll",
        body_name="MoldedHousing",
        document_name=doc,
    )
    pat = c.call(
        "cad_linear_pattern",
        occurrences=3,
        length_mm=28.0,
        axis="Y",
        feature_names=[slot_cut["feature_name"]],
        body_name="MoldedHousing",
        document_name=doc,
    )
    _check_body(c, doc, "MoldedHousing")
    bbox = c.call("cad_get_bounding_box", body_name="MoldedHousing", document_name=doc)
    assert all(
        _approx(a, b, abs_tol=0.5) for a, b in zip(bbox["size_mm"], [70.0, 50.0, 28.0], strict=True)
    )
    assert 15_000.0 < pat["verification"]["volume_mm3"] < 35_000.0
    artifacts = _export_and_render(
        c, out_dir, "15_molded_housing_draft_ribs", doc, "MoldedHousing", w, h
    )
    return ModelBuildOutput(
        volume_mm3=pat["verification"]["volume_mm3"],
        size_mm=bbox["size_mm"],
        artifacts=artifacts,
    )


def _build_16_spline_cam_pattern_mirror(
    c: McpToolClient, out_dir: Path, w: int, h: int
) -> ModelBuildOutput:
    doc = c.call("cad_new_document", name="M16_SplineCam")["name"]
    radii = [32.0, 24.0, 20.0, 18.0, 18.0, 18.0, 20.0, 24.0]
    cam_pts = [
        [
            r * math.cos(2.0 * math.pi * i / len(radii)),
            r * math.sin(2.0 * math.pi * i / len(radii)),
        ]
        for i, r in enumerate(radii)
    ]
    cam_sk = c.call(
        "cad_create_sketch",
        sketch_name="CamLobeSk",
        body_name="SplineCam",
        document_name=doc,
        shapes=[{"kind": "spline", "closed": True, "points_mm": cam_pts}],
    )
    c.call(
        "cad_extrude_from_sketch",
        sketch_name=cam_sk["sketch_name"],
        length_mm=12.0,
        body_name="SplineCam",
        document_name=doc,
    )
    c.call(
        "cad_create_hole",
        diameter_mm=12.0,
        through_all=True,
        center_mm=[0.0, 0.0],
        offset_mm=12.0,
        body_name="SplineCam",
        document_name=doc,
    )
    lite = c.call(
        "cad_create_hole",
        diameter_mm=5.0,
        through_all=True,
        center_mm=[16.0, 6.0],
        offset_mm=12.0,
        body_name="SplineCam",
        document_name=doc,
    )
    c.call(
        "cad_mirror_features",
        mirror_plane="FrontXZ",
        feature_names=[lite["feature_name"]],
        body_name="SplineCam",
        document_name=doc,
    )
    pin = c.call(
        "cad_extrude_cylinder",
        radius_mm=2.0,
        height_mm=6.0,
        center_mm=[-12.0, 0.0],
        offset_mm=12.0,
        body_name="SplineCam",
        document_name=doc,
    )
    c.call(
        "cad_circular_pattern",
        occurrences=3,
        axis="Z",
        angle_deg=180.0,
        feature_names=[pin["feature_name"]],
        body_name="SplineCam",
        document_name=doc,
    )
    datum = c.call(
        "cad_create_datum_plane",
        base_plane="TopXY",
        offset_mm=12.0,
        angle_deg=15.0,
        rotation_axis="Y",
        plane_name="CamDatum",
        body_name="SplineCam",
        document_name=doc,
    )
    boss_sk = c.call(
        "cad_create_sketch",
        plane=datum["plane_name"],
        sketch_name="KeyBossSk",
        body_name="SplineCam",
        document_name=doc,
        shapes=[{"kind": "circle", "radius_mm": 3.0, "center_mm": [20.0, 0.0]}],
    )
    boss = c.call(
        "cad_extrude_from_sketch",
        sketch_name=boss_sk["sketch_name"],
        length_mm=10.0,
        body_name="SplineCam",
        document_name=doc,
    )
    _check_body(c, doc, "SplineCam")
    bbox = c.call("cad_get_bounding_box", body_name="SplineCam", document_name=doc)
    assert 10_000.0 < boss["verification"]["volume_mm3"] < 25_000.0
    assert bbox["size_mm"][0] > 45.0 and bbox["size_mm"][2] >= 18.0
    artifacts = _export_and_render(
        c, out_dir, "16_spline_cam_pattern_mirror", doc, "SplineCam", w, h
    )
    return ModelBuildOutput(
        volume_mm3=boss["verification"]["volume_mm3"],
        size_mm=bbox["size_mm"],
        artifacts=artifacts,
    )


def _build_17_sheet_metal_chassis(
    c: McpToolClient, out_dir: Path, w: int, h: int
) -> ModelBuildOutput:
    doc = c.call("cad_new_document", name="M17_SheetMetal")["name"]
    c.call(
        "cad_sheet_metal_base_wall",
        length_mm=120.0,
        width_mm=80.0,
        thickness_mm=1.5,
        bend_radius_mm=2.0,
        k_factor=0.40,
        body_name="Chassis",
        document_name=doc,
    )
    c.call(
        "cad_sheet_metal_flange",
        edge_side="+X",
        flange_length_mm=25.0,
        bend_angle_deg=90.0,
        body_name="Chassis",
        document_name=doc,
    )
    c.call(
        "cad_sheet_metal_flange",
        edge_side="-X",
        flange_length_mm=25.0,
        bend_angle_deg=90.0,
        body_name="Chassis",
        document_name=doc,
    )
    hem = c.call(
        "cad_sheet_metal_hem",
        edge_side="+Y",
        hem_length_mm=8.0,
        body_name="Chassis",
        document_name=doc,
    )
    assert hem["bend_count"] == 3
    _check_body(c, doc, "Chassis")
    bbox = c.call("cad_get_bounding_box", body_name="Chassis", document_name=doc)

    dxf_path = out_dir / "17_sheet_metal_chassis.dxf"
    dxf = c.call(
        "cad_export_flat_pattern_dxf",
        output_path=str(dxf_path),
        body_name="Chassis",
        document_name=doc,
    )
    expected_ba90 = (math.pi / 2.0) * (2.0 + 0.40 * 1.5)
    expected_ba180 = math.pi * (1.0 + 0.40 * 1.5)
    assert dxf["bend_count"] == 3
    assert _approx(dxf["flat_length_mm"], 120.0 + 2.0 * (25.0 + expected_ba90), rel_tol=1e-3)
    assert _approx(dxf["flat_width_mm"], 80.0 + 8.0 + expected_ba180, rel_tol=1e-3)
    verify_dxf_r12_file(dxf_path)

    artifacts = _export_and_render(c, out_dir, "17_sheet_metal_chassis", doc, "Chassis", w, h)
    artifacts.append(str(dxf_path))
    return ModelBuildOutput(
        volume_mm3=hem["verification"]["volume_mm3"],
        size_mm=bbox["size_mm"],
        artifacts=artifacts,
        notes=f"flat={dxf['flat_length_mm']:.1f}x{dxf['flat_width_mm']:.1f} mm, bends=3",
    )


def _build_18_gearbox_assembly_and_draft(
    c: McpToolClient, out_dir: Path, w: int, h: int
) -> ModelBuildOutput:
    doc = c.call("cad_new_document", name="M18_GearboxAsm")["name"]
    c.call(
        "cad_extrude_box",
        length_mm=180.0,
        width_mm=90.0,
        height_mm=10.0,
        origin_mm=[-90.0, -45.0, 0.0],
        body_name="BasePlate",
        document_name=doc,
    )
    pinion = c.call(
        "cad_create_gear",
        teeth=16,
        module_or_dp=2.0,
        face_width_mm=12.0,
        standard="ISO",
        backlash_mm=0.15,
        bore_diameter_mm=8.0,
        mating_teeth=32,
        points_per_flank=5,
        body_name="PinionGear",
        document_name=doc,
    )
    cd = float(pinion["spec"]["mating_center_distance_mm"])
    assert _approx(cd, 48.0, abs_tol=1e-4)
    c.call(
        "cad_create_gear",
        teeth=32,
        module_or_dp=2.0,
        face_width_mm=12.0,
        standard="ISO",
        backlash_mm=0.15,
        bore_diameter_mm=12.0,
        points_per_flank=5,
        body_name="DrivenGear",
        document_name=doc,
    )
    c.call(
        "cad_extrude_cylinder",
        radius_mm=4.0,
        height_mm=16.0,
        body_name="MountPost",
        document_name=doc,
    )
    for bname in ("BasePlate", "PinionGear", "DrivenGear", "MountPost"):
        _check_body(c, doc, bname)

    asm = c.call("cad_new_assembly", name="GearboxAsm", document_name=doc)
    asm_name = str(asm["assembly_name"])
    c_base = c.call(
        "cad_add_component", source_object="BasePlate", assembly_name=asm_name, document_name=doc
    )
    c_pin = c.call(
        "cad_add_component",
        source_object="PinionGear",
        position_mm=[0.0, 0.0, 60.0],
        assembly_name=asm_name,
        document_name=doc,
    )
    c.call(
        "cad_add_component",
        source_object="DrivenGear",
        position_mm=[cd, 0.0, 10.0],
        rotation_deg=[0.0, 0.0, 360.0 / (2.0 * 32.0)],
        assembly_name=asm_name,
        document_name=doc,
    )
    c.call(
        "cad_add_component",
        source_object="MountPost",
        use_link=True,
        position_mm=[-75.0, 32.0, 10.0],
        assembly_name=asm_name,
        document_name=doc,
    )
    c.call(
        "cad_add_component",
        source_object="MountPost",
        use_link=True,
        position_mm=[75.0, 32.0, 10.0],
        assembly_name=asm_name,
        document_name=doc,
    )
    c.call(
        "cad_ground_component",
        component_name=c_base["component_name"],
        assembly_name=asm_name,
        document_name=doc,
    )
    base_top = c.call_list(
        "cad_query_faces", body_name="BasePlate", document_name=doc, normal_axis="+Z"
    )[0]
    pin_bot = c.call_list(
        "cad_query_faces", body_name="PinionGear", document_name=doc, normal_axis="-Z"
    )[0]
    joint = c.call(
        "cad_add_joint",
        component1=c_base["component_name"],
        component2=c_pin["component_name"],
        element1=base_top["name"],
        element2=pin_bot["name"],
        joint_type="Fixed",
        flip=True,
        assembly_name=asm_name,
        document_name=doc,
    )
    assert joint["solve_status"] == 0
    assert _approx(joint["component2_position_mm"][2], 10.0, abs_tol=0.1)

    intf = c.call("cad_check_interference", assembly_name=asm_name, document_name=doc)
    assert intf["has_interference"] is False, f"Unexpected interference: {intf['interferences']}"

    bom = c.call("cad_extract_bom", density_g_cm3=7.85, assembly_name=asm_name, document_name=doc)
    assert bom["total_components"] == 5
    assert bom["unique_parts"] == 4
    total_vol = sum(item["unit_volume_mm3"] * item["quantity"] for item in bom["items"])

    # TechDraw 2D engineering drawing (A3 Landscape, 4 views, dimensions, BOM table)
    drawing = c.call(
        "cad_new_drawing",
        template="A3_Landscape",
        title="2:1 Gearbox Reduction Assembly",
        author="FusedMfg",
        document_name=doc,
    )
    page_name = str(drawing["page_name"])
    views = c.call(
        "cad_add_drawing_views",
        source_objects=[asm_name],
        views=["front", "top", "right", "isometric"],
        page_name=page_name,
        document_name=doc,
    )
    assert len(views["views_added"]) == 4
    comps = c.call_list("cad_list_components", assembly_name=asm_name, document_name=doc)
    assert len(comps) == 5
    pos_by_name = {comp["name"]: comp["position_mm"] for comp in comps}
    assert all(
        _approx(a, b, abs_tol=0.1)
        for a, b in zip(pos_by_name["DrivenGear"], [cd, 0.0, 10.0], strict=True)
    )
    post_positions = sorted(
        (p for name, p in pos_by_name.items() if "MountPost" in name),
        key=lambda p: p[0],
    )
    assert len(post_positions) == 2
    assert all(
        _approx(a, b, abs_tol=0.1)
        for a, b in zip(post_positions[0], [-75.0, 32.0, 10.0], strict=True)
    )
    assert all(
        _approx(a, b, abs_tol=0.1)
        for a, b in zip(post_positions[1], [75.0, 32.0, 10.0], strict=True)
    )

    dim1 = c.call(
        "cad_add_drawing_dimension",
        label="Center Distance",
        value_mm=cd,
        page_name=page_name,
        document_name=doc,
    )
    dim2 = c.call(
        "cad_add_drawing_dimension",
        label="Base Plate Length",
        value_mm=180.0,
        page_name=page_name,
        document_name=doc,
    )
    assert dim1["dimension_count"] == 1
    assert dim2["dimension_count"] == 2
    bom_tbl = c.call(
        "cad_add_bom_table", assembly_name=asm_name, page_name=page_name, document_name=doc
    )
    assert bom_tbl["row_count"] == 4
    assert bom_tbl["total_components"] == 5

    pdf_path = out_dir / "18_gearbox_assembly_and_draft.pdf"
    svg_path = out_dir / "18_gearbox_assembly_and_draft.svg"
    pdf_res = c.call(
        "cad_export_drawing", output_path=str(pdf_path), page_name=page_name, document_name=doc
    )
    svg_res = c.call(
        "cad_export_drawing", output_path=str(svg_path), page_name=page_name, document_name=doc
    )
    assert pdf_res["visible_edge_count"] > 20
    assert svg_res["visible_edge_count"] > 20
    verify_pdf_file(pdf_path)
    verify_svg_file(svg_path)
    svg_txt = svg_path.read_text(encoding="utf-8")
    assert "Center Distance" in svg_txt and "Base Plate Length" in svg_txt

    artifacts = _export_and_render(
        c,
        out_dir,
        "18_gearbox_assembly_and_draft",
        doc,
        asm_name,
        w,
        h,
        expected_object_count=5,
    )
    artifacts.extend([str(pdf_path), str(svg_path)])
    base_bb = c.call("cad_get_bounding_box", body_name="BasePlate", document_name=doc)
    post_bb = c.call("cad_get_bounding_box", body_name="MountPost", document_name=doc)
    asm_z = post_bb["size_mm"][2] + base_bb["size_mm"][2]
    return ModelBuildOutput(
        volume_mm3=total_vol,
        size_mm=[base_bb["size_mm"][0], base_bb["size_mm"][1], asm_z],
        artifacts=artifacts,
        notes=f"5 parts (4 unique), 0 interference, CD={cd:.1f} mm, PDF+SVG",
    )


BENCHMARK_MODELS: tuple[BenchmarkModelSpec, ...] = (
    BenchmarkModelSpec(
        "01_iso_spur_gear",
        "Power Transmission",
        "ISO 53 Spur Gear (Z=24, m=2.0) + DIN 6885 Keyway",
        ("step", "brep", "png"),
        _build_01_iso_spur_gear,
    ),
    BenchmarkModelSpec(
        "02_ansi_helical_pinion",
        "Power Transmission",
        "ANSI / AGMA 2001 Helical Pinion (Z=18, DP=12, β=15°)",
        ("step", "brep", "png"),
        _build_02_ansi_helical_pinion,
    ),
    BenchmarkModelSpec(
        "03_gear_reduction_plate",
        "Power Transmission",
        "Matched 2:1 Gear Reduction Bearing Plate",
        ("step", "png"),
        _build_03_gear_reduction_plate,
    ),
    BenchmarkModelSpec(
        "04_iso_m12_hex_bolt",
        "Fasteners & Threads",
        "ISO M12x1.75 Hex Machine Bolt (3D Physical Thread)",
        ("step", "png"),
        _build_04_iso_m12_hex_bolt,
    ),
    BenchmarkModelSpec(
        "05_ansi_quarter20_nut",
        "Fasteners & Threads",
        "ANSI 1/4-20 UNC Hex Nut (3D Internal Thread)",
        ("step", "png"),
        _build_05_ansi_quarter20_nut,
    ),
    BenchmarkModelSpec(
        "06_stepped_drive_shaft",
        "Fasteners & Threads",
        "Stepped Turned Drive Shaft + M10x1.25 Fine End",
        ("step", "png"),
        _build_06_stepped_drive_shaft,
    ),
    BenchmarkModelSpec(
        "07_nema17_mount_plate",
        "Brackets & Enclosures",
        "NEMA-17 Stepper Motor Mounting Plate",
        ("step", "png"),
        _build_07_nema17_mount_plate,
    ),
    BenchmarkModelSpec(
        "08_gusseted_l_bracket",
        "Brackets & Enclosures",
        "L-Bracket with M6 Tapped Holes & Chamfers",
        ("step", "png"),
        _build_08_gusseted_l_bracket,
    ),
    BenchmarkModelSpec(
        "09_electronics_enclosure",
        "Brackets & Enclosures",
        "Electronics Enclosure Base with PCB Standoffs & Cable Gland",
        ("step", "3mf", "png"),
        _build_09_electronics_enclosure,
    ),
    BenchmarkModelSpec(
        "10_six_bolt_pipe_flange",
        "Fluid & Aerospace",
        "6-Bolt Raised-Face Pipe Flange",
        ("step", "brep", "png"),
        _build_10_six_bolt_pipe_flange,
    ),
    BenchmarkModelSpec(
        "11_manifold_block",
        "Fluid & Aerospace",
        "Cross-Drilled Hydraulic Manifold Block",
        ("step", "png"),
        _build_11_manifold_block,
    ),
    BenchmarkModelSpec(
        "12_bearing_pillow_block",
        "Mechanical Housings",
        "Parametric 608 Bearing Pillow Block",
        ("step", "png"),
        _build_12_bearing_pillow_block,
    ),
    BenchmarkModelSpec(
        "13_lofted_transition_duct",
        "Aerospace & HVAC",
        "Round-to-Square Lofted Transition Duct",
        ("step", "brep", "png"),
        _build_13_lofted_transition_duct,
    ),
    BenchmarkModelSpec(
        "14_swept_hydraulic_tube",
        "Fluid & Aerospace",
        "Bent Hydraulic Tube via 3D Sweep",
        ("step", "png"),
        _build_14_swept_hydraulic_tube,
    ),
    BenchmarkModelSpec(
        "15_molded_housing_draft_ribs",
        "Injection Molding",
        "Drafted & Shelled Housing with Stiffening Ribs & Slots",
        ("step", "png"),
        _build_15_molded_housing_draft_ribs,
    ),
    BenchmarkModelSpec(
        "16_spline_cam_pattern_mirror",
        "Aerospace & HVAC",
        "B-Spline Cam Profile with Pattern, Mirror & Angled Datum",
        ("step", "png"),
        _build_16_spline_cam_pattern_mirror,
    ),
    BenchmarkModelSpec(
        "17_sheet_metal_chassis",
        "Sheet Metal",
        "Bent Sheet Metal Chassis with Flat Pattern DXF",
        ("step", "dxf", "png"),
        _build_17_sheet_metal_chassis,
    ),
    BenchmarkModelSpec(
        "18_gearbox_assembly_and_draft",
        "Assemblies & Drawings",
        "Multi-Part Gearbox Assembly & 2D TechDraw PDF",
        ("step", "pdf", "svg", "png"),
        _build_18_gearbox_assembly_and_draft,
    ),
)

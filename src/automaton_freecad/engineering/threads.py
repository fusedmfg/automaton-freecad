"""ISO 68-1 / ISO 261 Metric and ANSI / ASME B1.1 Unified screw thread calculator."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Literal

ThreadStandardName = Literal["iso_metric", "ansi_unified"]
ThreadFilter = Literal["all", "iso_metric", "ansi_unified"]

_MM_PER_INCH = 25.4
_SQRT3_OVER_2 = math.sqrt(3.0) / 2.0

# ISO 261 Standard Coarse Pitch table: Nominal Diameter (mm) -> Pitch (mm)
ISO_COARSE_PITCH: dict[float, float] = {
    1.6: 0.35,
    2.0: 0.4,
    2.5: 0.45,
    3.0: 0.5,
    3.5: 0.6,
    4.0: 0.7,
    5.0: 0.8,
    6.0: 1.0,
    7.0: 1.0,
    8.0: 1.25,
    10.0: 1.5,
    12.0: 1.75,
    14.0: 2.0,
    16.0: 2.0,
    18.0: 2.5,
    20.0: 2.5,
    22.0: 2.5,
    24.0: 3.0,
    27.0: 3.0,
    30.0: 3.5,
    33.0: 3.5,
    36.0: 4.0,
    39.0: 4.0,
    42.0: 4.5,
    45.0: 4.5,
    48.0: 5.0,
    52.0: 5.0,
    56.0: 5.5,
    60.0: 5.5,
    64.0: 6.0,
}

# ASME B1.1 Numbered Screw Sizes (#0 through #12): Number -> Major Diameter (inches)
ANSI_NUMBERED_MAJOR_IN: dict[int, float] = {
    0: 0.060,
    1: 0.073,
    2: 0.086,
    3: 0.099,
    4: 0.112,
    5: 0.125,
    6: 0.138,
    8: 0.164,
    10: 0.190,
    12: 0.216,
}

# Standard ASME B1.1 UNC / UNF / UNEF catalog: normalized key -> (major_in, tpi, series)
ANSI_CATALOG: dict[str, tuple[float, float, str]] = {
    "#0-80": (0.060, 80.0, "UNF"),
    "#1-64": (0.073, 64.0, "UNC"),
    "#1-72": (0.073, 72.0, "UNF"),
    "#2-56": (0.086, 56.0, "UNC"),
    "#2-64": (0.086, 64.0, "UNF"),
    "#3-48": (0.099, 48.0, "UNC"),
    "#3-56": (0.099, 56.0, "UNF"),
    "#4-40": (0.112, 40.0, "UNC"),
    "#4-48": (0.112, 48.0, "UNF"),
    "#5-40": (0.125, 40.0, "UNC"),
    "#5-44": (0.125, 44.0, "UNF"),
    "#6-32": (0.138, 32.0, "UNC"),
    "#6-40": (0.138, 40.0, "UNF"),
    "#8-32": (0.164, 32.0, "UNC"),
    "#8-36": (0.164, 36.0, "UNF"),
    "#10-24": (0.190, 24.0, "UNC"),
    "#10-32": (0.190, 32.0, "UNF"),
    "#12-24": (0.216, 24.0, "UNC"),
    "#12-28": (0.216, 28.0, "UNF"),
    "1/4-20": (0.250, 20.0, "UNC"),
    "1/4-28": (0.250, 28.0, "UNF"),
    "1/4-32": (0.250, 32.0, "UNEF"),
    "5/16-18": (0.3125, 18.0, "UNC"),
    "5/16-24": (0.3125, 24.0, "UNF"),
    "5/16-32": (0.3125, 32.0, "UNEF"),
    "3/8-16": (0.375, 16.0, "UNC"),
    "3/8-24": (0.375, 24.0, "UNF"),
    "3/8-32": (0.375, 32.0, "UNEF"),
    "7/16-14": (0.4375, 14.0, "UNC"),
    "7/16-20": (0.4375, 20.0, "UNF"),
    "7/16-28": (0.4375, 28.0, "UNEF"),
    "1/2-13": (0.500, 13.0, "UNC"),
    "1/2-20": (0.500, 20.0, "UNF"),
    "1/2-28": (0.500, 28.0, "UNEF"),
    "9/16-12": (0.5625, 12.0, "UNC"),
    "9/16-18": (0.5625, 18.0, "UNF"),
    "9/16-24": (0.5625, 24.0, "UNEF"),
    "5/8-11": (0.625, 11.0, "UNC"),
    "5/8-18": (0.625, 18.0, "UNF"),
    "5/8-24": (0.625, 24.0, "UNEF"),
    "3/4-10": (0.750, 10.0, "UNC"),
    "3/4-16": (0.750, 16.0, "UNF"),
    "3/4-20": (0.750, 20.0, "UNEF"),
    "7/8-9": (0.875, 9.0, "UNC"),
    "7/8-14": (0.875, 14.0, "UNF"),
    "7/8-20": (0.875, 20.0, "UNEF"),
    "1-8": (1.000, 8.0, "UNC"),
    "1-12": (1.000, 12.0, "UNF"),
    "1-20": (1.000, 20.0, "UNEF"),
    "1-1/8-7": (1.125, 7.0, "UNC"),
    "1-1/8-12": (1.125, 12.0, "UNF"),
    "1-1/4-7": (1.250, 7.0, "UNC"),
    "1-1/4-12": (1.250, 12.0, "UNF"),
    "1-1/2-6": (1.500, 6.0, "UNC"),
    "1-1/2-12": (1.500, 12.0, "UNF"),
    "2-4.5": (2.000, 4.5, "UNC"),
    "2-12": (2.000, 12.0, "UNF"),
}

_ISO_RE = re.compile(r"^M(?P<dia>\d+(?:\.\d+)?)(?:[xX](?P<pitch>\d+(?:\.\d+)?))?$", re.IGNORECASE)
_ANSI_RE = re.compile(
    r"^(?:#(?P<num>\d+)|(?P<whole>\d+)-(?P<num2>\d+)/(?P<den2>\d+)"
    r"|(?P<num1>\d+)/(?P<den1>\d+)|(?P<dec>\d+(?:\.\d+)?))"
    r'(?:\s*"?)?\s*-\s*(?P<tpi>\d+(?:\.\d+)?)'
    r"(?:\s*(?P<series>UNC|UNF|UNEF|UN))?$",
    re.IGNORECASE,
)


def _fmt_num(val: float) -> str:
    return f"{val:g}"


@dataclass(frozen=True, slots=True)
class ThreadGeometrySpec:
    """Computed ISO 68-1 / ASME B1.1 60-degree thread dimensions in millimeters."""

    designation: str
    standard: ThreadStandardName
    series: str
    major_diameter_mm: float
    pitch_mm: float
    threads_per_inch: float | None
    fundamental_triangle_height_mm: float
    pitch_diameter_mm: float
    external_minor_diameter_mm: float
    internal_minor_diameter_mm: float
    thread_depth_external_mm: float
    thread_depth_internal_mm: float
    recommended_tap_drill_mm: float
    clearance_hole_close_mm: float
    clearance_hole_normal_mm: float
    clearance_hole_loose_mm: float
    flank_angle_deg: float = 60.0


def _build_spec(
    *,
    designation: str,
    standard: ThreadStandardName,
    series: str,
    major_dia_mm: float,
    pitch_mm: float,
    tpi: float | None,
) -> ThreadGeometrySpec:
    h = _SQRT3_OVER_2 * pitch_mm
    pitch_dia = major_dia_mm - 0.75 * h
    internal_minor_dia = major_dia_mm - 1.25 * h
    external_minor_dia = major_dia_mm - (17.0 / 12.0) * h
    if external_minor_dia <= 0.0 or internal_minor_dia <= 0.0:
        raise ValueError(
            f"Pitch ({pitch_mm:.3f} mm) is too coarse for major diameter "
            f"({major_dia_mm:.3f} mm) in '{designation}'."
        )

    depth_ext = (major_dia_mm - external_minor_dia) / 2.0
    depth_int = (major_dia_mm - internal_minor_dia) / 2.0
    if standard == "iso_metric":
        tap_drill = round(major_dia_mm - pitch_mm, 2)
    else:
        tap_drill = round(major_dia_mm - 0.9743 * pitch_mm, 2)

    close_clr = round(major_dia_mm + max(0.2, 0.04 * major_dia_mm), 2)
    normal_clr = round(major_dia_mm + max(0.4, 0.08 * major_dia_mm), 2)
    loose_clr = round(major_dia_mm + max(0.8, 0.14 * major_dia_mm), 2)

    return ThreadGeometrySpec(
        designation=designation,
        standard=standard,
        series=series,
        major_diameter_mm=round(major_dia_mm, 4),
        pitch_mm=round(pitch_mm, 4),
        threads_per_inch=tpi,
        fundamental_triangle_height_mm=round(h, 4),
        pitch_diameter_mm=round(pitch_dia, 4),
        external_minor_diameter_mm=round(external_minor_dia, 4),
        internal_minor_diameter_mm=round(internal_minor_dia, 4),
        thread_depth_external_mm=round(depth_ext, 4),
        thread_depth_internal_mm=round(depth_int, 4),
        recommended_tap_drill_mm=tap_drill,
        clearance_hole_close_mm=close_clr,
        clearance_hole_normal_mm=normal_clr,
        clearance_hole_loose_mm=loose_clr,
        flank_angle_deg=60.0,
    )


def resolve_thread(designation: str) -> ThreadGeometrySpec:
    """Parse an ISO Metric or ANSI Unified designation and return exact geometry."""
    trimmed = designation.strip()
    if not trimmed:
        raise ValueError("Thread designation cannot be empty.")

    iso_match = _ISO_RE.match(trimmed)
    if iso_match:
        d = float(iso_match.group("dia"))
        if d <= 0.0:
            raise ValueError(f"ISO thread diameter must be positive (got '{designation}').")
        pitch_str = iso_match.group("pitch")
        if pitch_str is not None:
            pitch = float(pitch_str)
            if pitch <= 0.0:
                raise ValueError(f"ISO thread pitch must be positive (got '{designation}').")
            coarse = ISO_COARSE_PITCH.get(d)
            series = (
                "ISO Coarse" if coarse is not None and abs(coarse - pitch) < 1e-6 else "ISO Fine"
            )
        else:
            coarse = ISO_COARSE_PITCH.get(d)
            if coarse is None:
                raise ValueError(
                    f"Unknown standard ISO coarse thread size '{designation}'. "
                    f"Specify pitch explicitly as 'M{_fmt_num(d)}x<pitch>'."
                )
            pitch = coarse
            series = "ISO Coarse"
        return _build_spec(
            designation=f"M{_fmt_num(d)}x{_fmt_num(pitch)}",
            standard="iso_metric",
            series=series,
            major_dia_mm=d,
            pitch_mm=pitch,
            tpi=None,
        )

    ansi_match = _ANSI_RE.match(trimmed)
    if ansi_match:
        if ansi_match.group("num") is not None:
            screw_no = int(ansi_match.group("num"))
            if screw_no not in ANSI_NUMBERED_MAJOR_IN:
                valid = ", ".join(f"#{k}" for k in sorted(ANSI_NUMBERED_MAJOR_IN))
                raise ValueError(
                    f"Unknown ANSI numbered screw size '#{screw_no}'. Expected one of: {valid}."
                )
            major_in = ANSI_NUMBERED_MAJOR_IN[screw_no]
            size_label = f"#{screw_no}"
        elif ansi_match.group("whole") is not None:
            whole = float(ansi_match.group("whole"))
            num2 = float(ansi_match.group("num2"))
            den2 = float(ansi_match.group("den2"))
            if den2 <= 0.0:
                raise ValueError(
                    f"Thread fraction denominator must be positive (got '{designation}')."
                )
            major_in = whole + (num2 / den2)
            size_label = f"{_fmt_num(whole)}-{_fmt_num(num2)}/{_fmt_num(den2)}"
        elif ansi_match.group("num1") is not None:
            num1 = float(ansi_match.group("num1"))
            den1 = float(ansi_match.group("den1"))
            if den1 <= 0.0:
                raise ValueError(
                    f"Thread fraction denominator must be positive (got '{designation}')."
                )
            major_in = num1 / den1
            size_label = f"{_fmt_num(num1)}/{_fmt_num(den1)}"
        else:
            major_in = float(ansi_match.group("dec"))
            size_label = _fmt_num(major_in)

        if major_in <= 0.0:
            raise ValueError(f"Thread major diameter must be positive (got '{designation}').")
        tpi = float(ansi_match.group("tpi"))
        if tpi <= 0.0:
            raise ValueError(f"Threads per inch (TPI) must be positive (got '{designation}').")

        lookup_key = f"{size_label}-{_fmt_num(tpi)}"
        series_group = ansi_match.group("series")
        catalog_entry = ANSI_CATALOG.get(lookup_key)
        if series_group:
            series = series_group.upper()
            if catalog_entry is not None and catalog_entry[2] != series:
                raise ValueError(
                    f"Series mismatch for '{designation}': catalog lists '{lookup_key}' as "
                    f"'{catalog_entry[2]}', not '{series}'."
                )
        elif catalog_entry is not None:
            series = catalog_entry[2]
        else:
            series = "UN"

        return _build_spec(
            designation=f"{size_label}-{_fmt_num(tpi)} {series}",
            standard="ansi_unified",
            series=series,
            major_dia_mm=major_in * _MM_PER_INCH,
            pitch_mm=_MM_PER_INCH / tpi,
            tpi=tpi,
        )

    raise ValueError(
        f"Unsupported thread designation '{designation}'. "
        "Examples: 'M8', 'M10x1.25', '1/4-20 UNC', '#10-32 UNF', '3/8-16'."
    )


def list_standard_threads(standard: ThreadFilter = "all") -> list[str]:
    """List standard catalog thread designations."""
    out: list[str] = []
    if standard in ("all", "iso_metric"):
        for dia, pitch in sorted(ISO_COARSE_PITCH.items()):
            out.append(f"M{_fmt_num(dia)}x{_fmt_num(pitch)}")
    if standard in ("all", "ansi_unified"):
        for key, (_major, _tpi, series) in ANSI_CATALOG.items():
            out.append(f"{key} {series}")
    return out


def generate_helical_cut_profile_mm(
    spec: ThreadGeometrySpec,
    *,
    internal: bool,
    axial_start_mm: float = 0.0,
) -> list[tuple[float, float]]:
    """Generate a 4-point 60-degree thread groove cutter in the (R, Z) plane in millimeters.

    Half-width is clamped strictly below 0.485 * pitch so adjacent helical turns never
    self-intersect during OpenCASCADE SubtractiveHelix sweeps.
    """
    if not math.isfinite(axial_start_mm):
        raise ValueError(f"axial_start_mm must be finite (got {axial_start_mm}).")
    p = spec.pitch_mm
    overshoot = max(0.05 * p, 0.02)
    tan30 = 1.0 / math.sqrt(3.0)
    max_half_width = 0.485 * p
    zc = axial_start_mm + p / 2.0

    if not internal:
        # ISO 68-1 external thread: root flat at d3 = d - 17H/12 is P/6 (half_flat = P/12),
        # yielding the standard P/8 crest flat at major diameter d.
        r_major = spec.major_diameter_mm / 2.0
        r_root = spec.external_minor_diameter_mm / 2.0
        r_outer = r_major + overshoot
        half_flat_root = p / 12.0
        half_outer = min(max_half_width, half_flat_root + (r_outer - r_root) * tan30)
        return [
            (r_root, zc - half_flat_root),
            (r_outer, zc - half_outer),
            (r_outer, zc + half_outer),
            (r_root, zc + half_flat_root),
        ]

    # ISO 68-1 internal thread: root flat at major diameter D is P/8 (half_flat = P/16),
    # yielding the standard P/4 crest flat at minor diameter D1 = D - 5H/4.
    r_minor = spec.internal_minor_diameter_mm / 2.0
    r_major = spec.major_diameter_mm / 2.0
    r_inner = max(0.05, r_minor - overshoot)
    half_flat_root = p / 16.0
    half_inner = min(max_half_width, half_flat_root + (r_major - r_inner) * tan30)
    return [
        (r_inner, zc - half_inner),
        (r_major, zc - half_flat_root),
        (r_major, zc + half_flat_root),
        (r_inner, zc + half_inner),
    ]

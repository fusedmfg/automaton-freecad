"""ISO 53 / DIN 3960 and ANSI / AGMA 2001 involute spur & helical gear calculator."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

GearStandardName = Literal["ISO", "Metric", "DIN", "ANSI", "AGMA", "DP"]

_MM_PER_INCH = 25.4


def lookup_keyway_din6885(bore_mm: float) -> tuple[float, float]:
    """Return (width_mm, depth_mm) for a DIN 6885 parallel keyway given bore diameter."""
    if not math.isfinite(bore_mm) or bore_mm < 6.0 or bore_mm > 110.0:
        raise ValueError(
            f"DIN 6885 keyway lookup requires bore_diameter_mm in [6, 110] (got {bore_mm})."
        )
    if bore_mm <= 8.0:
        return (2.0, 1.0)
    if bore_mm <= 10.0:
        return (3.0, 1.4)
    if bore_mm <= 12.0:
        return (4.0, 1.8)
    if bore_mm <= 17.0:
        return (5.0, 2.3)
    if bore_mm <= 22.0:
        return (6.0, 2.8)
    if bore_mm <= 30.0:
        return (8.0, 3.3)
    if bore_mm <= 38.0:
        return (10.0, 3.3)
    if bore_mm <= 44.0:
        return (12.0, 3.3)
    if bore_mm <= 50.0:
        return (14.0, 3.8)
    if bore_mm <= 58.0:
        return (16.0, 4.3)
    if bore_mm <= 65.0:
        return (18.0, 4.4)
    if bore_mm <= 75.0:
        return (20.0, 4.9)
    if bore_mm <= 85.0:
        return (22.0, 5.4)
    if bore_mm <= 95.0:
        return (25.0, 5.4)
    return (28.0, 6.4)


@dataclass(frozen=True, slots=True)
class GearGeometrySpec:
    """Computed ISO 53 / ANSI AGMA 2001 gear geometry in millimeters."""

    standard: Literal["iso_metric_module", "ansi_agma_dp"]
    teeth: int
    normal_module_mm: float
    transverse_module_mm: float
    diametral_pitch: float
    pressure_angle_normal_deg: float
    pressure_angle_transverse_deg: float
    helix_angle_deg: float
    left_hand_helix: bool
    profile_shift: float
    backlash_mm: float
    pitch_diameter_mm: float
    base_diameter_mm: float
    tip_diameter_mm: float
    root_diameter_mm: float
    addendum_mm: float
    dedendum_mm: float
    whole_depth_mm: float
    circular_pitch_mm: float
    tooth_thickness_at_pitch_mm: float
    face_width_mm: float
    helical_lead_mm: float | None
    bore_diameter_mm: float | None
    keyway_width_mm: float | None
    keyway_depth_mm: float | None
    mating_center_distance_mm: float | None


def calculate_gear(
    *,
    teeth: int,
    module_or_dp: float,
    face_width_mm: float = 10.0,
    standard: str = "ISO",
    pressure_angle_deg: float = 20.0,
    helix_angle_deg: float = 0.0,
    left_hand_helix: bool = False,
    profile_shift: float = 0.0,
    backlash_mm: float = 0.0,
    bore_diameter_mm: float | None = None,
    include_keyway: bool = False,
    mating_teeth: int | None = None,
) -> GearGeometrySpec:
    """Calculate exact involute spur or helical gear dimensions."""
    for val, name in (
        (module_or_dp, "module_or_dp"),
        (face_width_mm, "face_width_mm"),
        (pressure_angle_deg, "pressure_angle_deg"),
        (helix_angle_deg, "helix_angle_deg"),
        (profile_shift, "profile_shift"),
        (backlash_mm, "backlash_mm"),
    ):
        if not math.isfinite(val):
            raise ValueError(f"{name} must be finite (got {val}).")
    if bore_diameter_mm is not None and not math.isfinite(bore_diameter_mm):
        raise ValueError(f"bore_diameter_mm must be finite (got {bore_diameter_mm}).")

    if teeth < 6 or teeth > 300:
        raise ValueError("Teeth count must be between 6 and 300.")
    if module_or_dp <= 0.0:
        raise ValueError("Module or Diametral Pitch must be positive.")
    if face_width_mm <= 0.0:
        raise ValueError("Face width must be positive.")
    if pressure_angle_deg < 10.0 or pressure_angle_deg > 35.0:
        raise ValueError("Pressure angle must be between 10 and 35 degrees.")
    if abs(helix_angle_deg) > 45.0:
        raise ValueError("Helix angle must be between -45 and 45 degrees.")
    if backlash_mm < 0.0:
        raise ValueError("Backlash must be non-negative.")
    if mating_teeth is not None and (mating_teeth < 6 or mating_teeth > 300):
        raise ValueError("Mating teeth count must be between 6 and 300.")

    # Negative helix angle encodes left-hand helix (XOR with explicit left_hand_helix flag).
    effective_left_hand = left_hand_helix ^ (helix_angle_deg < 0.0)

    std_upper = standard.strip().upper()
    if std_upper in ("ANSI", "AGMA", "DP"):
        std_key: Literal["iso_metric_module", "ansi_agma_dp"] = "ansi_agma_dp"
        mn = _MM_PER_INCH / module_or_dp
        dp = module_or_dp
    elif std_upper in ("ISO", "METRIC", "DIN"):
        std_key = "iso_metric_module"
        mn = module_or_dp
        dp = _MM_PER_INCH / module_or_dp
    else:
        raise ValueError(
            f"Unsupported gear standard '{standard}'. Expected ISO, Metric, DIN, ANSI, AGMA, or DP."
        )

    beta_rad = math.radians(abs(helix_angle_deg))
    alpha_n_rad = math.radians(pressure_angle_deg)
    mt = mn / math.cos(beta_rad)
    alpha_t_rad = math.atan(math.tan(alpha_n_rad) / math.cos(beta_rad))
    alpha_t_deg = math.degrees(alpha_t_rad)

    addendum = mn * (1.0 + profile_shift)
    dedendum = mn * (1.25 - profile_shift)
    pitch_dia = teeth * mt
    base_dia = pitch_dia * math.cos(alpha_t_rad)
    tip_dia = pitch_dia + 2.0 * addendum
    root_dia = pitch_dia - 2.0 * dedendum
    if root_dia <= 0.0:
        raise ValueError(
            f"Invalid gear geometry: root diameter ({root_dia:.2f} mm) is non-positive."
        )

    circular_pitch = math.pi * mt
    # ISO 53 / DIN 3960: s_t = s_n / cos(beta) = mt * (pi/2 + 2 * x * tan(alpha_n))
    tooth_thickness = (
        mt * (math.pi / 2.0 + 2.0 * profile_shift * math.tan(alpha_n_rad)) - backlash_mm
    )
    if tooth_thickness <= 0.0:
        raise ValueError(
            f"Invalid gear geometry: tooth thickness ({tooth_thickness:.3f} mm) is non-positive."
        )

    helical_lead = (math.pi * pitch_dia / math.tan(beta_rad)) if beta_rad > 1e-6 else None

    key_w: float | None = None
    key_d: float | None = None
    if bore_diameter_mm is not None:
        if bore_diameter_mm <= 0.0:
            raise ValueError("Bore diameter must be positive.")
        if bore_diameter_mm >= root_dia - mn:
            raise ValueError(
                f"Bore diameter ({bore_diameter_mm:.2f} mm) is too large for "
                f"root diameter ({root_dia:.2f} mm)."
            )
        if include_keyway:
            key_w, key_d = lookup_keyway_din6885(bore_diameter_mm)
            if (bore_diameter_mm / 2.0 + key_d) >= (root_dia / 2.0 - 0.5 * mn):
                raise ValueError(
                    f"DIN 6885 keyway depth ({key_d:.2f} mm) leaves insufficient rim below "
                    f"root diameter ({root_dia:.2f} mm)."
                )

    center_distance = (
        round((pitch_dia + mating_teeth * mt) / 2.0, 4) if mating_teeth is not None else None
    )

    return GearGeometrySpec(
        standard=std_key,
        teeth=teeth,
        normal_module_mm=round(mn, 4),
        transverse_module_mm=round(mt, 4),
        diametral_pitch=round(dp, 4),
        pressure_angle_normal_deg=pressure_angle_deg,
        pressure_angle_transverse_deg=round(alpha_t_deg, 4),
        helix_angle_deg=abs(helix_angle_deg),
        left_hand_helix=effective_left_hand,
        profile_shift=profile_shift,
        backlash_mm=backlash_mm,
        pitch_diameter_mm=round(pitch_dia, 4),
        base_diameter_mm=round(base_dia, 4),
        tip_diameter_mm=round(tip_dia, 4),
        root_diameter_mm=round(root_dia, 4),
        addendum_mm=round(addendum, 4),
        dedendum_mm=round(dedendum, 4),
        whole_depth_mm=round(addendum + dedendum, 4),
        circular_pitch_mm=round(circular_pitch, 4),
        tooth_thickness_at_pitch_mm=round(tooth_thickness, 4),
        face_width_mm=face_width_mm,
        helical_lead_mm=round(helical_lead, 4) if helical_lead is not None else None,
        bore_diameter_mm=bore_diameter_mm,
        keyway_width_mm=key_w,
        keyway_depth_mm=key_d,
        mating_center_distance_mm=center_distance,
    )


def generate_involute_profile_mm(
    spec: GearGeometrySpec,
    points_per_flank: int = 6,
) -> list[tuple[float, float]]:
    """Generate a closed 2D involute gear perimeter in millimeters centered at (0, 0)."""
    if isinstance(points_per_flank, bool) or not (4 <= points_per_flank <= 24):
        raise ValueError(
            f"points_per_flank must be an integer in [4, 24] (got {points_per_flank!r})."
        )
    ppf = points_per_flank

    r_pitch = spec.pitch_diameter_mm / 2.0
    r_base = spec.base_diameter_mm / 2.0
    r_tip = spec.tip_diameter_mm / 2.0
    r_root = spec.root_diameter_mm / 2.0
    alpha_t = math.radians(spec.pressure_angle_transverse_deg)

    inv_alpha = math.tan(alpha_t) - alpha_t
    half_tooth_angle_pitch = (spec.tooth_thickness_at_pitch_mm / r_pitch) / 2.0
    half_tooth_angle_base = half_tooth_angle_pitch + inv_alpha

    r_start = max(r_base, r_root)
    t_start = math.sqrt((r_start * r_start) / (r_base * r_base) - 1.0) if r_start > r_base else 0.0
    t_tip = math.sqrt((r_tip * r_tip) / (r_base * r_base) - 1.0)

    right_flank: list[tuple[float, float]] = []
    if r_root < r_base:
        right_flank.append((r_root, -half_tooth_angle_base))
    for i in range(ppf + 1):
        t = t_start + (t_tip - t_start) * i / ppf
        r = r_base * math.sqrt(1.0 + t * t)
        phi = t - math.atan(t)
        theta = -half_tooth_angle_base + phi
        if theta >= 0.0:
            if right_flank:
                r_prev, th_prev = right_flank[-1]
                if th_prev < 0.0 and theta > th_prev:
                    frac = -th_prev / (theta - th_prev)
                    r = r_prev + frac * (r - r_prev)
            right_flank.append((r, 0.0))
            break
        right_flank.append((r, theta))

    pointed_tip = right_flank[-1][1] >= -1e-9
    tip_r = right_flank[-1][0]
    flank_body = right_flank[:-1] if pointed_tip else right_flank

    pitch_angle = 2.0 * math.pi / spec.teeth
    perimeter: list[tuple[float, float]] = []
    for k in range(spec.teeth):
        tooth_center = k * pitch_angle
        for r, theta in flank_body:
            a = tooth_center + theta
            perimeter.append((r * math.cos(a), r * math.sin(a)))
        if pointed_tip:
            perimeter.append((tip_r * math.cos(tooth_center), tip_r * math.sin(tooth_center)))
        elif -flank_body[-1][1] > 1e-4:
            perimeter.append((r_tip * math.cos(tooth_center), r_tip * math.sin(tooth_center)))
        for r, theta in reversed(flank_body):
            a = tooth_center - theta
            perimeter.append((r * math.cos(a), r * math.sin(a)))
        root_mid = tooth_center + pitch_angle / 2.0
        perimeter.append((r_root * math.cos(root_mid), r_root * math.sin(root_mid)))

    return perimeter

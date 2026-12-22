"""Pure-Python ISO and ANSI mechanical engineering standards calculators."""

from automaton_freecad.engineering.gears import (
    GearGeometrySpec,
    calculate_gear,
    generate_involute_profile_mm,
)
from automaton_freecad.engineering.threads import (
    ThreadGeometrySpec,
    generate_helical_cut_profile_mm,
    list_standard_threads,
    resolve_thread,
)

__all__ = [
    "GearGeometrySpec",
    "ThreadGeometrySpec",
    "calculate_gear",
    "generate_helical_cut_profile_mm",
    "generate_involute_profile_mm",
    "list_standard_threads",
    "resolve_thread",
]

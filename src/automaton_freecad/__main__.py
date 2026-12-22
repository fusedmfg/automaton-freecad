"""Allow running the package via ``python -m automaton_freecad``."""

from automaton_freecad.cli import main

if __name__ == "__main__":
    raise SystemExit(main())

"""Run the 18-model live FreeCAD benchmark suite and export artifacts/renders."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

from benchmark import (  # noqa: E402
    BENCHMARK_MODELS,
    render_summary_markdown,
    run_benchmark,
    write_summary_json,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the 18-model Automaton-FreeCAD benchmark.")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("output/benchmark"),
        help="Directory for exported CAD files, PNGs, summary.json, and summary.md.",
    )
    parser.add_argument(
        "--showcase-dir",
        type=Path,
        default=None,
        help="Optional directory to copy rendered PNG showcase images into (e.g. docs/showcase).",
    )
    parser.add_argument(
        "--only",
        nargs="*",
        default=None,
        help="Optional subset of model IDs to run.",
    )
    parser.add_argument("--width", type=int, default=480, help="Viewport PNG width.")
    parser.add_argument("--height", type=int, default=360, help="Viewport PNG height.")
    args = parser.parse_args()

    selected = list(BENCHMARK_MODELS)
    if args.only:
        known = {m.model_id for m in BENCHMARK_MODELS}
        wanted = set(args.only)
        unknown = sorted(wanted - known)
        if unknown:
            print(f"Unknown model ID(s): {unknown}", file=sys.stderr)
            return 2
        selected = [m for m in BENCHMARK_MODELS if m.model_id in wanted]

    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    results = run_benchmark(selected, out_dir, png_width=args.width, png_height=args.height)

    write_summary_json(results, out_dir / "summary.json")
    md = render_summary_markdown(results)
    (out_dir / "summary.md").write_text(md, encoding="utf-8")
    print(md)

    if args.showcase_dir is not None:
        showcase_dir = args.showcase_dir.resolve()
        showcase_dir.mkdir(parents=True, exist_ok=True)
        for res in results:
            if res.status != "PASS":
                continue
            for art in res.artifacts:
                p = Path(art)
                if p.suffix.lower() == ".png":
                    shutil.copy2(p, showcase_dir / p.name)

    failed = sum(1 for r in results if r.status != "PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

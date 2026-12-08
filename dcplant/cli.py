"""Command-line entry point: python -m dcplant inputs/example.yaml"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import load_project
from .report import format_report
from .sizing import size_project


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Size a data center liquid + air cooling system.")
    parser.add_argument("input", help="path to a project YAML file")
    parser.add_argument("--energyplus", action="store_true", help="also run the EnergyPlus model for annual PUE")
    parser.add_argument("--out", help="EnergyPlus output folder (default: runs/<input name>)")
    parser.add_argument("--engine", help="path to energyplus executable (default: $ENERGYPLUS_EXE or 25.2 install)")
    args = parser.parse_args(argv)

    try:
        project = load_project(args.input)
        result = size_project(project)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    sys.stdout.write(format_report(result))
    if project.load_profile is not None:
        lp = project.load_profile
        print(f"\nIT load profile: {lp.source}\n  Hourly fraction of nameplate: mean {lp.mean:.3f}, "
              f"min {min(lp.fractions):.3f}, max {max(lp.fractions):.3f}. Equipment above is sized at nameplate.")

    if args.energyplus:
        from .eplus import format_results, simulate

        out_dir = Path(args.out) if args.out else Path("runs") / Path(args.input).stem
        try:
            ep_result = simulate(project, result, out_dir, args.engine)
        except (ValueError, OSError, RuntimeError, KeyError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 3
        sys.stdout.write(format_results(ep_result))
        print(f"  Output: {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

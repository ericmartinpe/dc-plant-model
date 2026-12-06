"""Command-line entry point: python -m sizer inputs/example.yaml"""
from __future__ import annotations

import argparse
import sys

from .config import load_project
from .report import format_report
from .sizing import size_project


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Size a data center liquid + air cooling system.")
    parser.add_argument("input", help="path to a project YAML file")
    args = parser.parse_args(argv)

    try:
        project = load_project(args.input)
        result = size_project(project)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    sys.stdout.write(format_report(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())

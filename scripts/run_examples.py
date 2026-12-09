"""Run the EnergyPlus model for every example input and print a Markdown summary table.

Usage: python scripts/run_examples.py [inputs/*.yaml ...]   (default: all inputs except example.yaml and mlc_assumptions.yaml)
Outputs go to runs/<input name>/. Needs EnergyPlus 25.2 (see dcplant/eplus/run.py for the search order).
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dcplant.config import load_project  # noqa: E402
from dcplant.eplus import simulate  # noqa: E402
from dcplant.sizing import size_project  # noqa: E402


def main(argv: list[str]) -> int:
    inputs = [Path(a) for a in argv] or sorted(p for p in (ROOT / "inputs").glob("*.yaml") if p.stem not in ("example", "mlc_assumptions"))
    rows = []
    for path in inputs:
        project = load_project(path)
        result = size_project(project)
        ep = simulate(project, result, ROOT / "runs" / path.stem)
        econ = {p.key: p.economizer_only_h for p in ep.plants}
        rows.append((
            project.name, f"{project.it.liquid_capture:.0%}",
            f"{project.load_profile.mean:.0%}" if project.load_profile else "100%", f"{project.site.design_db_c:.1f}",
            f"{ep.pue:.3f}", f"{ep.chiller_kwh / 1000:,.0f}", f"{ep.dry_cooler_fan_kwh / 1000:,.0f}",
            f"{ep.pumps_kwh / 1000:,.0f}", f"{ep.crah_fan_and_cdu_pump_kwh / 1000:,.0f}",
            f"{econ['CDU']:,}" if "CDU" in econ else "-", f"{econ['CRAH']:,}" if "CRAH" in econ else "-",
            str(max(p.hours_above_setpoint for p in ep.plants)), f"{ep.warnings}/{ep.severe}",
        ))
        print(f"done: {path.name}", file=sys.stderr)
    header = ("Case", "Liquid", "Mean IT load", "Design DB (C)", "PUE (cooling only)", "Chillers (MWh)", "Dry cooler fans (MWh)",
              "Plant pumps (MWh)", "CRAH fans + CDU pumps (MWh)", "CDU plant econ-only (h)", "CRAH plant econ-only (h)",
              "Hours above setpoint", "E+ warnings/severe")
    print("| " + " | ".join(header) + " |")
    print("|" + "---|" * len(header))
    for row in rows:
        print("| " + " | ".join(row) + " |")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""Annualized mechanical load component (MLC), in the form of ANSI/ASHRAE Standard 90.4 Equation 6.5.

Usage: python scripts/annualized_mlc.py [--assumptions inputs/mlc_assumptions.yaml] [--reuse] [inputs/*.yaml ...]
       (default inputs: the six example cases)

For each input, runs EnergyPlus at constant 25%, 50%, 75% and 100% of design IT power and computes
    MLC = sum(MechE at 25, 50, 75, 100%) / (2.5 x 8760 h x design IT power)
MechE here is this model's cooling energy: chillers, dry-cooler fans, plant and dry-cooler pumps,
CRAH fans and CDU pumps. That is the process cooling segment; the process ventilation and heating
segments are not modeled, so compare the result with the process cooling segment column of 90.4
Table 6.5 for the site's climate zone. UPS and distribution losses are not part of MechE (they are
the ELC), but cooling them is.

Four variants per input, layering the assumptions file on the input:
  base       as the input file
  VS         + variable-speed fans and pumps
  losses     + UPS and distribution losses (their heat is cooled by the air side)
  VS+losses  both
This is a screening estimate, not a compliance calculation. Outputs go to runs/mlc/<case>_<variant>_<level>/,
and one row per case and variant to runs/mlc/summary.csv. --reuse reads runs that already finished instead
of running them again.
"""
from __future__ import annotations

import argparse
import csv
import dataclasses
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dcplant.config import _load_electrical, _load_variable_speed, load_project  # noqa: E402
from dcplant.eplus import read_run, simulate  # noqa: E402
from dcplant.eplus.loads import elc  # noqa: E402
from dcplant.load_profile import LoadProfile  # noqa: E402
from dcplant.sizing import size_project  # noqa: E402

LEVELS = (0.25, 0.50, 0.75, 1.00)
DEFAULT = ("san_francisco_70pct_liquid", "san_francisco_air_only", "chicago_70pct_liquid", "chicago_air_only",
           "tampa_70pct_liquid", "tampa_air_only")
VARIANTS = ("base", "VS", "losses", "VS+losses")


def variant(project, name: str, electrical, vs):
    ep = dataclasses.replace(project.energyplus, variable_speed=vs if "VS" in name else None)
    return dataclasses.replace(project, energyplus=ep, electrical=electrical if "losses" in name else None)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("inputs", nargs="*", type=Path)
    ap.add_argument("--assumptions", type=Path, default=ROOT / "inputs" / "mlc_assumptions.yaml")
    ap.add_argument("--reuse", action="store_true", help="read finished runs instead of running them again")
    a = ap.parse_args(argv)
    raw = yaml.safe_load(a.assumptions.read_text(encoding="utf-8"))
    electrical, vs = _load_electrical(raw["electrical"]), _load_variable_speed(raw["variable_speed"])
    paths = a.inputs or [ROOT / "inputs" / f"{n}.yaml" for n in DEFAULT]

    jobs = []
    for path in paths:
        base = load_project(path)
        for v in VARIANTS:
            for f in LEVELS:
                lp = None if f == 1.0 else LoadProfile(fractions=(f,) * 8760, source=f"constant {f:.0%}")
                project = dataclasses.replace(variant(base, v, electrical, vs), load_profile=lp)
                jobs.append((path.stem, v, f, project))

    def run(stem, v, f, project):
        out = ROOT / "runs" / "mlc" / f"{stem}_{v.replace('+', '_')}_{int(f * 100)}"
        if a.reuse and (out / "eplusout.end").exists():
            return (stem, v, f), read_run(project, size_project(project), out)
        return (stem, v, f), simulate(project, size_project(project), out)

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = dict(pool.map(lambda j: run(*j), jobs))

    print("| Case | " + " | ".join(f"MLC {v}" for v in VARIANTS)
          + " | VS+losses cooling/IT at 25 / 50 / 75 / 100% | Hours above setpoint | Severe |")
    print("|---|" + "---|" * (len(VARIANTS) + 3))
    rows = []
    for path in paths:
        stem, cells, worst, severe = path.stem, [], 0, 0
        for v in VARIANTS:
            eps = [results[(stem, v, f)] for f in LEVELS]
            design_kw = eps[-1].it_kwh / 8760
            cells.append(sum(ep.cooling_kwh for ep in eps) / (2.5 * 8760 * design_kw))
            row = {"case": stem, "variant": v, "mlc": cells[-1], "design_it_kw": design_kw}
            for f, ep in zip(LEVELS, eps):
                pct = int(f * 100)
                row[f"cooling_mwh_{pct}"] = ep.cooling_kwh / 1000
                row[f"electrical_loss_mwh_{pct}"] = ep.electrical_loss_kwh / 1000
                row[f"it_mwh_{pct}"] = ep.it_kwh / 1000
            rows.append(row)
            worst = max(worst, *(p.hours_above_setpoint for ep in eps for p in ep.plants))
            severe += sum(ep.severe for ep in eps)
        ratios = [results[(stem, "VS+losses", f)].cooling_kwh / results[(stem, "VS+losses", f)].it_kwh for f in LEVELS]
        print(f"| {stem} | " + " | ".join(f"{c:.3f}" for c in cells) + " | "
              + " / ".join(f"{r:.3f}" for r in ratios) + f" | {worst} | {severe} |")

    out = ROOT / "runs" / "mlc" / "summary.csv"
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"\nWrote {out.relative_to(ROOT)}")

    p = dataclasses.replace(load_project(paths[0]), electrical=electrical)
    print("\nDesign ELC from the assumptions (UPS + distribution segment losses): "
          + ", ".join(f"{int(f * 100)}% {elc(p, f):.3f}" for f in LEVELS))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

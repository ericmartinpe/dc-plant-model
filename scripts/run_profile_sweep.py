"""Sweep IT load profiles from shape_maker across the example cases and write one summary CSV.

Usage: python scripts/run_profile_sweep.py [--workers 12] [--keep-raw]
Needs shape_maker (pip install -e ".[profiles]") and EnergyPlus 25.2.
Outputs: runs/sweep/<case>/ (one EnergyPlus run each) and runs/sweep/summary.csv.

Matrix:
  - main:     5 diurnal styles x l0 {0.4, 0.6, 0.8} x 3 climates x {70% liquid, air only}, low noise, seed 42
  - baseline: constant 100% IT for the same 6 cases
  - noise:    5 styles, high noise, l0 0.6, San Francisco 70% liquid
  - seeds:    business_high_diurnal, l0 0.6, seeds 1-5, San Francisco 70% liquid
The raw .eso/.mtr files are deleted after each run unless --keep-raw (the CSVs hold the same data).
"""
from __future__ import annotations

import argparse
import csv
import dataclasses
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dcplant.config import load_project  # noqa: E402
from dcplant.eplus import simulate  # noqa: E402
from dcplant.load_profile import DIURNAL_STYLES, generate_shape_maker  # noqa: E402
from dcplant.sizing import size_project  # noqa: E402

CLIMATES = ("san_francisco", "chicago", "tampa")
COOLING = {"70pct_liquid": 0.70, "air_only": 0.0}
LEVELS = (0.4, 0.6, 0.8)


def cases() -> list[dict]:
    out = []
    for city in CLIMATES:
        for cool in COOLING:
            out.append(dict(group="baseline", city=city, cooling=cool, style="constant_100", l0=1.0,
                            noise="none", seed=0))
            for style in DIURNAL_STYLES:
                for l0 in LEVELS:
                    out.append(dict(group="main", city=city, cooling=cool, style=style, l0=l0,
                                    noise="low_noise", seed=42))
    for style in DIURNAL_STYLES:
        out.append(dict(group="noise", city="san_francisco", cooling="70pct_liquid", style=style, l0=0.6,
                        noise="high_noise", seed=42))
    for seed in range(1, 6):
        out.append(dict(group="seeds", city="san_francisco", cooling="70pct_liquid", style="business_high_diurnal",
                        l0=0.6, noise="low_noise", seed=seed))
    return out


def case_name(c: dict) -> str:
    return f"{c['city']}_{c['cooling']}_{c['style']}_l0{c['l0']}_{c['noise']}_s{c['seed']}"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--keep-raw", action="store_true")
    a = ap.parse_args(argv)
    out_root = ROOT / "runs" / "sweep"

    bases = {(city, cool): load_project(ROOT / "inputs" / f"{city}_{cool}.yaml")
             for city in CLIMATES for cool in COOLING}
    profiles: dict[tuple, object] = {}
    jobs = []
    for c in cases():
        key = (c["style"], c["noise"], c["l0"], c["seed"])
        if c["style"] != "constant_100" and key not in profiles:
            profiles[key] = generate_shape_maker(c["style"], c["noise"], c["l0"], c["seed"])
        project = dataclasses.replace(bases[(c["city"], c["cooling"])], load_profile=profiles.get(key))
        jobs.append((c, project))
    print(f"{len(jobs)} runs, {len(profiles)} profiles", file=sys.stderr)

    def run(c: dict, project) -> dict:
        out_dir = out_root / case_name(c)
        result = size_project(project)
        ep = simulate(project, result, out_dir)
        if not a.keep_raw:
            for f in ("eplusout.eso", "eplusout.mtr"):
                (out_dir / f).unlink(missing_ok=True)
        lp = project.load_profile
        plants = {p.key: p for p in ep.plants}
        return dict(
            **c, case=case_name(c),
            mean_it=lp.mean if lp else 1.0, min_it=min(lp.fractions) if lp else 1.0,
            max_it=max(lp.fractions) if lp else 1.0,
            pue=ep.pue, it_mwh=ep.it_kwh / 1000, chiller_mwh=ep.chiller_kwh / 1000,
            dry_cooler_fan_mwh=ep.dry_cooler_fan_kwh / 1000, plant_pump_mwh=ep.pumps_kwh / 1000,
            crah_cdu_mwh=ep.crah_fan_and_cdu_pump_kwh / 1000,
            cooling_mwh=ep.cooling_kwh / 1000, electrical_loss_mwh=ep.electrical_loss_kwh / 1000,
            pue_with_losses=ep.pue_with_losses,
            cdu_econ_only_h=plants["CDU"].economizer_only_h if "CDU" in plants else "",
            crah_econ_only_h=plants["CRAH"].economizer_only_h if "CRAH" in plants else "",
            hours_above_setpoint=max(p.hours_above_setpoint for p in ep.plants),
            warnings=ep.warnings, severe=ep.severe,
        )

    rows, failures = [], []
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        futures = {pool.submit(run, c, p): c for c, p in jobs}
        for i, fut in enumerate(as_completed(futures), 1):
            c = futures[fut]
            try:
                rows.append(fut.result())
            except Exception as exc:  # keep going; report at the end
                failures.append((case_name(c), str(exc).splitlines()[0]))
            if i % 10 == 0 or i == len(jobs):
                print(f"  {i}/{len(jobs)} done", file=sys.stderr)

    rows.sort(key=lambda r: (r["group"], r["city"], r["cooling"], r["style"], r["l0"], r["seed"]))
    out_root.mkdir(parents=True, exist_ok=True)
    with (out_root / "summary.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {out_root / 'summary.csv'} ({len(rows)} rows)", file=sys.stderr)
    for name, msg in failures:
        print(f"FAILED {name}: {msg}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

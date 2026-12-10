"""Draw SVG charts of the shape_maker load profiles, the profile sweep and the 90.4 MLC screening.

Usage: python scripts/plot_results.py [--out docs/img] [--limit san_francisco=X --limit chicago=Y ...]

Reads runs/sweep/ (scripts/run_profile_sweep.py) and runs/mlc/summary.csv
(scripts/annualized_mlc.py) and writes:
  profile_week.svg      one week of each shape_maker daily shape at l0 0.6, plus high noise
  profile_year.svg      hour-by-day heatmap of the example profile (business high diurnal, l0 0.6)
  pue_vs_mean_load.svg  cooling-only PUE vs mean IT load, one panel per city
  mlc_by_case.svg       annualized MLC with variable-speed fans and pumps and electrical losses
--limit draws a city's MLC limit as a dashed line. The limits come from 90.4 Table 6.5 for the
site's climate zone and are passed in by the user; they are not stored in this repo.
No plotting library: the SVGs are written directly, with a dark-mode style block and a
hover <title> on every mark.
"""
from __future__ import annotations

import argparse
import csv
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CITIES = ("san_francisco", "chicago", "tampa")
def city_name(city: str) -> str:
    """Display name for a city key, e.g. san_francisco -> San Francisco."""
    return city.replace("_", " ").title()


COOLING = {"70pct_liquid": ("liquid", "70% liquid capture"), "air_only": ("air", "Air only")}

STYLE = """  <style>
    .surface { fill: #ffffff; }
    .ink { fill: #191919; }
    .ink2 { fill: #666666; }
    .grid { stroke: #e6e6e6; stroke-width: 1; }
    .axis { stroke: #b3b3b3; stroke-width: 1; }
    .limit { stroke: #191919; stroke-width: 1.5; stroke-dasharray: 4 3; }
    .liquid { fill: #257de0; }
    .air { fill: #f47230; }
    .dot { stroke: #ffffff; stroke-width: 2; }
    .line { fill: none; stroke: #257de0; stroke-width: 2; stroke-linejoin: round; }
    .hit { fill: transparent; }
    .q0 { fill: #cce3fd; }
    .q1 { fill: #b6d5f8; }
    .q2 { fill: #9dc8f7; }
    .q3 { fill: #84b9f3; }
    .q4 { fill: #6aabf1; }
    .q5 { fill: #519ced; }
    .q6 { fill: #338ced; }
    .q7 { fill: #257de0; }
    .q8 { fill: #2370cd; }
    .q9 { fill: #1b64be; }
    .q10 { fill: #1757ac; }
    .q11 { fill: #0f4a96; }
    text { font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; font-size: 13px; }
    .title { font-size: 16px; font-weight: 600; }
    .group { font-size: 14px; font-weight: 600; }
    @media (prefers-color-scheme: dark) {
      .surface { fill: #191919; }
      .ink { fill: #efefef; }
      .ink2 { fill: #9c9c9c; }
      .grid { stroke: #333333; }
      .axis { stroke: #555555; }
      .limit { stroke: #efefef; }
      .liquid { fill: #338ced; }
      .air { fill: #e76624; }
      .dot { stroke: #191919; }
      .line { stroke: #338ced; }
      .q0 { fill: #0e3d7e; }
      .q1 { fill: #0f4a96; }
      .q2 { fill: #1757ac; }
      .q3 { fill: #1b64be; }
      .q4 { fill: #2370cd; }
      .q5 { fill: #257de0; }
      .q6 { fill: #338ced; }
      .q7 { fill: #519ced; }
      .q8 { fill: #6aabf1; }
      .q9 { fill: #84b9f3; }
      .q10 { fill: #9dc8f7; }
      .q11 { fill: #b6d5f8; }
    }
  </style>"""


def svg(width: int, height: int, title: str, desc: str, body: list[str]) -> str:
    return "\n".join([
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
        'role="img" aria-labelledby="t d">',
        f'  <title id="t">{title}</title>',
        f'  <desc id="d">{desc}</desc>',
        STYLE,
        f'  <rect class="surface" width="{width}" height="{height}"/>',
        *("  " + line for line in body),
        "</svg>", ""])


def bar(cls: str, x0: float, x1: float, y: float, h: float, tip: str) -> str:
    """Horizontal bar, square at the baseline and 4 px rounded at the data end."""
    r = min(4, (x1 - x0) / 2, h / 2)
    return (f'<path class="{cls}" d="M{x0:.1f} {y:.1f} H{x1 - r:.1f} A{r} {r} 0 0 1 {x1:.1f} {y + r:.1f} '
            f'V{y + h - r:.1f} A{r} {r} 0 0 1 {x1 - r:.1f} {y + h:.1f} H{x0:.1f} Z"><title>{tip}</title></path>')


def legend(y: float, x: float = 90) -> list[str]:
    out = []
    for cls, label in COOLING.values():
        out += [f'<rect class="{cls}" x="{x}" y="{y - 9}" width="10" height="10" rx="2"/>',
                f'<text class="ink" x="{x + 16}" y="{y}">{label}</text>']
        x += 160
    return out


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def sweep_chart(rows: list[dict]) -> str:
    """Small multiples: PUE vs mean IT load, one full-width panel per city stacked, liquid and air series.

    Panels are stacked rather than side by side so each gets the whole chart width: runs whose mean
    loads differ by a few percent (e.g. 0.40, 0.41, 0.43) then sit apart instead of on top of each other.
    """
    rows = [r for r in rows if r["group"] in ("main", "baseline")]
    w, top, panel_h, gap, left, right = 640, 96, 130, 62, 50, 20
    h = top + 3 * panel_h + 2 * gap + 54
    y_lo, y_hi = 1.0, 1.5

    def px(f: float) -> float:
        return left + 10 + (w - left - right - 20) * (f - 0.4) / 0.6

    body = [f'<text class="ink title" x="20" y="28">Cooling-only PUE vs mean IT load, constant-flow fans and pumps</text>',
            *legend(56, left)]
    for i, city in enumerate(CITIES):
        y0 = top + i * (panel_h + gap)

        def py(v: float) -> float:
            return y0 + panel_h * (1 - (v - y_lo) / (y_hi - y_lo))

        body.append(f'<text class="ink group" x="{left}" y="{y0 - 12}">{city_name(city)}</text>')
        for k in range(6):
            v = 1.0 + 0.1 * k
            body.append(f'<line class="{"axis" if k == 0 else "grid"}" x1="{left}" y1="{py(v):.1f}" '
                        f'x2="{w - right}" y2="{py(v):.1f}"/>')
            body.append(f'<text class="ink2" x="{left - 8}" y="{py(v) + 4:.1f}" text-anchor="end" font-size="11">{v:.1f}</text>')
        for f in (0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0):
            body.append(f'<text class="ink2" x="{px(f):.1f}" y="{y0 + panel_h + 17}" text-anchor="middle" '
                        f'font-size="11">{f:.0%}</text>')
        for cooling, (cls, label) in COOLING.items():
            for r in sorted((r for r in rows if r["city"] == city and r["cooling"] == cooling),
                            key=lambda r: float(r["mean_it"])):
                m, p = float(r["mean_it"]), float(r["pue"])
                tip = f'{city_name(city)}, {label.lower()}, {r["style"].replace("_", " ")}: mean IT {m:.0%}, PUE {p:.3f}'
                body.append(f'<circle class="{cls} dot" cx="{px(m):.1f}" cy="{py(p):.1f}" r="5"><title>{tip}</title></circle>')
    body.append(f'<text class="ink2" x="{left + (w - right - left) / 2:.1f}" y="{h - 14}" text-anchor="middle">'
                'Mean IT load (fraction of design); each dot is one year-long run</text>')
    lo = {(c, k): min(float(r["pue"]) for r in rows if r["city"] == c and r["cooling"] == k) for c in CITIES for k in COOLING}
    hi = {(c, k): max(float(r["pue"]) for r in rows if r["city"] == c and r["cooling"] == k) for c in CITIES for k in COOLING}
    desc = ("Cooling-only PUE from EnergyPlus for shape_maker IT load profiles with mean load 40% to 100%, "
            "fans and pumps at constant flow. PUE rises as mean load falls. "
            + "; ".join(f"{city_name(c)} {COOLING[k][1].lower()} {lo[(c, k)]:.3f} to {hi[(c, k)]:.3f}"
                        for c in CITIES for k in COOLING) + ".")
    return svg(w, int(h), "Cooling-only PUE vs mean IT load", desc, body)


def mlc_chart(rows: list[dict], limits: dict[str, float]) -> str:
    """Horizontal bars of the VS+losses MLC per case, grouped by city, with the city's limit line."""
    rows = {r["case"]: float(r["mlc"]) for r in rows if r["variant"] == "VS+losses"}
    w, left, right, top, bar_h, row_gap, group_gap = 640, 120, 60, 86, 18, 4, 30
    x_max = 0.40

    def px(v: float) -> float:
        return left + (w - left - right) * v / x_max

    group_h = 2 * bar_h + row_gap
    h = top + 3 * group_h + 2 * group_gap + 60
    body = ['<text class="ink title" x="20" y="28">Annualized MLC (90.4 Eq. 6.5), variable speed + UPS and distribution losses</text>',
            *legend(56)]
    if limits:
        body += [f'<line class="limit" x1="410" y1="52" x2="432" y2="52"/>',
                 '<text class="ink" x="438" y="56">Table 6.5 process cooling limit</text>']
    bottom = top + 3 * group_h + 2 * group_gap
    for k in range(5):
        v = 0.1 * k
        body.append(f'<line class="{"axis" if k == 0 else "grid"}" x1="{px(v):.1f}" y1="{top - 6}" x2="{px(v):.1f}" y2="{bottom + 4}"/>')
        body.append(f'<text class="ink2" x="{px(v):.1f}" y="{bottom + 22}" text-anchor="middle">{v:.2f}</text>')
    body.append(f'<text class="ink2" x="{px(x_max / 2):.1f}" y="{bottom + 44}" text-anchor="middle">'
                'MLC (annual cooling energy / IT energy, averaged over 25/50/75/100% load)</text>')
    parts = []
    for i, city in enumerate(CITIES):
        y = top + i * (group_h + group_gap)
        body.append(f'<text class="ink group" x="{left - 10}" y="{y + group_h / 2 + 5:.1f}" text-anchor="end">{city_name(city)}</text>')
        for j, (cooling, (cls, label)) in enumerate(COOLING.items()):
            v = rows[f"{city}_{cooling}"]
            yb = y + j * (bar_h + row_gap)
            body.append(bar(cls, px(0), px(v), yb, bar_h, f"{city_name(city)}, {label.lower()}: MLC {v:.3f}"))
            lx = px(v) + 6
            if city in limits and px(v) - 4 < px(limits[city]) < px(v) + 44:
                lx = px(limits[city]) + 6  # keep the value label clear of the limit line
            body.append(f'<text class="ink" x="{lx:.1f}" y="{yb + 13:.1f}">{v:.3f}</text>')
            parts.append(f"{city_name(city)} {label.lower()} {v:.3f}")
        if city in limits:
            lx = px(limits[city])
            body.append(f'<line class="limit" x1="{lx:.1f}" y1="{y - 4}" x2="{lx:.1f}" y2="{y + group_h + 4}">'
                        f'<title>{city_name(city)} limit {limits[city]:.2f}</title></line>')
            body.append(f'<text class="ink2" x="{lx:.1f}" y="{y - 8}" text-anchor="middle" font-size="11">'
                        f'limit {limits[city]:.2f}</text>')
    desc = ("Annualized mechanical load component from EnergyPlus, with variable-speed fans and pumps and UPS and "
            "distribution losses at the 90.4 Table 8.6 maximum: " + "; ".join(parts) + "."
            + (" Process cooling limits: " + ", ".join(f"{city_name(c)} {v:.2f}" for c, v in limits.items()) + "." if limits else ""))
    return svg(w, int(h), "Annualized MLC by case", desc, body)


# shape_maker starts its profiles on 2025-01-01, a Wednesday; weekends and its holiday list follow that calendar.
START = date(2025, 1, 1)
SHAPES = (("flat", "Flat"), ("business_diurnal", "Business diurnal: weekdays 8 am-5 pm, peak 1.1 x l0"),
          ("business_high_diurnal", "Business high diurnal: weekdays 8 am-5 pm, peak 1.35 x l0"),
          ("customer_diurnal", "Customer diurnal: every day 4-9 pm, peak 1.1 x l0"),
          ("customer_high_diurnal", "Customer high diurnal: every day 4-9 pm, peak 1.35 x l0"))
N_BINS = 12


def read_profile(run_dir: Path) -> list[float]:
    """Hourly IT load fraction of a sweep run (file name depends on the model version that ran it)."""
    for name in ("it_equipment.csv", "it_load_fraction.csv"):
        if (run_dir / name).exists():
            return [float(x) for x in (run_dir / name).read_text(encoding="utf-8").split()]
    raise FileNotFoundError(f"no IT load profile in {run_dir}")


def sweep_profile(style: str, noise: str = "low_noise", l0: float = 0.6, seed: int = 42) -> list[float]:
    return read_profile(ROOT / "runs" / "sweep" / f"san_francisco_70pct_liquid_{style}_l0{l0}_{noise}_s{seed}")


def profile_week_chart() -> str:
    """Small multiples: Monday 6 to Sunday 12 January, one panel per shape, shared y-axis."""
    panels = [(label, sweep_profile(style)) for style, label in SHAPES]
    panels.append(("Business high diurnal, high noise", sweep_profile("business_high_diurnal", "high_noise")))
    first = (date(2025, 1, 6) - START).days * 24
    w, left, right, top, ph, gap = 640, 50, 16, 50, 62, 34
    h = top + len(panels) * (ph + gap) + 10
    y_lo, y_hi = 0.4, 1.0
    pw = w - left - right
    body = ['<text class="ink title" x="20" y="28">One week of each shape_maker profile (l0 0.6, seed 42, hourly)</text>']
    desc = []
    for i, (label, prof) in enumerate(panels):
        y0 = top + i * (ph + gap) + 18
        week = prof[first:first + 168]

        def px(hour: float) -> float:
            return left + pw * hour / 168

        def py(v: float) -> float:
            return y0 + ph * (1 - (v - y_lo) / (y_hi - y_lo))

        body.append(f'<text class="ink" x="{left}" y="{y0 - 6}" font-weight="600">{label}</text>')
        for v in (0.4, 0.7, 1.0):
            body.append(f'<line class="{"axis" if v == y_lo else "grid"}" x1="{left}" y1="{py(v):.1f}" x2="{w - right}" y2="{py(v):.1f}"/>')
            body.append(f'<text class="ink2" x="{left - 6}" y="{py(v) + 4:.1f}" text-anchor="end" font-size="11">{v:.1f}</text>')
        for d in range(7):
            day = date(2025, 1, 6) + timedelta(days=d)
            vals = week[d * 24:(d + 1) * 24]
            if d:
                body.append(f'<line class="grid" x1="{px(d * 24):.1f}" y1="{y0}" x2="{px(d * 24):.1f}" y2="{y0 + ph}"/>')
            if i == len(panels) - 1:
                body.append(f'<text class="ink2" x="{px(d * 24 + 12):.1f}" y="{y0 + ph + 16}" text-anchor="middle" '
                            f'font-size="11">{day:%a %b} {day.day}</text>')
            body.append(f'<rect class="hit" x="{px(d * 24):.1f}" y="{y0}" width="{pw / 7:.1f}" height="{ph}">'
                        f'<title>{label}, {day:%a %b} {day.day}: min {min(vals):.2f}, mean {sum(vals) / 24:.2f}, '
                        f'max {max(vals):.2f}</title></rect>')
        pts = " ".join(f"{px(k + 0.5):.1f},{py(v):.1f}" for k, v in enumerate(week))
        body.append(f'<polyline class="line" points="{pts}"/>')
        desc.append(f"{label}: {min(week):.2f} to {max(week):.2f}, year mean {sum(prof) / len(prof):.3f}")
    return svg(w, h, "One week of each shape_maker profile",
               "Hourly IT load as a fraction of design, Monday 6 to Sunday 12 January. " + "; ".join(desc) + ".", body)


def profile_year_chart() -> str:
    """Heatmap: day of year across, hour of day down, IT load fraction as a 12-step blue ramp."""
    prof = read_profile_csv(ROOT / "inputs" / "profiles" / "business_high_diurnal_l0.6_seed42.csv")
    lo, hi = min(prof), max(prof)
    cw, ch, left, top = 1.5, 7, 58, 66
    w = int(left + 365 * cw + 20)
    h = top + 24 * ch + 70

    def q(v: float) -> int:
        return min(int((v - lo) / (hi - lo) * N_BINS), N_BINS - 1)

    body = ['<text class="ink title" x="20" y="28">A year of the example profile: business high diurnal, l0 0.6</text>',
            f'<text class="ink2" x="20" y="48">Each column is a day, each row an hour; darker is higher load. Mean {sum(prof) / 8760:.3f}.</text>']
    # One path per color bin on an integer day x hour grid, scaled to cell size: keeps the file small.
    cells: dict[int, list[str]] = {}
    for hr in range(24):
        d = 0
        while d < 365:
            b, e = q(prof[d * 24 + hr]), d + 1
            while e < 365 and q(prof[e * 24 + hr]) == b:
                e += 1
            cells.setdefault(b, []).append(f"M{d} {hr}h{e - d}v1h-{e - d}z")
            d = e
    body.append(f'<g transform="translate({left} {top}) scale({cw} {ch})">')
    body += [f'  <path class="q{b}" d="{"".join(cells[b])}"/>' for b in sorted(cells)]
    body.append("</g>")
    for d in range(365):
        vals = prof[d * 24:(d + 1) * 24]
        day = START + timedelta(days=d)
        body.append(f'<rect class="hit" x="{left + d * cw:.1f}" y="{top}" width="{cw}" height="{24 * ch}">'
                    f'<title>{day:%a %b} {day.day}: min {min(vals):.2f}, mean {sum(vals) / 24:.2f}, max {max(vals):.2f}</title></rect>')
    for hr in (0, 6, 12, 18, 24):
        label = {0: "12 am", 6: "6 am", 12: "12 pm", 18: "6 pm", 24: "12 am"}[hr]
        body.append(f'<text class="ink2" x="{left - 6}" y="{top + hr * ch + 4}" text-anchor="end" font-size="11">{label}</text>')
    for m in range(1, 13):
        d = (date(2025, m, 1) - START).days
        body.append(f'<text class="ink2" x="{left + d * cw:.1f}" y="{top + 24 * ch + 16}" font-size="11">{date(2025, m, 1):%b}</text>')
    ly = top + 24 * ch + 34
    lw = 12 * 14
    body.append(f'<text class="ink2" x="{left}" y="{ly + 10}" font-size="11">{lo:.2f}</text>')
    for i in range(N_BINS):
        body.append(f'<rect class="q{i}" x="{left + 32 + i * 14}" y="{ly}" width="14" height="12"/>')
    body.append(f'<text class="ink2" x="{left + 38 + lw}" y="{ly + 10}" font-size="11">{hi:.2f} of design IT load</text>')
    return svg(w, h, "A year of the example IT load profile",
               f"Heatmap of the business high diurnal profile, l0 0.6, seed 42: hourly IT load from {lo:.2f} to {hi:.2f} "
               f"of design, mean {sum(prof) / 8760:.3f}. Weekday working hours form dark bands; weekends and holidays "
               "stay at the base load.", body)


def read_profile_csv(path: Path) -> list[float]:
    rows = path.read_text(encoding="utf-8").split()
    return [float(x) for x in rows[1:]] if not rows[0][0].isdigit() else [float(x) for x in rows]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "img")
    ap.add_argument("--limit", action="append", default=[], metavar="CITY=VALUE")
    a = ap.parse_args(argv)
    limits = {}
    for item in a.limit:
        city, value = item.split("=")
        if city not in CITIES:
            ap.error(f"unknown city {city!r}; expected one of {CITIES}")
        limits[city] = float(value)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "pue_vs_mean_load.svg").write_text(sweep_chart(read_csv(ROOT / "runs" / "sweep" / "summary.csv")), encoding="utf-8")
    (a.out / "mlc_by_case.svg").write_text(mlc_chart(read_csv(ROOT / "runs" / "mlc" / "summary.csv"), limits), encoding="utf-8")
    (a.out / "profile_week.svg").write_text(profile_week_chart(), encoding="utf-8")
    (a.out / "profile_year.svg").write_text(profile_year_chart(), encoding="utf-8")
    print(f"Wrote profile_week.svg, profile_year.svg, pue_vs_mean_load.svg and mlc_by_case.svg to {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

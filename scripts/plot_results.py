"""Draw SVG charts from the profile sweep and the 90.4 MLC screening.

Usage: python scripts/plot_results.py [--out docs/img] [--limit seattle=X --limit buffalo=Y ...]

Reads runs/sweep/summary.csv (scripts/run_profile_sweep.py) and runs/mlc/summary.csv
(scripts/annualized_mlc.py) and writes:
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
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CITIES = ("seattle", "buffalo", "phoenix")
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
    """Small multiples: PUE vs mean IT load, one panel per city, liquid and air series."""
    rows = [r for r in rows if r["group"] in ("main", "baseline")]
    w, h, top, panel_h, gap, left = 640, 350, 96, 200, 28, 62
    panel_w = (w - left - 20 - 2 * gap) / 3
    y_lo, y_hi = 1.0, 1.5

    def py(v: float) -> float:
        return top + panel_h * (1 - (v - y_lo) / (y_hi - y_lo))

    body = [f'<text class="ink title" x="20" y="28">Cooling-only PUE vs mean IT load, constant-flow fans and pumps</text>',
            *legend(56)]
    for k in range(6):
        v = 1.0 + 0.1 * k
        body.append(f'<line class="grid" x1="{left}" y1="{py(v):.1f}" x2="{w - 20}" y2="{py(v):.1f}"/>')
        body.append(f'<text class="ink2" x="{left - 8}" y="{py(v) + 4:.1f}" text-anchor="end">{v:.1f}</text>')
    for i, city in enumerate(CITIES):
        x0 = left + i * (panel_w + gap)

        def px(f: float) -> float:
            return x0 + 6 + (panel_w - 12) * (f - 0.4) / 0.6

        body.append(f'<text class="ink group" x="{x0 + panel_w / 2:.1f}" y="{top - 6}" text-anchor="middle">'
                    f'{city.title()}</text>')
        body.append(f'<line class="axis" x1="{x0}" y1="{top + panel_h}" x2="{x0 + panel_w:.1f}" y2="{top + panel_h}"/>')
        for f in (0.4, 0.7, 1.0):
            body.append(f'<text class="ink2" x="{px(f):.1f}" y="{top + panel_h + 17}" text-anchor="middle">{f:.0%}</text>')
        for cooling, (cls, label) in COOLING.items():
            for r in sorted((r for r in rows if r["city"] == city and r["cooling"] == cooling),
                            key=lambda r: float(r["mean_it"])):
                m, p = float(r["mean_it"]), float(r["pue"])
                tip = f'{city.title()}, {label.lower()}, {r["style"].replace("_", " ")}: mean IT {m:.0%}, PUE {p:.3f}'
                body.append(f'<circle class="{cls} dot" cx="{px(m):.1f}" cy="{py(p):.1f}" r="5"><title>{tip}</title></circle>')
    body.append(f'<text class="ink2" x="{left + (w - 20 - left) / 2:.1f}" y="{h - 14}" text-anchor="middle">'
                'Mean IT load (fraction of design); each dot is one year-long run</text>')
    lo = {(c, k): min(float(r["pue"]) for r in rows if r["city"] == c and r["cooling"] == k) for c in CITIES for k in COOLING}
    hi = {(c, k): max(float(r["pue"]) for r in rows if r["city"] == c and r["cooling"] == k) for c in CITIES for k in COOLING}
    desc = ("Cooling-only PUE from EnergyPlus for shape_maker IT load profiles with mean load 40% to 100%, "
            "fans and pumps at constant flow. PUE rises as mean load falls. "
            + "; ".join(f"{c.title()} {COOLING[k][1].lower()} {lo[(c, k)]:.3f} to {hi[(c, k)]:.3f}"
                        for c in CITIES for k in COOLING) + ".")
    return svg(w, h, "Cooling-only PUE vs mean IT load", desc, body)


def mlc_chart(rows: list[dict], limits: dict[str, float]) -> str:
    """Horizontal bars of the VS+losses MLC per case, grouped by city, with the city's limit line."""
    rows = {r["case"]: float(r["mlc"]) for r in rows if r["variant"] == "VS+losses"}
    w, left, right, top, bar_h, row_gap, group_gap = 640, 90, 60, 86, 18, 4, 30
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
        body.append(f'<text class="ink group" x="{left - 10}" y="{y + group_h / 2 + 5:.1f}" text-anchor="end">{city.title()}</text>')
        for j, (cooling, (cls, label)) in enumerate(COOLING.items()):
            v = rows[f"{city}_{cooling}"]
            yb = y + j * (bar_h + row_gap)
            body.append(bar(cls, px(0), px(v), yb, bar_h, f"{city.title()}, {label.lower()}: MLC {v:.3f}"))
            lx = px(v) + 6
            if city in limits and px(v) - 4 < px(limits[city]) < px(v) + 44:
                lx = px(limits[city]) + 6  # keep the value label clear of the limit line
            body.append(f'<text class="ink" x="{lx:.1f}" y="{yb + 13:.1f}">{v:.3f}</text>')
            parts.append(f"{city.title()} {label.lower()} {v:.3f}")
        if city in limits:
            lx = px(limits[city])
            body.append(f'<line class="limit" x1="{lx:.1f}" y1="{y - 4}" x2="{lx:.1f}" y2="{y + group_h + 4}">'
                        f'<title>{city.title()} limit {limits[city]:.2f}</title></line>')
            body.append(f'<text class="ink2" x="{lx:.1f}" y="{y - 8}" text-anchor="middle" font-size="11">'
                        f'limit {limits[city]:.2f}</text>')
    desc = ("Annualized mechanical load component from EnergyPlus, with variable-speed fans and pumps and UPS and "
            "distribution losses at the 90.4 Table 8.6 maximum: " + "; ".join(parts) + "."
            + (" Process cooling limits: " + ", ".join(f"{c.title()} {v:.2f}" for c, v in limits.items()) + "." if limits else ""))
    return svg(w, int(h), "Annualized MLC by case", desc, body)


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
    print(f"Wrote pue_vs_mean_load.svg and mlc_by_case.svg to {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

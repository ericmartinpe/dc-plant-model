"""Plain-text report for a SizingResult."""
from __future__ import annotations

from .sizing import SizingResult


def format_report(r: SizingResult) -> str:
    lines = [
        f"Cooling sizing: {r.project}",
        "=" * 60,
        "Heat split",
        f"  IT load:            {r.it_kw:,.1f} kW",
        f"  Liquid (to CDUs):   {r.liquid_kw:,.1f} kW",
        f"  Air (to room):      {r.air_kw:,.1f} kW",
        "",
        "Flows",
        f"  Liquid loop:        {r.liquid_flow_m3s * 1000:,.2f} L/s  ({r.liquid_flow_gpm:,.0f} gpm)",
        f"  Air:                {r.air_flow_m3s:,.2f} m3/s  ({r.air_flow_cfm:,.0f} cfm)",
        "",
        "CDUs",
        f"  Required (N):       {r.cdu_required}",
        f"  Installed (N+1):    {r.cdu_installed}",
        "",
        "Liquid header",
    ]
    if r.header is None:
        lines.append("  No liquid flow (liquid capture is 0).")
    else:
        h = r.header
        lines += [
            f"  Pipe:               NPS {h.pipe.label} Schedule 40 (ID {h.pipe.id_in:.2f} in)",
            f"  Velocity:           {h.velocity_ms:.2f} m/s",
            f"  Reynolds number:    {h.reynolds:,.0f}",
            f"  Pressure drop:      {h.dp_per_100m_kpa:.1f} kPa per 100 m",
        ]

    lines += ["", "Heat rejection", f"  Heat to reject:     {r.heat_to_reject_kw:,.1f} kW"]
    if r.dry_cooler_feasible is None:
        lines.append("  No heat_rejection section in the input; rejection not sized.")
    else:
        lines.append(f"  Min. dry cooler supply: {r.min_dry_cooler_supply_c:.1f} C (design dry-bulb + approach)")
        for c in r.rejection:
            lines.append(f"  {c.system}: {c.load_kw:,.1f} kW at {c.supply_c:.1f} C supply")
            if c.dry_cooler_feasible:
                lines.append("    Dry cooler: feasible at design conditions.")
            else:
                lines.append(
                    f"    Dry cooler: NOT feasible at design. Chiller required, "
                    f"{c.chiller_electric_kw:,.1f} kW electric at design COP."
                )
            if c.economizer_hours is not None:
                lines.append(f"    Economizer hours: {c.economizer_hours:,} h/yr with ambient <= supply - approach.")
    return "\n".join(lines) + "\n"

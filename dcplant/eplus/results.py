"""Read EnergyPlus CSV output and compute annual energy and PUE.

Two PUEs:
  - cooling-only PUE = (IT + cooling energy) / IT energy
  - PUE with electrical losses = (IT + UPS and distribution losses + cooling energy) / IT energy,
    when the input has an electrical section.
Cooling energy is what ASHRAE 90.4 counts in the process cooling segment of the MLC: chillers,
dry-cooler fans, pumps, CRAH fans, CDU pumps, including the cooling of the electrical losses.
Lighting, ventilation, generator heaters and other facility loads are not modeled.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

J_PER_KWH = 3.6e6
SETPOINT_TOLERANCE_K = 0.5
RUNNING_FRACTION = 0.01  # HX or chiller counts as running when it carries > 1% of the plant load


@dataclass(frozen=True)
class PlantHours:
    key: str
    economizer_only_h: int  # HX carries the load, chiller < 1% of load
    economizer_plus_chiller_h: int  # HX on, chiller trimming > 1% of load
    chiller_only_h: int  # HX locked out or < 1% of load, chiller on
    hours_above_setpoint: int  # supply more than 0.5 K above setpoint: the plant did not keep up
    max_supply_c: float


@dataclass(frozen=True)
class EnergyPlusResult:
    facility_kwh: float
    it_kwh: float
    chiller_kwh: float
    pumps_kwh: float  # plant and dry-cooler loop pumps (EnergyPlus pumps)
    dry_cooler_fan_kwh: float
    exterior_kwh: float  # IT + CRAH fans + CDU pumps + electrical losses
    ups_loss_kwh: float
    distribution_loss_kwh: float
    plants: tuple[PlantHours, ...]
    warnings: int
    severe: int

    @property
    def electrical_loss_kwh(self) -> float:
        return self.ups_loss_kwh + self.distribution_loss_kwh

    @property
    def cooling_kwh(self) -> float:
        return self.facility_kwh - self.it_kwh - self.electrical_loss_kwh

    @property
    def pue(self) -> float:
        """Cooling-only PUE."""
        return (self.it_kwh + self.cooling_kwh) / self.it_kwh

    @property
    def pue_with_losses(self) -> float:
        return self.facility_kwh / self.it_kwh

    @property
    def crah_fan_and_cdu_pump_kwh(self) -> float:
        return self.exterior_kwh - self.it_kwh - self.electrical_loss_kwh


def _read(path: Path) -> dict[str, list[float]]:
    with path.open(newline="", encoding="utf-8", errors="replace") as fh:
        rows = list(csv.reader(fh))
    header, data = rows[0], rows[1:]
    cols: dict[str, list[float]] = {}
    for i, name in enumerate(header[1:], start=1):
        cols[name.strip()] = [float(r[i]) if r[i].strip() else 0.0 for r in data]
    return cols


def _col(cols: dict[str, list[float]], key: str, variable: str) -> list[float]:
    """Find a column by EnergyPlus key and variable name (keys are upper-cased in the CSV)."""
    prefix = f"{key.upper()}:{variable}" if key else variable
    matches = [name for name in cols if name.upper().startswith(prefix.upper() + " [")]
    if len(matches) != 1:
        raise KeyError(f"expected one column for {prefix!r}, found {matches}")
    return cols[matches[0]]


def read_results(out_dir: Path, plant_keys: list[str], plant_loads_w: list[float], plant_setpoints_c: list[float],
                 warnings: int, severe: int) -> EnergyPlusResult:
    meters = _read(out_dir / "eplusmtr.csv")
    variables = _read(out_dir / "eplusout.csv")

    def kwh(meter: str, optional: bool = False) -> float:
        if optional and not any(n.upper().startswith(meter.upper() + " [") for n in meters):
            return 0.0
        return sum(_col(meters, "", meter)) / J_PER_KWH

    plants = []
    for key, load_w, setpoint in zip(plant_keys, plant_loads_w, plant_setpoints_c):
        hx = _col(variables, f"{key} Economizer HX", "Fluid Heat Exchanger Heat Transfer Rate")
        ch = _col(variables, f"{key} Chiller", "Chiller Evaporator Cooling Rate")
        on = RUNNING_FRACTION * load_w
        supply = _col(variables, f"{key} Plant Supply Outlet Node", "System Node Temperature")
        plants.append(PlantHours(
            key=key,
            economizer_only_h=sum(1 for h, c in zip(hx, ch) if h > on and c <= on),
            economizer_plus_chiller_h=sum(1 for h, c in zip(hx, ch) if h > on and c > on),
            chiller_only_h=sum(1 for h, c in zip(hx, ch) if h <= on and c > on),
            hours_above_setpoint=sum(1 for t in supply if t > setpoint + SETPOINT_TOLERANCE_K),
            max_supply_c=max(supply),
        ))

    return EnergyPlusResult(
        facility_kwh=kwh("Electricity:Facility"),
        it_kwh=kwh("IT:ExteriorEquipment:Electricity"),
        chiller_kwh=kwh("Cooling:Electricity"),
        pumps_kwh=kwh("Pumps:Electricity"),
        dry_cooler_fan_kwh=kwh("HeatRejection:Electricity"),
        exterior_kwh=kwh("ExteriorEquipment:Electricity"),
        ups_loss_kwh=kwh("UPS Losses:ExteriorEquipment:Electricity", optional=True),
        distribution_loss_kwh=kwh("Distribution Losses:ExteriorEquipment:Electricity", optional=True),
        plants=tuple(plants),
        warnings=warnings,
        severe=severe,
    )


def format_results(r: EnergyPlusResult) -> str:
    lines = [
        "",
        "EnergyPlus annual results",
        "=" * 60,
        f"  IT energy:              {r.it_kwh / 1000:,.0f} MWh",
        f"  Chillers:               {r.chiller_kwh / 1000:,.1f} MWh",
        f"  Dry cooler fans:        {r.dry_cooler_fan_kwh / 1000:,.1f} MWh",
        f"  Plant and loop pumps:   {r.pumps_kwh / 1000:,.1f} MWh",
        f"  CRAH fans + CDU pumps:  {r.crah_fan_and_cdu_pump_kwh / 1000:,.1f} MWh",
    ]
    if r.electrical_loss_kwh > 0:
        lines += [f"  UPS losses:             {r.ups_loss_kwh / 1000:,.1f} MWh",
                  f"  Distribution losses:    {r.distribution_loss_kwh / 1000:,.1f} MWh"]
    lines += [
        f"  Facility total:         {r.facility_kwh / 1000:,.0f} MWh",
        f"  PUE (cooling only):     {r.pue:.3f}",
    ]
    if r.electrical_loss_kwh > 0:
        lines.append(f"  PUE (with UPS and distribution losses): {r.pue_with_losses:.3f}")
    for p in r.plants:
        lines += [
            f"  {p.key} plant hours: economizer only {p.economizer_only_h:,}, "
            f"economizer + chiller {p.economizer_plus_chiller_h:,}, chiller only {p.chiller_only_h:,}",
            f"    hours > 0.5 K above setpoint {p.hours_above_setpoint:,}; max supply temperature {p.max_supply_c:.1f} C",
        ]
    lines.append(f"  EnergyPlus: {r.warnings} warnings, {r.severe} severe errors")
    return "\n".join(lines) + "\n"

"""Hourly electric and heat loads that the EnergyPlus model reads from Schedule:File.

IT fraction f: 1.0 every hour, or project.load_profile.

Electrical losses (project.electrical), following the two segments of the ASHRAE 90.4 design ELC:
  IT power P leaves the ITE distribution segment, which leaves the UPS segment.
  Distribution input = P / eta_d(f); UPS input = P / (eta_d(f) * eta_u(f)).
  Distribution loss = P (1/eta_d - 1); UPS loss = P / eta_d (1/eta_u - 1).
  Efficiencies are interpolated linearly between the given load points and held constant outside them.
  The loss heat goes to the air side: UPS rooms, PDUs and branch wiring are air-cooled. It is added to
  the CRAH plant, or to the Facility plant when there is one plant for all heat.

Fans and pumps:
  Without energyplus.variable_speed, CRAH fans, CDU pumps and plant pumps run at design flow every hour.
  With it, flow follows heat at the design delta-T, floored at min_flow_fraction, and
    power fraction = x * (c + (1 - c) x^2),   x = flow fraction,
  where c is the share of design pressure held by the control setpoint (differential pressure for
  pumps, duct static pressure for fans). c = 0 is the pure cube law; c = 1 is power proportional to
  flow. Motor and drive efficiency are taken as constant (optimistic at very low speed).
  CRAH airflow is sized for the air-side IT heat plus the design electrical losses.
  Dry-cooler loop pumps stay at design flow: the economizer HX requests its design flow.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..config import Project
from ..sizing import SizingResult

HOURS = 8760


def interpolate(points: tuple[tuple[float, float], ...], x: float) -> float:
    """Linear interpolation in (x, y) points sorted by x; constant beyond the ends."""
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


def power_fraction(flow_fraction: float, min_flow: float, control_fraction: float) -> tuple[float, float]:
    """(flow fraction actually run, power fraction) for a variable-speed fan or pump."""
    x = min(max(flow_fraction, min_flow), 1.0)
    return x, x * (control_fraction + (1 - control_fraction) * x * x)


def loss_fractions(project: Project, f: float) -> tuple[float, float]:
    """(UPS loss, distribution loss) as fractions of IT power at IT load fraction f."""
    el = project.electrical
    if el is None or f <= 0:
        return 0.0, 0.0
    eta_d = interpolate(el.distribution, f)
    eta_u = interpolate(el.ups, f)
    return (1 / eta_u - 1) / eta_d, 1 / eta_d - 1


def elc(project: Project, f: float) -> float:
    """90.4 design ELC at load fraction f: UPS segment loss + distribution segment loss, each as a
    fraction of its own input (as in 90.4 Informative Appendix C)."""
    el = project.electrical
    if el is None:
        return 0.0
    return (1 - interpolate(el.ups, f)) + (1 - interpolate(el.distribution, f))


@dataclass(frozen=True)
class HourlyLoads:
    it_fraction: tuple[float, ...]
    it_w: float  # design IT power
    ups_loss_w: tuple[float, ...]
    dist_loss_w: tuple[float, ...]
    crah_fan_w: tuple[float, ...]
    cdu_pump_w: tuple[float, ...]
    crah_fan_design_w: float
    cdu_pump_design_w: float
    loss_design_w: float  # UPS + distribution at 100% IT

    def liquid_heat_w(self, liquid_it_w: float) -> list[float]:
        return [liquid_it_w * f + p for f, p in zip(self.it_fraction, self.cdu_pump_w)]

    def air_heat_w(self, air_it_w: float) -> list[float]:
        return [air_it_w * f + fan + u + d for f, fan, u, d in
                zip(self.it_fraction, self.crah_fan_w, self.ups_loss_w, self.dist_loss_w)]


def hourly_loads(project: Project, result: SizingResult) -> HourlyLoads:
    ep = project.energyplus
    if ep is None:
        raise ValueError("the EnergyPlus model needs an energyplus section in the input")
    vs = ep.variable_speed
    fracs = project.load_profile.fractions if project.load_profile else (1.0,) * HOURS
    it_w = result.it_kw * 1000
    air_it_w = result.air_kw * 1000

    ups_d, dist_d = loss_fractions(project, 1.0)
    loss_design_w = it_w * (ups_d + dist_d)
    losses = [loss_fractions(project, f) for f in fracs]
    ups_w = tuple(it_w * f * u for f, (u, _) in zip(fracs, losses))
    dist_w = tuple(it_w * f * d for f, (_, d) in zip(fracs, losses))

    # CRAH airflow carries the air-side IT heat and the electrical losses.
    air_design_w = air_it_w + loss_design_w
    fan_design_w = 0.0
    if air_it_w > 0:
        fan_design_w = result.air_flow_m3s * (air_design_w / air_it_w) * ep.fan_pressure_pa / ep.fan_efficiency
    pump_design_w = result.liquid_flow_m3s * ep.cdu_pump_head_kpa * 1000 / ep.pump_efficiency

    if vs is None:
        fan_w = (fan_design_w,) * HOURS
        pump_w = (pump_design_w,) * HOURS
    else:
        fan_w = tuple(fan_design_w * power_fraction((air_it_w * f + u + d) / air_design_w if air_design_w else 0,
                                                    vs.min_flow_fraction, vs.fan_control_pressure_fraction)[1]
                      for f, u, d in zip(fracs, ups_w, dist_w))
        pump_w = tuple(pump_design_w * power_fraction(f, vs.min_flow_fraction, vs.pump_control_head_fraction)[1]
                       for f in fracs)

    return HourlyLoads(it_fraction=tuple(fracs), it_w=it_w, ups_loss_w=ups_w, dist_loss_w=dist_w,
                       crah_fan_w=fan_w, cdu_pump_w=pump_w, crah_fan_design_w=fan_design_w,
                       cdu_pump_design_w=pump_design_w, loss_design_w=loss_design_w)

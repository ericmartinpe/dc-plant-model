"""Core sizing calculations. Pure functions, no EnergyPlus.

Method summary (see README for the full write-up):
  - Heat split: liquid_kW = IT_kW * capture; air_kW = IT_kW - liquid_kW.
  - Liquid flow: m_dot = Q / (cp * dT); volume flow = m_dot / rho.
  - Air flow:    m_dot = Q / (cp * dT); volume flow = m_dot / rho.
  - CDUs: N = ceil(liquid_kW / CDU capacity), installed = N + 1 (N+1 redundancy).
  - Header pipe: smallest Schedule 40 pipe with velocity <= target; Darcy-Weisbach drop.
  - Heat rejection: all IT heat must be rejected. A dry cooler works if
    design dry-bulb + approach <= the water supply temperature. Otherwise a chiller is needed.
    If air.chw_supply_c is set, the liquid heat (at facility supply) and the air heat (at CHW
    supply) are checked as two systems; otherwise all heat is checked at facility supply.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .config import Project
from .constants import (
    CFM_PER_M3_S,
    CP_AIR_KJ_KGK,
    CP_WATER_KJ_KGK,
    GPM_PER_M3_S,
    RHO_AIR_KG_M3,
    RHO_WATER_KG_M3,
)
from .pipes import HeaderSizing, size_header


@dataclass(frozen=True)
class RejectionCheck:
    system: str
    load_kw: float
    supply_c: float  # water temperature this system's rejection plant must deliver
    dry_cooler_feasible: bool
    chiller_electric_kw: float  # at design, if a chiller is needed; else 0
    economizer_hours: int | None  # hours/yr with ambient <= supply - approach; None without EPW


@dataclass(frozen=True)
class SizingResult:
    project: str
    it_kw: float
    liquid_kw: float
    air_kw: float
    liquid_flow_m3s: float
    liquid_flow_gpm: float
    air_flow_m3s: float
    air_flow_cfm: float
    cdu_required: int
    cdu_installed: int
    header: HeaderSizing | None
    heat_to_reject_kw: float
    min_dry_cooler_supply_c: float | None
    dry_cooler_feasible: bool | None
    chiller_required: bool
    chiller_electric_kw: float
    economizer_hours: int | None  # hours/yr with ambient <= facility supply - approach; None without EPW
    rejection: tuple[RejectionCheck, ...] = ()


def _liquid_flow_m3s(q_kw: float, delta_t_k: float) -> float:
    m_dot = q_kw / (CP_WATER_KJ_KGK * delta_t_k)  # kg/s; kW / (kJ/kg-K * K) = kg/s
    return m_dot / RHO_WATER_KG_M3


def _air_flow_m3s(q_kw: float, delta_t_k: float) -> float:
    m_dot = q_kw / (CP_AIR_KJ_KGK * delta_t_k)
    return m_dot / RHO_AIR_KG_M3


def size_project(project: Project) -> SizingResult:
    it_kw = project.it.racks * project.it.kw_per_rack
    liquid_kw = it_kw * project.it.liquid_capture
    air_kw = it_kw - liquid_kw

    liquid_flow = _liquid_flow_m3s(liquid_kw, project.liquid_loop.delta_t_k)
    air_flow = _air_flow_m3s(air_kw, project.air.delta_t_k) if air_kw > 0 else 0.0

    cdu_required = math.ceil(liquid_kw / project.liquid_loop.cdu_capacity_kw) if liquid_kw > 0 else 0
    cdu_installed = cdu_required + 1 if cdu_required > 0 else 0

    header = size_header(
        flow_m3s=liquid_flow,
        velocity_ms=project.liquid_loop.pipe_velocity_ms,
        length_m=project.liquid_loop.pipe_length_m,
    )

    hr = project.heat_rejection
    checks: tuple[RejectionCheck, ...] = ()
    if hr is None:
        min_supply = None
        dry_ok = None
        chiller_needed = False
        chiller_kw = 0.0
        econ_hours = None
    else:
        min_supply = project.site.design_db_c + hr.approach_k
        if project.air.chw_supply_c is None:
            systems = [("Facility (all heat)", it_kw, hr.facility_supply_c)]
        else:
            systems = [("Liquid (CDUs)", liquid_kw, hr.facility_supply_c),
                       ("Air (CRAHs)", air_kw, project.air.chw_supply_c)]
        checks = tuple(_check(name, kw, supply, min_supply, hr.approach_k, hr.chiller_cop, project)
                       for name, kw, supply in systems if kw > 0)
        dry_ok = all(c.dry_cooler_feasible for c in checks)
        chiller_kw = sum(c.chiller_electric_kw for c in checks)
        chiller_needed = not dry_ok
        econ_hours = checks[0].economizer_hours if checks else None

    return SizingResult(
        project=project.name,
        it_kw=it_kw,
        liquid_kw=liquid_kw,
        air_kw=air_kw,
        liquid_flow_m3s=liquid_flow,
        liquid_flow_gpm=liquid_flow * GPM_PER_M3_S,
        air_flow_m3s=air_flow,
        air_flow_cfm=air_flow * CFM_PER_M3_S,
        cdu_required=cdu_required,
        cdu_installed=cdu_installed,
        header=header,
        heat_to_reject_kw=it_kw,
        min_dry_cooler_supply_c=min_supply,
        dry_cooler_feasible=dry_ok,
        chiller_required=chiller_needed,
        chiller_electric_kw=chiller_kw,
        economizer_hours=econ_hours,
        rejection=checks,
    )


def _check(name, load_kw, supply_c, min_supply_c, approach_k, cop, project) -> RejectionCheck:
    dry_ok = min_supply_c <= supply_c
    weather = project.site.weather
    return RejectionCheck(
        system=name,
        load_kw=load_kw,
        supply_c=supply_c,
        dry_cooler_feasible=dry_ok,
        chiller_electric_kw=0.0 if dry_ok else load_kw / cop,
        economizer_hours=weather.hours_at_or_below(supply_c - approach_k) if weather else None,
    )

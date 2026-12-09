"""Project input schema, loaded from YAML and validated."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .load_profile import LoadProfile, load_profile_from_config
from .install import weather_dir
from .weather import Weather, read_epw


@dataclass(frozen=True)
class Site:
    design_db_c: float  # design-day dry-bulb for heat rejection, C
    weather: Weather | None = None  # set when an EPW file is given; enables economizer hours


@dataclass(frozen=True)
class ITLoad:
    racks: int
    kw_per_rack: float
    liquid_capture: float  # fraction of IT heat captured by direct-to-chip liquid, 0-1


@dataclass(frozen=True)
class LiquidLoop:
    supply_c: float
    delta_t_k: float
    cdu_capacity_kw: float
    pipe_velocity_ms: float = 2.0
    pipe_length_m: float = 150.0
    cdu_approach_k: float = 0.0  # facility supply must be <= supply_c - this; 0 = thermodynamic limit only


@dataclass(frozen=True)
class AirSide:
    delta_t_k: float = 12.0
    chw_supply_c: float | None = None  # CRAH chilled-water supply; None = air heat goes to the facility loop


@dataclass(frozen=True)
class HeatRejection:
    facility_supply_c: float  # water temperature the heat rejection plant must deliver
    approach_k: float = 5.0  # dry cooler approach to design dry-bulb
    chiller_cop: float = 6.0  # used only if a chiller is required


@dataclass(frozen=True)
class ElectricalLosses:
    """UPS and ITE distribution segment efficiencies (ASHRAE 90.4 Section 8), each as
    (fraction of design IT load, efficiency) points in ascending load order."""

    ups: tuple[tuple[float, float], ...]
    distribution: tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class VariableSpeed:
    """Variable-speed fans and pumps: flow follows heat at constant design delta-T. All required."""

    min_flow_fraction: float  # flow floor, fraction of design
    pump_control_head_fraction: float  # share of design pump head held by the differential-pressure setpoint
    fan_control_pressure_fraction: float  # share of design fan pressure held by the static-pressure setpoint


@dataclass(frozen=True)
class EnergyPlusOptions:
    """Inputs used only by the EnergyPlus model. All required when the section is present."""

    chw_delta_t_k: float  # CRAH chilled-water temperature rise
    plant_pump_head_kpa: float  # facility and chilled-water plant pumps
    condenser_pump_head_kpa: float  # dry-cooler loop pumps
    cdu_pump_head_kpa: float  # technology cooling system (secondary) pumps inside the CDUs
    pump_efficiency: float  # wire-to-water, for CDU pumps (plant pumps use EnergyPlus motor efficiency)
    fan_pressure_pa: float  # CRAH fan total pressure
    fan_efficiency: float  # CRAH fan wire-to-air efficiency
    hx_min_delta_t_k: float  # economizer HX turns on when condenser water is this much colder than return
    hx_approach_k: float  # dry-cooler loop setpoint = plant setpoint - this
    timesteps_per_hour: int = 4
    variable_speed: VariableSpeed | None = None  # None = fans and pumps at design flow all year


@dataclass(frozen=True)
class Project:
    name: str
    site: Site
    it: ITLoad
    liquid_loop: LiquidLoop
    air: AirSide = field(default_factory=AirSide)
    heat_rejection: HeatRejection | None = None
    energyplus: EnergyPlusOptions | None = None
    load_profile: LoadProfile | None = None  # None = constant 100% IT load all year
    electrical: ElectricalLosses | None = None  # None = UPS and distribution losses not modeled


def _require(section: dict, key: str, where: str) -> object:
    if key not in section:
        raise ValueError(f"missing required input '{where}.{key}'")
    return section[key]


def _positive(value: float, name: str) -> float:
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {value}")
    return value


def load_project(path: str | Path) -> Project:
    with Path(path).open(encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    if not isinstance(raw, dict):
        raise ValueError("input file must contain a YAML mapping")

    it_raw = _require(raw, "it", "root")
    capture = float(_require(it_raw, "liquid_capture", "it"))
    if not 0.0 <= capture <= 1.0:
        raise ValueError(f"it.liquid_capture must be between 0 and 1, got {capture}")

    loop_raw = _require(raw, "liquid_loop", "root")
    air_raw = raw.get("air", {}) or {}
    hr_raw = raw.get("heat_rejection")

    project = Project(
        name=str(raw.get("name", "unnamed project")),
        site=_load_site(raw, path),
        it=ITLoad(
            racks=int(_positive(int(_require(it_raw, "racks", "it")), "it.racks")),
            kw_per_rack=_positive(float(_require(it_raw, "kw_per_rack", "it")), "it.kw_per_rack"),
            liquid_capture=capture,
        ),
        liquid_loop=LiquidLoop(
            supply_c=float(_require(loop_raw, "supply_c", "liquid_loop")),
            delta_t_k=_positive(float(_require(loop_raw, "delta_t_k", "liquid_loop")), "liquid_loop.delta_t_k"),
            cdu_capacity_kw=_positive(
                float(_require(loop_raw, "cdu_capacity_kw", "liquid_loop")), "liquid_loop.cdu_capacity_kw"
            ),
            pipe_velocity_ms=float(loop_raw.get("pipe_velocity_ms", 2.0)),
            pipe_length_m=float(loop_raw.get("pipe_length_m", 150.0)),
            cdu_approach_k=float(loop_raw.get("cdu_approach_k", 0.0)),
        ),
        air=AirSide(
            delta_t_k=_positive(float(air_raw.get("delta_t_k", 12.0)), "air.delta_t_k"),
            chw_supply_c=float(air_raw["chw_supply_c"]) if "chw_supply_c" in air_raw else None,
        ),
        heat_rejection=(
            HeatRejection(
                facility_supply_c=float(_require(hr_raw, "facility_supply_c", "heat_rejection")),
                approach_k=float(hr_raw.get("approach_k", 5.0)),
                chiller_cop=_positive(float(hr_raw.get("chiller_cop", 6.0)), "heat_rejection.chiller_cop"),
            )
            if hr_raw
            else None
        ),
        energyplus=_load_energyplus(raw.get("energyplus")),
        load_profile=load_profile_from_config(raw["load_profile"], Path(path).parent) if raw.get("load_profile")
        else None,
        electrical=_load_electrical(raw.get("electrical")),
    )
    check_temperatures(project)
    return project


def check_temperatures(project: Project) -> None:
    """Reject inputs where the facility water cannot cool the liquid loop through the CDU."""
    hr, loop = project.heat_rejection, project.liquid_loop
    if hr is None or project.it.liquid_capture == 0:
        return
    limit = loop.supply_c - loop.cdu_approach_k
    if hr.facility_supply_c > limit:
        raise ValueError(
            f"heat_rejection.facility_supply_c ({hr.facility_supply_c} C) must be <= liquid_loop.supply_c "
            f"({loop.supply_c} C) - cdu_approach_k ({loop.cdu_approach_k} K) = {limit} C: "
            "the CDU cannot cool its loop below the facility water temperature"
        )


def _load_energyplus(ep_raw: dict | None) -> EnergyPlusOptions | None:
    if not ep_raw:
        return None
    def num(key: str) -> float:
        return _positive(float(_require(ep_raw, key, "energyplus")), f"energyplus.{key}")
    return EnergyPlusOptions(
        chw_delta_t_k=num("chw_delta_t_k"),
        plant_pump_head_kpa=num("plant_pump_head_kpa"),
        condenser_pump_head_kpa=num("condenser_pump_head_kpa"),
        cdu_pump_head_kpa=num("cdu_pump_head_kpa"),
        pump_efficiency=num("pump_efficiency"),
        fan_pressure_pa=num("fan_pressure_pa"),
        fan_efficiency=num("fan_efficiency"),
        hx_min_delta_t_k=num("hx_min_delta_t_k"),
        hx_approach_k=num("hx_approach_k"),
        timesteps_per_hour=int(ep_raw.get("timesteps_per_hour", 4)),
        variable_speed=_load_variable_speed(ep_raw.get("variable_speed")),
    )


def _fraction(value: float, name: str, low_inclusive: bool = False) -> float:
    if not (0.0 <= value <= 1.0 if low_inclusive else 0.0 < value <= 1.0):
        raise ValueError(f"{name} must be in {'[0' if low_inclusive else '(0'}, 1], got {value}")
    return value


def _load_variable_speed(raw: dict | None) -> VariableSpeed | None:
    if not raw:
        return None
    def frac(key: str) -> float:
        return _fraction(float(_require(raw, key, "energyplus.variable_speed")), f"energyplus.variable_speed.{key}",
                         low_inclusive=key != "min_flow_fraction")
    return VariableSpeed(min_flow_fraction=frac("min_flow_fraction"),
                         pump_control_head_fraction=frac("pump_control_head_fraction"),
                         fan_control_pressure_fraction=frac("fan_control_pressure_fraction"))


def _efficiency_points(raw: object, name: str) -> tuple[tuple[float, float], ...]:
    """{load percent: efficiency}, e.g. {25: 0.93, 50: 0.94, 75: 0.945, 100: 0.945}."""
    if not isinstance(raw, dict) or not raw:
        raise ValueError(f"{name} must be a mapping of load percent to efficiency, e.g. {{25: 0.93, 100: 0.945}}")
    points = []
    for pct, eff in raw.items():
        load = float(pct) / 100
        if not 0.0 < load <= 1.0:
            raise ValueError(f"{name}: load percent must be in (0, 100], got {pct}")
        points.append((load, _fraction(float(eff), f"{name}[{pct}]")))
    return tuple(sorted(points))


def _load_electrical(raw: dict | None) -> ElectricalLosses | None:
    if not raw:
        return None
    return ElectricalLosses(
        ups=_efficiency_points(_require(raw, "ups_efficiency", "electrical"), "electrical.ups_efficiency"),
        distribution=_efficiency_points(_require(raw, "distribution_efficiency", "electrical"),
                                        "electrical.distribution_efficiency"),
    )


def _find_epw(name: str, input_dir: Path) -> Path:
    """An absolute path as given; a relative one next to the input file, else in EnergyPlus's WeatherData."""
    given = Path(name)
    if given.is_absolute():
        return given
    candidates = [input_dir / given]
    if (wd := weather_dir()) is not None:
        candidates.append(wd / given)
    for c in candidates:
        if c.is_file():
            return c
    raise FileNotFoundError(f"weather file {name!r} not found; looked in: " + ", ".join(str(c.parent) for c in candidates)
                            + ". Set ENERGYPLUS_EXE if EnergyPlus is not at its default install path.")


def _load_site(raw: dict, path: str | Path) -> Site:
    site_raw = _require(raw, "site", "root")
    if "epw" in site_raw:
        weather = read_epw(_find_epw(str(site_raw["epw"]), Path(path).parent))
        return Site(design_db_c=weather.design_db_0_4pct(), weather=weather)
    return Site(design_db_c=float(_require(site_raw, "design_db_c", "site")))

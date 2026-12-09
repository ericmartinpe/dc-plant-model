"""Build an EnergyPlus 25.2 epJSON model from a Project and its SizingResult.

Model (plant only, no zones):
  - One cooling plant per heat stream: CDU (primary side of the CDUs, at facility supply) and, if
    air.chw_supply_c is set, CRAH (CRAH coils, at chilled-water supply). Otherwise one plant for all heat.
  - Each plant: PlantLoop with
      supply inlet branch: Pump:VariableSpeed -> HeatExchanger:FluidToFluid (water-side economizer,
        placed as in EnergyPlus example WaterSideEconomizer_Integrated.idf). Control is UncontrolledOn
        with an hourly outdoor-air lockout schedule (see economizer_schedule). The example's
        CoolingDifferentialOnOff did not converge here: its on/off test reads a condenser temperature
        that changes when the HX switches, so near the switch point the plant iteration oscillated.
      supply branch: air-cooled Chiller:Electric:EIR (trim), set-point controlled at its own outlet
      No supply-side or condenser-loop bypasses, and continuous pumps: water always passes through
      the HX, chiller and dry cooler, so each sees its real inlet temperature. With bypasses, the
      on/off HX and the idle chiller saw zero flow and the plant iteration oscillated.
      demand branch: LoadProfile:Plant carrying the hourly heat load (see loads.py)
  - Each economizer HX rejects to its own CondenserLoop served by a FluidCooler:SingleSpeed
    (dry, crossflow; I/O Reference 1.25.10).
  - IT power, CRAH fans, CDU (TCS) pumps and UPS and distribution losses are Exterior:FuelEquipment with
    hourly schedules (loads.py), so they appear on the facility electric meter. Fan, pump and electrical
    loss heat is added to the plant load it ends up in.
  - Equipment is sized at 100% IT, including the design electrical losses. With
    energyplus.variable_speed, plant loop flow follows the plant load and the plant pumps use the same
    part-load power law as the CRAH fans and CDU pumps.

Limitations are listed in the README. The main ones: no zone air model;
chiller curves are clamped to their data range (leaving water 4.4-10 C, condenser air 29.4-46.1 C).
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

from ..config import Project
from ..constants import CP_WATER_KJ_KGK, RHO_WATER_KG_M3
from ..sizing import SizingResult
from .loads import HourlyLoads, hourly_loads

ENERGYPLUS_VERSION = "25.2"
CHILLER_DATA = Path(__file__).parent.parent / "data" / "chiller_aircooled_carrier_30xa500.json"


@dataclass(frozen=True)
class PlantSpec:
    key: str  # short id used in object names, e.g. "CDU"
    load_w: float  # design heat the plant must remove (100% IT), including fan/pump heat
    supply_c: float  # plant loop supply setpoint
    delta_t_k: float  # plant loop design temperature rise
    hourly_w: tuple[float, ...] = ()  # hourly heat load, W; load_w is its design (100% IT) value


@dataclass(frozen=True)
class Parasitics:
    crah_fan_w: float
    cdu_pump_w: float


def parasitics(project: Project, result: SizingResult) -> Parasitics:
    """Design (100% IT) CRAH fan and CDU pump power, W."""
    h = hourly_loads(project, result)
    return Parasitics(crah_fan_w=h.crah_fan_design_w, cdu_pump_w=h.cdu_pump_design_w)


def plant_specs(project: Project, result: SizingResult) -> list[PlantSpec]:
    ep = _require_ep(project)
    hr = project.heat_rejection
    if hr is None:
        raise ValueError("the EnergyPlus model needs a heat_rejection section")
    h = hourly_loads(project, result)
    liquid = h.liquid_heat_w(result.liquid_kw * 1000)
    air = h.air_heat_w(result.air_kw * 1000)
    # Design load: the 100% IT value. Hourly loads never exceed it (fractions <= 1, flows <= design).
    liquid_d = result.liquid_kw * 1000 + h.cdu_pump_design_w
    air_d = result.air_kw * 1000 + h.crah_fan_design_w + h.loss_design_w

    def spec(key, design, hourly, supply, dt):
        return PlantSpec(key, design, supply, dt, tuple(hourly))

    if project.air.chw_supply_c is None:
        return [spec("Facility", liquid_d + air_d, [a + b for a, b in zip(liquid, air)], hr.facility_supply_c,
                     project.liquid_loop.delta_t_k)]
    specs = []
    if result.liquid_kw > 0:
        specs.append(spec("CDU", liquid_d, liquid, hr.facility_supply_c, project.liquid_loop.delta_t_k))
    if result.air_kw > 0:
        specs.append(spec("CRAH", air_d, air, project.air.chw_supply_c, ep.chw_delta_t_k))
    elif h.loss_design_w > 0:
        raise ValueError("electrical loss heat goes to the air side, but this project has no CRAH plant "
                         "(liquid_capture is 1 and air.chw_supply_c is set); omit chw_supply_c to use one plant")
    return specs


def plant_flow_fraction(project: Project, spec: PlantSpec) -> list[float]:
    """Hourly plant loop flow fraction: follows the load at design delta-T with variable speed, else 1."""
    vs = _require_ep(project).variable_speed
    if vs is None:
        return [1.0] * 8760
    return [min(max(w / spec.load_w, vs.min_flow_fraction), 1.0) for w in spec.hourly_w]


def economizer_schedule(project: Project, spec: PlantSpec) -> list[int]:
    """Hourly economizer enable (1/0) from the EPW: an outdoor-air lockout, as a BMS would apply.

    Enabled when the dry cooler can make water at least hx_min_delta_t_k colder than the plant
    return: OA + approach_k <= (supply + delta_t) - hx_min_delta_t_k. Fixing this per hour keeps the
    HX from switching on and off inside one timestep's plant iteration.
    """
    ep, hr, weather = _require_ep(project), project.heat_rejection, project.site.weather
    limit = spec.supply_c + spec.delta_t_k - ep.hx_min_delta_t_k - hr.approach_k
    return [1 if t <= limit else 0 for t in weather.dry_bulb_c]


def schedule_files(project: Project, result: SizingResult) -> dict[str, str]:
    """CSV files the model reads with Schedule:File, keyed by file name."""
    files = {}
    for s in plant_specs(project, result):
        k = s.key.lower()
        files[f"economizer_{k}.csv"] = "".join(f"{v}\n" for v in economizer_schedule(project, s))
        # LoadProfile:Plant sign convention (I/O Reference 1.38.1.1.4): negative = cooling load.
        files[f"load_{k}.csv"] = "".join(f"{-w:.1f}\n" for w in s.hourly_w)
        if _require_ep(project).variable_speed is not None:
            files[f"flow_{k}.csv"] = _csv(plant_flow_fraction(project, s))
    for name, design, hourly in _exterior_loads(project, result, hourly_loads(project, result)):
        files[_slug(name) + ".csv"] = _csv([w / design for w in hourly])
    return files


def _exterior_loads(project: Project, result: SizingResult, h: HourlyLoads) -> list[tuple[str, float, tuple]]:
    """(name, design W, hourly W) for each Exterior:FuelEquipment load with nonzero design power."""
    loads = [("IT Equipment", h.it_w, tuple(h.it_w * f for f in h.it_fraction)),
             ("CRAH Fans", h.crah_fan_design_w, h.crah_fan_w),
             ("CDU Pumps", h.cdu_pump_design_w, h.cdu_pump_w),
             ("UPS Losses", max(h.ups_loss_w) if project.electrical else 0.0, h.ups_loss_w),
             ("Distribution Losses", max(h.dist_loss_w) if project.electrical else 0.0, h.dist_loss_w)]
    return [(n, d, w) for n, d, w in loads if d > 0]


# End-use subcategory of each exterior load: its meter is "<subcategory>:ExteriorEquipment:Electricity".
SUBCATEGORY = {"IT Equipment": "IT", "CRAH Fans": "CRAH Fans", "CDU Pumps": "CDU Pumps",
               "UPS Losses": "UPS Losses", "Distribution Losses": "Distribution Losses"}


def _slug(name: str) -> str:
    return name.lower().replace(" ", "_")


def _csv(values) -> str:
    return "".join(f"{v:.6f}\n" for v in values)


def build_model(project: Project, result: SizingResult, schedule_dir: Path) -> dict:
    """schedule_dir: absolute folder where the schedule_files() CSVs are written."""
    ep = _require_ep(project)
    weather = project.site.weather
    if weather is None:
        raise ValueError("the EnergyPlus model needs site.epw")

    m: dict = {}
    _add(m, "Version", "Version 1", version_identifier=ENERGYPLUS_VERSION)
    _add(m, "Building", project.name[:90], north_axis=0, terrain="City")
    _add(m, "GlobalGeometryRules", "GlobalGeometryRules 1",  # required by the schema even with no surfaces
         starting_vertex_position="UpperLeftCorner", vertex_entry_direction="Counterclockwise",
         coordinate_system="Relative")
    _add(m, "SimulationControl", "SimulationControl 1",
         do_zone_sizing_calculation="No", do_system_sizing_calculation="No",
         do_plant_sizing_calculation="No", run_simulation_for_sizing_periods="No",
         run_simulation_for_weather_file_run_periods="Yes")
    _add(m, "Timestep", "Timestep 1", number_of_timesteps_per_hour=ep.timesteps_per_hour)
    _add(m, "RunPeriod", "Annual", begin_month=1, begin_day_of_month=1, end_month=12, end_day_of_month=31,
         use_weather_file_holidays_and_special_days="No", use_weather_file_daylight_saving_period="No")
    _add(m, "ScheduleTypeLimits", "Any Number")
    _add(m, "Schedule:Constant", "Always On", schedule_type_limits_name="Any Number", hourly_value=1)

    # Electric loads that are not plant equipment: design power x hourly fraction schedule.
    for name, design_w, _ in _exterior_loads(project, result, hourly_loads(project, result)):
        _schedule_file(m, f"{name} Fraction", schedule_dir / f"{_slug(name)}.csv")
        _exterior(m, name, design_w, SUBCATEGORY[name], f"{name} Fraction")

    chiller = json.loads(CHILLER_DATA.read_text(encoding="utf-8"))
    for role, curve in chiller["curves"].items():
        _add(m, curve["type"], f"Chiller {role.upper()}", **curve["fields"])

    hr = project.heat_rejection
    assert hr is not None  # checked in plant_specs
    outdoor_nodes = []
    for spec in plant_specs(project, result):
        _schedule_file(m, f"{spec.key} Economizer Enable", schedule_dir / f"economizer_{spec.key.lower()}.csv")
        _schedule_file(m, f"{spec.key} Load", schedule_dir / f"load_{spec.key.lower()}.csv")
        if ep.variable_speed is not None:
            _schedule_file(m, f"{spec.key} Flow Fraction", schedule_dir / f"flow_{spec.key.lower()}.csv")
        outdoor_nodes.append(_add_plant(m, spec, project, chiller))
    _add(m, "OutdoorAir:NodeList", "Outdoor Air Nodes", nodes=[{"node_or_nodelist_name": n} for n in outdoor_nodes])

    _outputs(m, [s.key for s in plant_specs(project, result)], electrical=project.electrical is not None)
    return m


def _add_plant(m: dict, spec: PlantSpec, project: Project, chiller: dict) -> str:
    """Add one plant (plant loop + condenser loop). Returns the chiller's outdoor-air condenser node."""
    ep = _require_ep(project)
    hr = project.heat_rejection
    weather = project.site.weather
    k = spec.key
    flow = spec.load_w / 1000 / (CP_WATER_KJ_KGK * spec.delta_t_k) / RHO_WATER_KG_M3  # m3/s
    cond_setpoint = spec.supply_c - ep.hx_approach_k
    cond_return = cond_setpoint + spec.delta_t_k  # same flow both sides -> same temperature change

    # Economizer HX UA for balanced counterflow: effectiveness e = dT / (dT + approach), NTU = e / (1 - e).
    ntu = spec.delta_t_k / ep.hx_approach_k
    ua = ntu * flow * RHO_WATER_KG_M3 * CP_WATER_KJ_KGK * 1000  # W/K

    # Dry cooler rated at the ambient where it alone carries the full load: leaving water - approach.
    fc_air = cond_setpoint - hr.approach_k
    fc_wb = weather.coincident_wet_bulb(fc_air)

    # Chiller sized so its curve-corrected capacity meets the load at the hotter of the design dry-bulb
    # and the hottest hour in the EPW. The 0.4% design value is exceeded ~35 h/yr by definition, and
    # with a constant load any shortfall accumulates in the loop, so size for every simulated hour.
    # Sized at the design (100% IT) load even with a load profile: nameplate is the peak.
    sizing_db = max(project.site.design_db_c, max(weather.dry_bulb_c))
    capft = chiller["curves"]["capft"]["fields"]
    cap_frac = _biquad(capft, spec.supply_c, sizing_db)
    ref_cap = spec.load_w / cap_frac

    # "{k} Load" (negative = cooling load) and "{k} Flow Fraction" are Schedule:Files added in build_model.
    vs = ep.variable_speed
    _add(m, "Schedule:Constant", f"{k} Supply Setpoint", schedule_type_limits_name="Any Number",
         hourly_value=spec.supply_c)
    _add(m, "Schedule:Constant", f"{k} Condenser Setpoint", schedule_type_limits_name="Any Number",
         hourly_value=cond_setpoint)

    # ---- Plant loop (water to CDUs or CRAH coils) ----
    loop = f"{k} Plant"
    n = lambda s: f"{loop} {s}"  # noqa: E731  node/object name helper
    _add(m, "PlantLoop", loop,
         fluid_type="Water", plant_equipment_operation_scheme_name=n("Operation"),
         loop_temperature_setpoint_node_name=n("Supply Outlet Node"),
         maximum_loop_temperature=80, minimum_loop_temperature=2,
         maximum_loop_flow_rate=flow, minimum_loop_flow_rate=vs.min_flow_fraction * flow if vs else 0,
         plant_side_inlet_node_name=n("Supply Inlet Node"), plant_side_outlet_node_name=n("Supply Outlet Node"),
         plant_side_branch_list_name=n("Supply Branches"), plant_side_connector_list_name=n("Supply Connectors"),
         demand_side_inlet_node_name=n("Demand Inlet Node"), demand_side_outlet_node_name=n("Demand Outlet Node"),
         demand_side_branch_list_name=n("Demand Branches"), demand_side_connector_list_name=n("Demand Connectors"),
         load_distribution_scheme="SequentialLoad")
    _add(m, "Sizing:Plant", n("Sizing"), plant_or_condenser_loop_name=loop, loop_type="Cooling",
         design_loop_exit_temperature=spec.supply_c, loop_design_temperature_difference=spec.delta_t_k)
    _add(m, "SetpointManager:Scheduled", n("Setpoint Manager"), control_variable="Temperature",
         schedule_name=f"{k} Supply Setpoint", setpoint_node_or_nodelist_name=n("Supply Outlet Node"))
    _add(m, "SetpointManager:Scheduled", n("Chiller Setpoint Manager"), control_variable="Temperature",
         schedule_name=f"{k} Supply Setpoint", setpoint_node_or_nodelist_name=f"{k} Chiller Outlet Node")

    # Part-load power fraction = C1 + C2 PLR + C3 PLR^2 + C4 PLR^3. Variable speed: c PLR + (1 - c) PLR^3,
    # the same law as loads.power_fraction. Constant flow: EnergyPlus default (linear), flow stays at design.
    pump_curve = {}
    if vs is not None:
        c = vs.pump_control_head_fraction
        pump_curve = dict(coefficient_1_of_the_part_load_performance_curve=0,
                          coefficient_2_of_the_part_load_performance_curve=c,
                          coefficient_3_of_the_part_load_performance_curve=0,
                          coefficient_4_of_the_part_load_performance_curve=1 - c,
                          design_minimum_flow_rate_fraction=vs.min_flow_fraction)
    _add(m, "Pump:VariableSpeed", n("Pump"), inlet_node_name=n("Supply Inlet Node"),
         outlet_node_name=n("Pump Outlet Node"), design_maximum_flow_rate=flow,
         design_pump_head=ep.plant_pump_head_kpa * 1000, design_power_consumption="Autosize", **pump_curve,
         # Continuous: the IT load is 24/7, and an intermittent pump can stall the loop at zero flow.
         pump_control_type="Continuous", end_use_subcategory=f"{k} Plant Pumps")
    hx = f"{k} Economizer HX"
    _add(m, "HeatExchanger:FluidToFluid", hx,
         availability_schedule_name=f"{k} Economizer Enable",
         loop_demand_side_inlet_node_name=f"{hx} Condenser Inlet Node",
         loop_demand_side_outlet_node_name=f"{hx} Condenser Outlet Node",
         loop_demand_side_design_flow_rate=flow,
         loop_supply_side_inlet_node_name=n("Pump Outlet Node"),
         loop_supply_side_outlet_node_name=n("Economizer Outlet Node"),
         loop_supply_side_design_flow_rate=flow,
         heat_exchange_model_type="CounterFlow", heat_exchanger_u_factor_times_area_value=ua,
         control_type="UncontrolledOn",  # enable/disable comes from the outdoor-air lockout schedule
         heat_transfer_metering_end_use_type="FreeCooling")

    ch = f"{k} Chiller"
    _add(m, "Chiller:Electric:EIR", ch,
         reference_capacity=ref_cap, reference_cop=chiller["reference_cop"],
         reference_leaving_chilled_water_temperature=chiller["reference_leaving_chilled_water_temperature_c"],
         reference_entering_condenser_fluid_temperature=chiller["reference_entering_condenser_fluid_temperature_c"],
         reference_chilled_water_flow_rate=flow, reference_condenser_fluid_flow_rate="Autosize",
         cooling_capacity_function_of_temperature_curve_name="Chiller CAPFT",
         electric_input_to_cooling_output_ratio_function_of_temperature_curve_name="Chiller EIRFT",
         electric_input_to_cooling_output_ratio_function_of_part_load_ratio_curve_name="Chiller EIRFPLR",
         minimum_part_load_ratio=chiller["minimum_part_load_ratio"],
         maximum_part_load_ratio=chiller["maximum_part_load_ratio"],
         optimum_part_load_ratio=chiller["optimum_part_load_ratio"],
         minimum_unloading_ratio=chiller["minimum_unloading_ratio"],
         chilled_water_inlet_node_name=f"{ch} Inlet Node", chilled_water_outlet_node_name=f"{ch} Outlet Node",
         condenser_inlet_node_name=f"{ch} Condenser Inlet Node",
         condenser_outlet_node_name=f"{ch} Condenser Outlet Node",
         condenser_type="AirCooled", fraction_of_compressor_electric_consumption_rejected_by_condenser=1.0,
         leaving_chilled_water_lower_temperature_limit=2.0, chiller_flow_mode="NotModulated",
         end_use_subcategory=f"{k} Chiller")

    _branch(m, n("Supply Inlet Branch"), [
        ("Pump:VariableSpeed", n("Pump"), n("Supply Inlet Node"), n("Pump Outlet Node")),
        ("HeatExchanger:FluidToFluid", hx, n("Pump Outlet Node"), n("Economizer Outlet Node")),
    ])
    _branch(m, n("Chiller Branch"), [("Chiller:Electric:EIR", ch, f"{ch} Inlet Node", f"{ch} Outlet Node")])
    _branch(m, n("Supply Outlet Branch"), [("Pipe:Adiabatic", n("Supply Outlet Pipe"),
                                            n("Supply Mixer Outlet Node"), n("Supply Outlet Node"))])
    _side(m, n("Supply"), n("Supply Inlet Branch"), [n("Chiller Branch")],
          n("Supply Outlet Branch"))

    load = f"{k} Heat Load"
    _add(m, "LoadProfile:Plant", load, inlet_node_name=f"{load} Inlet Node", outlet_node_name=f"{load} Outlet Node",
         load_schedule_name=f"{k} Load", peak_flow_rate=flow,
         flow_rate_fraction_schedule_name=f"{k} Flow Fraction" if vs else "Always On")
    _branch(m, n("Demand Inlet Branch"), [("Pipe:Adiabatic", n("Demand Inlet Pipe"),
                                           n("Demand Inlet Node"), n("Demand Splitter Inlet Node"))])
    _branch(m, n("Load Branch"), [("LoadProfile:Plant", load, f"{load} Inlet Node", f"{load} Outlet Node")])
    _branch(m, n("Demand Bypass Branch"), [("Pipe:Adiabatic", n("Demand Bypass"),
                                            n("Demand Bypass Inlet Node"), n("Demand Bypass Outlet Node"))])
    _branch(m, n("Demand Outlet Branch"), [("Pipe:Adiabatic", n("Demand Outlet Pipe"),
                                            n("Demand Mixer Outlet Node"), n("Demand Outlet Node"))])
    _side(m, n("Demand"), n("Demand Inlet Branch"), [n("Load Branch"), n("Demand Bypass Branch")],
          n("Demand Outlet Branch"))

    # The chiller trims to its own outlet setpoint: it cools whatever the economizer HX leaves above setpoint.
    # (Load-based dispatch did not hand the chiller the remainder when the HX sits on the inlet branch.)
    _add(m, "PlantEquipmentOperationSchemes", n("Operation"),
         control_scheme_1_object_type="PlantEquipmentOperation:ComponentSetpoint",
         control_scheme_1_name=n("Chiller Operation"), control_scheme_1_schedule_name="Always On")
    _add(m, "PlantEquipmentOperation:ComponentSetpoint", n("Chiller Operation"),
         equipment_1_object_type="Chiller:Electric:EIR", equipment_1_name=ch,
         demand_calculation_1_node_name=f"{ch} Inlet Node", setpoint_1_node_name=f"{ch} Outlet Node",
         component_1_flow_rate=flow, operation_1_type="Cooling")

    # ---- Condenser loop (economizer HX to dry cooler) ----
    cl = f"{k} Dry Cooler Loop"
    c = lambda s: f"{cl} {s}"  # noqa: E731
    fc = f"{k} Dry Cooler"
    _add(m, "CondenserLoop", cl,
         fluid_type="Water", condenser_equipment_operation_scheme_name=c("Operation"),
         condenser_loop_temperature_setpoint_node_name=c("Supply Outlet Node"),
         maximum_loop_temperature=80, minimum_loop_temperature=2,
         maximum_loop_flow_rate=flow, minimum_loop_flow_rate=0,
         condenser_side_inlet_node_name=c("Supply Inlet Node"), condenser_side_outlet_node_name=c("Supply Outlet Node"),
         condenser_side_branch_list_name=c("Supply Branches"),
         condenser_side_connector_list_name=c("Supply Connectors"),
         demand_side_inlet_node_name=c("Demand Inlet Node"), demand_side_outlet_node_name=c("Demand Outlet Node"),
         condenser_demand_side_branch_list_name=c("Demand Branches"),
         condenser_demand_side_connector_list_name=c("Demand Connectors"),
         load_distribution_scheme="SequentialLoad")
    _add(m, "Sizing:Plant", c("Sizing"), plant_or_condenser_loop_name=cl, loop_type="Condenser",
         design_loop_exit_temperature=cond_setpoint, loop_design_temperature_difference=spec.delta_t_k)
    _add(m, "SetpointManager:Scheduled", c("Setpoint Manager"), control_variable="Temperature",
         schedule_name=f"{k} Condenser Setpoint", setpoint_node_or_nodelist_name=c("Supply Outlet Node"))

    _add(m, "Pump:VariableSpeed", c("Pump"), inlet_node_name=c("Supply Inlet Node"),
         outlet_node_name=c("Pump Outlet Node"), design_maximum_flow_rate=flow,
         design_pump_head=ep.condenser_pump_head_kpa * 1000, design_power_consumption="Autosize",
         # Continuous: with an intermittent pump the HX's on/off test reads a stale condenser node and the
         # plant iteration fails to converge when ambient is near the switch-over temperature.
         pump_control_type="Continuous", end_use_subcategory=f"{k} Dry Cooler Pumps")
    _add(m, "FluidCooler:SingleSpeed", fc,
         water_inlet_node_name=f"{fc} Inlet Node", water_outlet_node_name=f"{fc} Outlet Node",
         performance_input_method="NominalCapacity", nominal_capacity=spec.load_w,
         design_entering_water_temperature=cond_return, design_entering_air_temperature=fc_air,
         design_entering_air_wetbulb_temperature=fc_wb, design_water_flow_rate=flow,
         design_air_flow_rate="Autosize", design_air_flow_rate_fan_power="Autosize")

    _branch(m, c("Supply Inlet Branch"), [("Pump:VariableSpeed", c("Pump"), c("Supply Inlet Node"),
                                           c("Pump Outlet Node"))])
    _branch(m, c("Dry Cooler Branch"), [("FluidCooler:SingleSpeed", fc, f"{fc} Inlet Node", f"{fc} Outlet Node")])
    _branch(m, c("Supply Outlet Branch"), [("Pipe:Adiabatic", c("Supply Outlet Pipe"),
                                            c("Supply Mixer Outlet Node"), c("Supply Outlet Node"))])
    _side(m, c("Supply"), c("Supply Inlet Branch"), [c("Dry Cooler Branch")],
          c("Supply Outlet Branch"))

    _branch(m, c("Demand Inlet Branch"), [("Pipe:Adiabatic", c("Demand Inlet Pipe"),
                                           c("Demand Inlet Node"), c("Demand Splitter Inlet Node"))])
    _branch(m, c("HX Branch"), [("HeatExchanger:FluidToFluid", hx, f"{hx} Condenser Inlet Node",
                                 f"{hx} Condenser Outlet Node")])
    _branch(m, c("Demand Outlet Branch"), [("Pipe:Adiabatic", c("Demand Outlet Pipe"),
                                            c("Demand Mixer Outlet Node"), c("Demand Outlet Node"))])
    _side(m, c("Demand"), c("Demand Inlet Branch"), [c("HX Branch")],
          c("Demand Outlet Branch"))

    _add(m, "CondenserEquipmentOperationSchemes", c("Operation"),
         control_scheme_1_object_type="PlantEquipmentOperation:CoolingLoad",
         control_scheme_1_name=c("Dry Cooler Operation"), control_scheme_1_schedule_name="Always On")
    _add(m, "PlantEquipmentOperation:CoolingLoad", c("Dry Cooler Operation"),
         load_range_1_lower_limit=0, load_range_1_upper_limit=1e9, range_1_equipment_list_name=c("Dry Coolers"))
    _add(m, "CondenserEquipmentList", c("Dry Coolers"),
         equipment=[{"equipment_object_type": "FluidCooler:SingleSpeed", "equipment_name": fc}])

    return f"{ch} Condenser Inlet Node"


def _outputs(m: dict, keys: list[str], electrical: bool = False) -> None:
    meters = ["Electricity:Facility", "ExteriorEquipment:Electricity", "IT:ExteriorEquipment:Electricity",
              "Cooling:Electricity", "Pumps:Electricity", "HeatRejection:Electricity"]
    if electrical:
        meters += ["UPS Losses:ExteriorEquipment:Electricity", "Distribution Losses:ExteriorEquipment:Electricity"]
    for meter in meters:
        _add(m, "Output:Meter", meter, key_name=meter, reporting_frequency="Hourly")
    variables = [("*", "Site Outdoor Air Drybulb Temperature")]
    for k in keys:
        variables += [
            (f"{k} Economizer HX", "Fluid Heat Exchanger Heat Transfer Rate"),
            (f"{k} Chiller", "Chiller Evaporator Cooling Rate"),
            (f"{k} Chiller", "Chiller Electricity Rate"),
            (f"{k} Plant Supply Outlet Node", "System Node Temperature"),
        ]
    for i, (key, var) in enumerate(variables):
        _add(m, "Output:Variable", f"Output Variable {i + 1}", key_value=key, variable_name=var,
             reporting_frequency="Hourly")


# ---- small helpers ----

def _add(m: dict, obj_type: str, name: str, **fields) -> None:
    bucket = m.setdefault(obj_type, {})
    if name in bucket:
        raise ValueError(f"duplicate {obj_type} named {name!r}")
    bucket[name] = fields


def _exterior(m: dict, name: str, watts: float, subcategory: str, schedule: str = "Always On") -> None:
    _add(m, "Exterior:FuelEquipment", name, fuel_use_type="Electricity", schedule_name=schedule,
         design_level=watts, end_use_subcategory=subcategory)


def _schedule_file(m: dict, name: str, csv_path: Path) -> None:
    """Hourly Schedule:File, one value per line, no header. Held constant within the hour."""
    _add(m, "Schedule:File", name, schedule_type_limits_name="Any Number",
         file_name=str(csv_path), column_number=1, rows_to_skip_at_top=0, number_of_hours_of_data=8760,
         column_separator="Comma", interpolate_to_timestep="No", minutes_per_item=60)


def _branch(m: dict, name: str, components: list[tuple[str, str, str, str]]) -> None:
    _add(m, "Branch", name, components=[
        {"component_object_type": t, "component_name": cn, "component_inlet_node_name": i,
         "component_outlet_node_name": o} for t, cn, i, o in components])
    for t, cn, i, o in components:
        if t == "Pipe:Adiabatic":
            _add(m, "Pipe:Adiabatic", cn, inlet_node_name=i, outlet_node_name=o)


def _side(m: dict, prefix: str, inlet_branch: str, parallel: list[str], outlet_branch: str) -> None:
    _add(m, "BranchList", f"{prefix} Branches",
         branches=[{"branch_name": b} for b in [inlet_branch, *parallel, outlet_branch]])
    _add(m, "Connector:Splitter", f"{prefix} Splitter", inlet_branch_name=inlet_branch,
         branches=[{"outlet_branch_name": b} for b in parallel])
    _add(m, "Connector:Mixer", f"{prefix} Mixer", outlet_branch_name=outlet_branch,
         branches=[{"inlet_branch_name": b} for b in parallel])
    _add(m, "ConnectorList", f"{prefix} Connectors",
         connector_1_object_type="Connector:Splitter", connector_1_name=f"{prefix} Splitter",
         connector_2_object_type="Connector:Mixer", connector_2_name=f"{prefix} Mixer")


def _biquad(f: dict, x: float, y: float) -> float:
    """Evaluate a Curve:Biquadratic the way EnergyPlus does: clamp inputs, then clamp output."""
    x = min(max(x, f["minimum_value_of_x"]), f["maximum_value_of_x"])
    y = min(max(y, f["minimum_value_of_y"]), f["maximum_value_of_y"])
    v = (f["coefficient1_constant"] + f["coefficient2_x"] * x + f["coefficient3_x_2"] * x * x
         + f["coefficient4_y"] * y + f["coefficient5_y_2"] * y * y + f["coefficient6_x_y"] * x * y)
    lo, hi = f.get("minimum_curve_output", -math.inf), f.get("maximum_curve_output", math.inf)
    return min(max(v, lo), hi)


def _require_ep(project: Project):
    if project.energyplus is None:
        raise ValueError("the EnergyPlus model needs an energyplus section in the input")
    return project.energyplus


def to_epjson(m: dict) -> str:
    return json.dumps(m, indent=2)

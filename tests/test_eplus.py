"""EnergyPlus model tests. Unit tests are hand-checked; the end-to-end run needs EnergyPlus 25.2.

Project used here (same loads as the sizing tests): 40 racks x 50 kW = 2000 kW IT, 70% liquid.
  Liquid flow = 1400 / (4.18 * 10) / 1000 = 0.0334928 m3/s
  Air flow    = 600 / (1.006 * 12) / 1.2  = 41.4182 m3/s
"""
import json

import pytest

from dcplant.config import load_project
from dcplant.eplus.compose import (
    _biquad,
    build_model,
    economizer_schedule,
    parasitics,
    plant_specs,
    schedule_files,
    to_epjson,
)
from dcplant.eplus.run import find_engine
from dcplant.sizing import size_project
from test_weather import write_epw

EP_SECTION = (
    "energyplus:\n  chw_delta_t_k: 6\n  plant_pump_head_kpa: 150\n  condenser_pump_head_kpa: 100\n"
    "  cdu_pump_head_kpa: 200\n  pump_efficiency: 0.7\n  fan_pressure_pa: 500\n  fan_efficiency: 0.6\n"
    "  hx_min_delta_t_k: 2\n  hx_approach_k: 2\n"
)


def make(tmp_path, capture=0.70, chw="  chw_supply_c: 18\n", extra=""):
    write_epw(tmp_path / "t.epw")
    yml = tmp_path / "p.yaml"
    yml.write_text(
        "name: t\nsite:\n  epw: t.epw\n"
        f"it:\n  racks: 40\n  kw_per_rack: 50\n  liquid_capture: {capture}\n"
        "liquid_loop:\n  supply_c: 35\n  delta_t_k: 10\n  cdu_capacity_kw: 1000\n  cdu_approach_k: 3\n"
        f"air:\n  delta_t_k: 12\n{chw}"
        "heat_rejection:\n  facility_supply_c: 32\n  approach_k: 5\n" + EP_SECTION + extra,
        encoding="utf-8",
    )
    project = load_project(yml)
    return project, size_project(project)


def test_parasitics(tmp_path):
    p, r = make(tmp_path)
    par = parasitics(p, r)
    # CDU pumps: 0.0334928 m3/s * 200,000 Pa / 0.7 = 9,569.4 W
    assert par.cdu_pump_w == pytest.approx(9569.4, rel=1e-4)
    # CRAH fans: 41.4182 m3/s * 500 Pa / 0.6 = 34,515.2 W
    assert par.crah_fan_w == pytest.approx(34515.2, rel=1e-4)


def test_plant_loads_include_fan_and_pump_heat(tmp_path):
    p, r = make(tmp_path)
    specs = {s.key: s for s in plant_specs(p, r)}
    assert specs["Liquid"].load_w == pytest.approx(1_400_000 + 9569.4, rel=1e-6)
    assert specs["Liquid"].supply_c == 32 and specs["Liquid"].delta_t_k == 10
    assert specs["Air"].load_w == pytest.approx(600_000 + 34515.2, rel=1e-6)
    assert specs["Air"].supply_c == 18 and specs["Air"].delta_t_k == 6


def test_single_plant_without_chw(tmp_path):
    p, r = make(tmp_path, chw="")
    specs = plant_specs(p, r)
    assert [s.key for s in specs] == ["Facility"]
    assert specs[0].load_w == pytest.approx(2_000_000 + 9569.4 + 34515.2, rel=1e-6)


def test_air_only_has_no_liquid_plant(tmp_path):
    p, r = make(tmp_path, capture=0.0)
    assert [s.key for s in plant_specs(p, r)] == ["Air"]


def test_economizer_lockout_schedule(tmp_path):
    p, r = make(tmp_path)
    liquid, air = plant_specs(p, r)
    # Liquid: enabled when OA <= 32 + 10 - 2 - 5 = 35 C. Synthetic year: 35 hours at 41-42 C, rest 20 C.
    assert sum(economizer_schedule(p, liquid)) == 8725
    # Air: enabled when OA <= 18 + 6 - 2 - 5 = 17 C. Every synthetic hour is 20 C or warmer -> 0.
    assert sum(economizer_schedule(p, air)) == 0
    files = schedule_files(p, r)
    assert {"economizer_liquid.csv", "economizer_air.csv"} <= set(files)
    assert len(files["economizer_liquid.csv"].splitlines()) == 8760


def test_hx_ua_from_approach(tmp_path):
    p, r = make(tmp_path)
    m = build_model(p, r, tmp_path)
    hx = m["HeatExchanger:FluidToFluid"]["Liquid Economizer HX"]
    # Balanced counterflow, NTU = dT / approach = 10 / 2 = 5.
    # UA = 5 * m_dot * cp; m_dot = 1,409,569.4 W / (4180 * 10) = 33.7218 kg/s -> UA = 704,785 W/K
    assert hx["heat_exchanger_u_factor_times_area_value"] == pytest.approx(704_785, rel=1e-4)


def test_load_sign_is_cooling(tmp_path):
    p, r = make(tmp_path)
    m = build_model(p, r, tmp_path)
    # LoadProfile:Plant: negative = cooling load on the loop (I/O Reference 1.38.1.1.4).
    assert m["Schedule:File"]["Liquid Load"]["file_name"].endswith("load_liquid.csv")
    assert all(float(v) < 0 for v in schedule_files(p, r)["load_liquid.csv"].splitlines())


def test_biquad_clamps_inputs_and_output():
    f = {"coefficient1_constant": 0, "coefficient2_x": 1, "coefficient3_x_2": 0, "coefficient4_y": 0,
         "coefficient5_y_2": 0, "coefficient6_x_y": 0, "minimum_value_of_x": 0, "maximum_value_of_x": 10,
         "minimum_value_of_y": 0, "maximum_value_of_y": 1, "minimum_curve_output": 0, "maximum_curve_output": 8}
    assert _biquad(f, 5, 0) == 5  # in range: f = x
    assert _biquad(f, 9, 0) == 8  # output clamped to 8
    assert _biquad(f, -3, 0) == 0  # x clamped to 0


def test_model_is_json_with_consistent_branches(tmp_path):
    p, r = make(tmp_path)
    m = json.loads(to_epjson(build_model(p, r, tmp_path)))
    branches = m["Branch"]
    listed = {b["branch_name"] for bl in m["BranchList"].values() for b in bl["branches"]}
    assert listed == set(branches)  # every branch is on a list, and every listed branch exists
    for name, b in branches.items():  # components inside a branch connect outlet -> inlet
        comps = b["components"]
        for a, c in zip(comps, comps[1:]):
            assert a["component_outlet_node_name"] == c["component_inlet_node_name"], name


def _engine_available() -> bool:
    try:
        find_engine()
        return True
    except FileNotFoundError:
        return False


@pytest.mark.skipif(not _engine_available(), reason="EnergyPlus 25.2 not installed")
def test_energyplus_run_holds_setpoints(tmp_path):
    from dcplant.eplus import simulate

    p, r = make(tmp_path)
    res = simulate(p, r, tmp_path / "run")
    assert res.severe == 0
    assert res.it_kwh == pytest.approx(2000 * 8760, rel=1e-6)  # constant 2000 kW for a year
    for plant in res.plants:  # chillers are sized for the hottest hour (42 C), so setpoints always hold
        assert plant.hours_above_setpoint == 0
    # Synthetic year: 20 C almost always. Liquid plant: dry cooler makes 25 C water at full load when
    # OA <= 25 C, so the HX carries the load in the 8725 hours at 20 C. 35 hot hours need the chiller.
    liquid = next(pl for pl in res.plants if pl.key == "Liquid")
    assert liquid.max_supply_c == pytest.approx(32.0, abs=0.1)
    assert liquid.economizer_only_h == pytest.approx(8725, abs=5)
    assert res.pue > 1.0

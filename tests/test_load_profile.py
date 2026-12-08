"""IT load profile tests: CSV input, the EnergyPlus schedules it drives, and an end-to-end run.

Project from test_eplus.make: 2000 kW IT, 70% liquid -> liquid 1400 kW, air 600 kW.
  Liquid plant fixed heat = CDU pumps 9,569.4 W; air plant fixed heat = CRAH fans 34,515.2 W.
Profile used here: 0.5 for the first 4380 hours, 1.0 for the last 4380 (mean 0.75).
"""
import importlib.util

import pytest

from dcplant.eplus.compose import build_model, plant_specs, schedule_files
from dcplant.load_profile import read_profile_csv
from test_eplus import _engine_available, make

HALF = [0.5] * 4380 + [1.0] * 4380
PROFILE_YAML = "load_profile:\n  csv: profile.csv\n"


def write_profile(tmp_path, values=HALF, header="fraction_IT_capacity\n"):
    (tmp_path / "profile.csv").write_text(header + "".join(f"{v}\n" for v in values), encoding="utf-8")


def with_profile(tmp_path, **kw):
    write_profile(tmp_path)
    return make(tmp_path, extra=PROFILE_YAML, **kw)


def test_reads_csv_with_and_without_header(tmp_path):
    write_profile(tmp_path, header="")
    assert read_profile_csv(tmp_path / "profile.csv").fractions == tuple(HALF)
    write_profile(tmp_path, header="whatever\n")  # single column: any header name
    assert read_profile_csv(tmp_path / "profile.csv").mean == pytest.approx(0.75)


def test_reads_shape_maker_column_from_wide_csv(tmp_path):
    rows = "".join(f"t{i},{v}\n" for i, v in enumerate(HALF))
    (tmp_path / "p.csv").write_text("timestamp,fraction_IT_capacity\n" + rows, encoding="utf-8")
    assert read_profile_csv(tmp_path / "p.csv").fractions == tuple(HALF)


@pytest.mark.parametrize("values, message", [
    ([0.5] * 8759, "8759 hourly values"),
    ([0.5] * 8759 + [1.2], "hour 8760 is 1.2"),
    ([-0.1] + [0.5] * 8759, "hour 1 is -0.1"),
])
def test_rejects_bad_profiles(tmp_path, values, message):
    write_profile(tmp_path, values)
    with pytest.raises(ValueError, match=message):
        read_profile_csv(tmp_path / "profile.csv")


def test_config_needs_exactly_one_source(tmp_path):
    write_profile(tmp_path)
    with pytest.raises(ValueError, match="exactly one"):
        make(tmp_path, extra="load_profile:\n  csv: profile.csv\n  shape_maker: {}\n")


def test_no_profile_is_full_load_every_hour(tmp_path):
    p, r = make(tmp_path)
    assert p.load_profile is None
    files = schedule_files(p, r)
    assert set(files["it_equipment.csv"].splitlines()) == {"1.000000"}
    liquid = plant_specs(p, r)[0]
    assert all(w == pytest.approx(liquid.load_w) for w in liquid.hourly_w)


def test_plant_load_scales_it_heat_not_fan_and_pump_heat(tmp_path):
    p, r = with_profile(tmp_path)  # no variable_speed: fans and pumps at design flow
    liquid, air = plant_specs(p, r)
    lq = liquid.hourly_w
    assert lq[0] == pytest.approx(0.5 * 1_400_000 + 9569.4, rel=1e-6)  # 709,569.4 W
    assert lq[-1] == pytest.approx(liquid.load_w)  # full load = design load
    assert air.hourly_w[0] == pytest.approx(0.5 * 600_000 + 34515.2, rel=1e-6)  # 334,515.2 W


def test_schedule_files_and_model_use_the_profile(tmp_path):
    p, r = with_profile(tmp_path)
    files = schedule_files(p, r)
    assert set(files) == {"economizer_liquid.csv", "economizer_air.csv", "load_liquid.csv", "load_air.csv",
                          "it_equipment.csv", "crah_fans.csv", "cdu_pumps.csv"}
    assert files["it_equipment.csv"].splitlines()[0] == "0.500000"
    load = [float(x) for x in files["load_liquid.csv"].splitlines()]
    assert len(load) == 8760 and load[0] == pytest.approx(-709_569.4, abs=0.1)  # negative = cooling load
    m = build_model(p, r, tmp_path)
    assert "Liquid Load" not in m.get("Schedule:Constant", {})
    assert m["Schedule:File"]["Liquid Load"]["file_name"].endswith("load_liquid.csv")
    assert m["Exterior:FuelEquipment"]["IT Equipment"]["schedule_name"] == "IT Equipment Fraction"
    # Chiller still sized at the design load, not the profile's peak or mean.
    base = tmp_path / "base"
    base.mkdir()
    p0, r0 = make(base)
    m0 = build_model(p0, r0, base)
    assert (m["Chiller:Electric:EIR"]["Liquid Chiller"]["reference_capacity"]
            == pytest.approx(m0["Chiller:Electric:EIR"]["Liquid Chiller"]["reference_capacity"]))


@pytest.mark.skipif(importlib.util.find_spec("shape_maker") is None, reason="shape_maker not installed")
def test_shape_maker_source_is_repeatable(tmp_path):
    yml = "load_profile:\n  shape_maker: {diurnal_style: customer_diurnal, l0: 0.6, seed: 7}\n"
    p1, _ = make(tmp_path, extra=yml)
    p2, _ = make(tmp_path, extra=yml)
    assert p1.load_profile.fractions == p2.load_profile.fractions
    assert len(p1.load_profile.fractions) == 8760
    assert 0.5 < p1.load_profile.mean < 0.7


@pytest.mark.skipif(not _engine_available(), reason="EnergyPlus 25.2 not installed")
def test_energyplus_run_with_profile(tmp_path):
    from dcplant.eplus import simulate

    p, r = with_profile(tmp_path)
    res = simulate(p, r, tmp_path / "run")
    assert res.severe == 0
    assert res.it_kwh == pytest.approx(2000 * 0.75 * 8760, rel=1e-6)
    for plant in res.plants:
        assert plant.hours_above_setpoint == 0

"""UPS/distribution losses and variable-speed fans and pumps (dcplant/eplus/loads.py). Hand-checked.

Project from test_eplus.make: 2000 kW IT, 70% liquid -> liquid 1400 kW, air 600 kW.
Efficiencies used (the ASHRAE 90.4-2025 Table 8.6 maximum losses, >= 100 kW):
  UPS          100%: 0.945  75%: 0.945  50%: 0.940  25%: 0.930
  distribution 100%: 0.942  75%: 0.954  50%: 0.964  25%: 0.975
At 100%: distribution loss = 2000 (1/0.942 - 1) = 123.142 kW
         UPS loss = 2000/0.942 (1/0.945 - 1) = 2123.142 x 0.0582011 = 123.570 kW
         total 246.712 kW
"""
import pytest

from dcplant.eplus.compose import build_model, plant_flow_fraction, plant_specs, schedule_files
from dcplant.eplus.loads import elc, hourly_loads, interpolate, power_fraction
from test_eplus import _engine_available, make
from test_load_profile import HALF, write_profile

ELECTRICAL = ("electrical:\n"
              "  ups_efficiency: {25: 0.930, 50: 0.940, 75: 0.945, 100: 0.945}\n"
              "  distribution_efficiency: {25: 0.975, 50: 0.964, 75: 0.954, 100: 0.942}\n")
VS = "  variable_speed:\n    min_flow_fraction: 0.3\n    pump_control_head_fraction: 0.25\n" \
     "    fan_control_pressure_fraction: 0.25\n"


def test_interpolate_and_hold_ends():
    pts = ((0.25, 0.93), (0.5, 0.94), (1.0, 0.945))
    assert interpolate(pts, 0.75) == pytest.approx(0.9425)
    assert interpolate(pts, 0.1) == 0.93 and interpolate(pts, 1.2) == 0.945


def test_power_fraction():
    # x (c + (1 - c) x^2), c = 0.25: x = 0.5 -> 0.5 (0.25 + 0.75 x 0.25) = 0.21875
    assert power_fraction(0.5, 0.3, 0.25) == (0.5, pytest.approx(0.21875))
    assert power_fraction(0.1, 0.3, 0.25)[0] == 0.3  # floored at min flow
    assert power_fraction(1.0, 0.3, 0.25)[1] == pytest.approx(1.0)


def test_losses_at_design(tmp_path):
    p, r = make(tmp_path, extra=ELECTRICAL)
    h = hourly_loads(p, r)
    assert h.dist_loss_w[0] == pytest.approx(123_142, rel=1e-4)
    assert h.ups_loss_w[0] == pytest.approx(123_570, rel=1e-4)
    assert elc(p, 1.0) == pytest.approx(0.055 + 0.058)  # 90.4 ELC: sum of segment losses
    assert elc(p, 0.25) == pytest.approx(0.070 + 0.025)


def test_loss_heat_goes_to_air_plant_and_crah_airflow(tmp_path):
    p, r = make(tmp_path, extra=ELECTRICAL)
    liquid, air = plant_specs(p, r)
    assert liquid.load_w == pytest.approx(1_400_000 + 9569.4, rel=1e-5)  # unchanged
    # CRAH fans scale with air heat: 34,515.2 W x (600 + 246.712) / 600 = 48,707.3 W
    h = hourly_loads(p, r)
    assert h.crah_fan_design_w == pytest.approx(48_707.3, rel=1e-4)
    assert air.load_w == pytest.approx(600_000 + 246_712 + 48_707.3, rel=1e-4)
    m = build_model(p, r, tmp_path)
    assert m["Exterior:FuelEquipment"]["UPS Losses"]["end_use_subcategory"] == "UPS Losses"


def test_variable_speed_cdu_pumps_and_plant_flow(tmp_path):
    write_profile(tmp_path)
    p, r = make(tmp_path, extra=VS + "load_profile:\n  csv: profile.csv\n")  # VS belongs under energyplus
    h = hourly_loads(p, r)
    # CDU pumps at 50% IT: 9,569.4 W x 0.21875 = 2,093.3 W
    assert h.cdu_pump_w[0] == pytest.approx(9569.4 * 0.21875, rel=1e-4)
    assert h.cdu_pump_w[-1] == pytest.approx(9569.4, rel=1e-4)
    liquid = plant_specs(p, r)[0]
    # Liquid plant at 50% IT: (700,000 + 2,093.3) / 1,409,569.4 = 0.49809
    assert plant_flow_fraction(p, liquid)[0] == pytest.approx(0.49809, rel=1e-4)
    m = build_model(p, r, tmp_path)
    pump = m["Pump:VariableSpeed"]["Liquid Plant Pump"]
    assert pump["coefficient_2_of_the_part_load_performance_curve"] == 0.25
    assert pump["coefficient_4_of_the_part_load_performance_curve"] == 0.75
    assert m["LoadProfile:Plant"]["Liquid Heat Load"]["flow_rate_fraction_schedule_name"] == "Liquid Flow Fraction"
    assert "flow_liquid.csv" in schedule_files(p, r)


def test_bad_efficiency_rejected(tmp_path):
    with pytest.raises(ValueError, match="electrical.ups_efficiency"):
        make(tmp_path, extra="electrical:\n  ups_efficiency: {100: 1.2}\n  distribution_efficiency: {100: 0.95}\n")


@pytest.mark.skipif(not _engine_available(), reason="EnergyPlus 25.2 not installed")
def test_energyplus_run_with_losses_and_variable_speed(tmp_path):
    from dcplant.eplus import simulate

    write_profile(tmp_path)
    p, r = make(tmp_path, extra=VS + "load_profile:\n  csv: profile.csv\n" + ELECTRICAL)
    h = hourly_loads(p, r)
    res = simulate(p, r, tmp_path / "run")
    assert res.severe == 0
    for plant in res.plants:
        assert plant.hours_above_setpoint == 0
    assert res.it_kwh == pytest.approx(2000 * 0.75 * 8760, rel=1e-6)
    assert res.electrical_loss_kwh == pytest.approx((sum(h.ups_loss_w) + sum(h.dist_loss_w)) / 1000, rel=1e-4)
    assert res.pue_with_losses > res.pue > 1.0
    assert sum(HALF) == 0.75 * 8760

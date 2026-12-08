"""Hand-checked tests. Each expected value is worked out in the comment above it."""
import math
from dataclasses import replace

import pytest

from dcplant.config import AirSide, HeatRejection, ITLoad, LiquidLoop, Project, Site
from dcplant.pipes import friction_factor, select_pipe, size_header
from dcplant.sizing import size_project


def make_project(**overrides) -> Project:
    base = Project(
        name="test",
        site=Site(design_db_c=35.0),
        it=ITLoad(racks=40, kw_per_rack=50, liquid_capture=0.70),  # IT = 2000 kW
        liquid_loop=LiquidLoop(supply_c=30, delta_t_k=10, cdu_capacity_kw=1000,
                               pipe_velocity_ms=2.0, pipe_length_m=150),
        air=AirSide(delta_t_k=12.0),
        heat_rejection=HeatRejection(facility_supply_c=40.0, approach_k=5.0, chiller_cop=6.0),
    )
    return replace(base, **overrides)


def test_heat_split_conserves_energy():
    r = size_project(make_project())
    assert r.it_kw == pytest.approx(2000)
    assert r.liquid_kw == pytest.approx(1400)  # 2000 * 0.70
    assert r.air_kw == pytest.approx(600)  # 2000 - 1400
    assert r.liquid_kw + r.air_kw == pytest.approx(r.it_kw)


def test_liquid_flow():
    # m_dot = 1400 kW / (4.18 kJ/kg-K * 10 K) = 33.49 kg/s
    # volume = 33.49 / 1000 = 0.03349 m3/s = 33.49 L/s
    r = size_project(make_project())
    assert r.liquid_flow_m3s == pytest.approx(1400 / (4.18 * 10) / 1000, rel=1e-9)
    assert r.liquid_flow_m3s * 1000 == pytest.approx(33.49, abs=0.01)


def test_air_flow():
    # m_dot = 600 kW / (1.006 * 12 K) = 600 / 12.072 = 49.70 kg/s
    # volume = 49.70 / 1.2 = 41.42 m3/s
    r = size_project(make_project())
    assert r.air_flow_m3s == pytest.approx(600 / (1.006 * 12) / 1.2, rel=1e-9)
    assert r.air_flow_m3s == pytest.approx(41.42, abs=0.01)


def test_cdu_count_is_n_plus_one():
    # 1400 kW liquid / 1000 kW per CDU = 1.4 -> ceil = 2 required, 3 installed (N+1)
    r = size_project(make_project())
    assert r.cdu_required == 2
    assert r.cdu_installed == 3


def test_cdu_count_exact_multiple():
    # 2000 kW liquid / 1000 kW per CDU = 2.0 exactly -> 2 required, 3 installed
    r = size_project(make_project(it=ITLoad(racks=40, kw_per_rack=50, liquid_capture=1.0)))
    assert r.cdu_required == 2
    assert r.cdu_installed == 3


def test_zero_liquid_capture_has_no_loop():
    r = size_project(make_project(it=ITLoad(racks=40, kw_per_rack=50, liquid_capture=0.0)))
    assert r.liquid_flow_m3s == 0
    assert r.header is None
    assert r.cdu_required == 0 and r.cdu_installed == 0
    assert r.air_kw == pytest.approx(2000)


def test_header_pipe_selection():
    # Q = 0.010 m3/s, v = 2 m/s -> A = 0.005 m2 -> D = sqrt(4A/pi) = 0.0798 m = 3.14 in.
    # Schedule 40 IDs: 3" = 3.07 in (too small), 3.5" = 3.55 in (first that fits) -> NPS 3.5.
    h = size_header(flow_m3s=0.010, velocity_ms=2.0, length_m=100)
    assert h is not None
    assert h.pipe.nps_in == 3.5
    assert h.velocity_ms == pytest.approx(0.010 / (math.pi * h.pipe.id_m**2 / 4))
    assert h.velocity_ms <= 2.0


def test_select_pipe_raises_when_too_big():
    with pytest.raises(ValueError):
        select_pipe(1.0)  # 1 m ID is beyond the table


def test_pressure_drop_is_positive_and_scales_with_velocity():
    slow = size_header(flow_m3s=0.010, velocity_ms=1.0, length_m=100)
    fast = size_header(flow_m3s=0.010, velocity_ms=3.0, length_m=100)
    assert slow is not None and fast is not None
    assert fast.dp_per_100m_pa > slow.dp_per_100m_pa > 0


def test_friction_factor_laminar_sanity():
    # Turbulent, smooth-ish pipe: f should be in the usual 0.01-0.05 band at Re = 1e5.
    f = friction_factor(1e5, 0.1)
    assert 0.01 < f < 0.05


def test_dry_cooler_feasible_when_supply_warm_enough():
    # 35 C design + 5 K approach = 40 C; facility supply 40 C -> feasible (<=)
    r = size_project(make_project())
    assert r.min_dry_cooler_supply_c == pytest.approx(40.0)
    assert r.dry_cooler_feasible is True
    assert r.chiller_required is False
    assert r.chiller_electric_kw == 0


def test_chiller_required_when_dry_cooler_cannot_reach_supply():
    # 35 + 5 = 40 C minimum; facility supply 35 C -> not feasible.
    # Chiller draw = 2000 kW / COP 6 = 333.3 kW.
    p = make_project(heat_rejection=HeatRejection(facility_supply_c=35.0, approach_k=5.0, chiller_cop=6.0))
    r = size_project(p)
    assert r.dry_cooler_feasible is False
    assert r.chiller_required is True
    assert r.chiller_electric_kw == pytest.approx(2000 / 6)


def test_no_heat_rejection_section_leaves_rejection_unsized():
    r = size_project(make_project(heat_rejection=None))
    assert r.dry_cooler_feasible is None
    assert r.chiller_required is False

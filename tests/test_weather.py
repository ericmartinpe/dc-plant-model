"""EPW reader tests. The EPW files are generated here, so every expected value is hand-checked.

Synthetic year: hours 0-33 at 42.0 C, hour 34 at 41.0 C, the other 8725 hours at 20.0 C.
  - 0.4% design: 8760 * 0.004 = 35.04 -> the 35th-highest hour = 41.0 C.
  - Hours at or below 30 C: 8760 - 35 = 8725.
"""
import datetime

import pytest

from dcplant.config import load_project
from dcplant.sizing import size_project
from dcplant.weather import read_epw

HEADER_DESIGN = (
    "DESIGN CONDITIONS,1,Test source,,Heating,12,-4.2,-1.6,-13,1.2,-0.4,-9.4,1.7,1.4,12.1,5.6,10.8,7,4.3,20,"
    "Cooling,8,10.4,29.4,18.3,27.4,17.5,25.5,17,19.2,27.9,18.2,26,17.4,24.4"
)


def write_epw(path, design_line=HEADER_DESIGN, dry_bulb=None):
    if dry_bulb is None:
        dry_bulb = [42.0] * 34 + [41.0] + [20.0] * 8725
    lines = [
        "LOCATION,Testville,XX,USA,synthetic,000000,40.0,-100.0,-6.0,100.0",
        design_line,
        "TYPICAL/EXTREME PERIODS,0",
        "GROUND TEMPERATURES,0",
        "HOLIDAYS/DAYLIGHT SAVINGS,No,0,0,0",
        "COMMENTS 1,synthetic test file",
        "COMMENTS 2,",
        "DATA PERIODS,1,1,Data,Sunday, 1/1,12/31",
    ]
    start = datetime.datetime(2021, 1, 1)  # a non-leap year: 8760 hours
    for i, t in enumerate(dry_bulb):
        d = start + datetime.timedelta(hours=i)
        fields = [2021, d.month, d.day, d.hour + 1, 60, "?9?9?9?9E0?9?9?9", t, 5.0, 50, 101000, 0, 0]
        lines.append(",".join(str(f) for f in fields + [0] * (35 - len(fields))))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_reads_8760_hours_and_location(tmp_path):
    w = read_epw(write_epw(tmp_path / "t.epw"))
    assert len(w.dry_bulb_c) == 8760
    assert w.location == "Testville"


def test_header_design_value_is_preferred(tmp_path):
    # The header says 29.4 C (ASHRAE value); hourly data would give 41.0 C.
    w = read_epw(write_epw(tmp_path / "t.epw"))
    assert w.header_db_0_4pct_c == pytest.approx(29.4)
    assert w.design_db_0_4pct() == pytest.approx(29.4)


def test_hourly_design_value_is_35th_highest(tmp_path):
    w = read_epw(write_epw(tmp_path / "t.epw"))
    assert w.design_db_0_4pct_hourly() == pytest.approx(41.0)


def test_falls_back_to_hourly_when_header_missing(tmp_path):
    w = read_epw(write_epw(tmp_path / "t.epw", design_line="DESIGN CONDITIONS,1,none"))
    assert w.header_db_0_4pct_c is None
    assert w.design_db_0_4pct() == pytest.approx(41.0)


def test_economizer_hours_at_threshold(tmp_path):
    w = read_epw(write_epw(tmp_path / "t.epw"))
    assert w.hours_at_or_below(30.0) == 8725
    assert w.hours_at_or_below(42.0) == 8760
    assert w.hours_at_or_below(19.0) == 0


def test_missing_dry_bulb_is_rejected(tmp_path):
    values = [20.0] * 8760
    values[100] = 99.9
    with pytest.raises(ValueError, match="missing"):
        read_epw(write_epw(tmp_path / "t.epw", dry_bulb=values))


def test_non_epw_file_is_rejected(tmp_path):
    bad = tmp_path / "bad.epw"
    bad.write_text("not a weather file\n" * 9000, encoding="utf-8")
    with pytest.raises(ValueError, match="not an EPW"):
        read_epw(bad)


def test_yaml_with_epw_sizes_from_file(tmp_path):
    epw = write_epw(tmp_path / "t.epw")
    yml = tmp_path / "proj.yaml"
    yml.write_text(
        "name: t\n"
        "site:\n  epw: t.epw\n"
        "it:\n  racks: 40\n  kw_per_rack: 50\n  liquid_capture: 0.70\n"
        "liquid_loop:\n  supply_c: 45\n  delta_t_k: 10\n  cdu_capacity_kw: 1000\n"
        "heat_rejection:\n  facility_supply_c: 40\n  approach_k: 5\n",
        encoding="utf-8",
    )
    r = size_project(load_project(yml))
    # Design DB from header 29.4 C; min dry-cooler supply = 29.4 + 5 = 34.4 C <= 40 C -> feasible.
    assert r.min_dry_cooler_supply_c == pytest.approx(34.4)
    assert r.dry_cooler_feasible is True
    # Economizer: ambient <= 40 - 5 = 35 C. All hours except 35 at 42/41 C qualify -> 8725.
    assert r.economizer_hours == 8725

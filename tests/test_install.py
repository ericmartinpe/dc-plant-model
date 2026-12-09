"""EnergyPlus install location and EPW lookup."""
from pathlib import Path

import pytest

from dcplant import install
from dcplant.config import _find_epw


def test_default_engine_per_os(monkeypatch):
    monkeypatch.delenv("ENERGYPLUS_EXE", raising=False)
    monkeypatch.setattr(install.sys, "platform", "linux")
    assert install.default_engine() == Path("/usr/local/EnergyPlus-25-2-0") / install.EXE_NAME
    assert install.weather_dir() == Path("/usr/local/EnergyPlus-25-2-0/WeatherData")
    monkeypatch.setattr(install.sys, "platform", "darwin")
    assert install.weather_dir() == Path("/Applications/EnergyPlus-25-2-0/WeatherData")
    monkeypatch.setattr(install.sys, "platform", "win32")
    assert install.weather_dir() == Path("C:/EnergyPlusV25-2-0/WeatherData")
    monkeypatch.setattr(install.sys, "platform", "sunos5")
    assert install.default_engine() is None and install.weather_dir() is None


def test_env_var_sets_engine_and_weather_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("ENERGYPLUS_EXE", str(tmp_path / "eplus" / "energyplus"))
    assert install.weather_dir() == tmp_path / "eplus" / "WeatherData"


def test_find_epw_prefers_input_dir_then_weather_dir(monkeypatch, tmp_path):
    inputs, wd = tmp_path / "inputs", tmp_path / "eplus" / "WeatherData"
    inputs.mkdir()
    wd.mkdir(parents=True)
    monkeypatch.setenv("ENERGYPLUS_EXE", str(tmp_path / "eplus" / "energyplus"))
    (wd / "a.epw").write_text("x")
    assert _find_epw("a.epw", inputs) == wd / "a.epw"
    (inputs / "a.epw").write_text("x")
    assert _find_epw("a.epw", inputs) == inputs / "a.epw"
    with pytest.raises(FileNotFoundError, match="missing.epw"):
        _find_epw("missing.epw", inputs)

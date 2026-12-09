"""Where EnergyPlus 25.2 is installed, by operating system.

The executable is $ENERGYPLUS_EXE if set, else the default install path for this OS. Its folder also holds
WeatherData/, the TMY3 weather files that ship with EnergyPlus; the example inputs use those.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

DEFAULT_INSTALL_DIRS = {
    "win32": Path("C:/EnergyPlusV25-2-0"),
    "darwin": Path("/Applications/EnergyPlus-25-2-0"),
    "linux": Path("/usr/local/EnergyPlus-25-2-0"),
}
EXE_NAME = "energyplus.exe" if sys.platform == "win32" else "energyplus"


def default_engine() -> Path | None:
    """$ENERGYPLUS_EXE, else the default install's executable for this OS (None on an unknown OS)."""
    if os.environ.get("ENERGYPLUS_EXE"):
        return Path(os.environ["ENERGYPLUS_EXE"])
    install = DEFAULT_INSTALL_DIRS.get(sys.platform)
    return install / EXE_NAME if install else None


def weather_dir() -> Path | None:
    """The WeatherData folder next to the EnergyPlus executable from default_engine()."""
    engine = default_engine()
    return engine.parent / "WeatherData" if engine else None

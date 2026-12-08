"""Run EnergyPlus on a composed model."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

DEFAULT_ENGINES = {
    "win32": Path("C:/EnergyPlusV25-2-0/energyplus.exe"),
    "darwin": Path("/Applications/EnergyPlus-25-2-0/energyplus"),
    "linux": Path("/usr/local/EnergyPlus-25-2-0/energyplus"),
}


def find_engine(engine: str | Path | None = None) -> Path:
    """EnergyPlus executable: the argument, else $ENERGYPLUS_EXE, else the default 25.2 install path."""
    candidate = engine or os.environ.get("ENERGYPLUS_EXE") or DEFAULT_ENGINES.get(sys.platform)
    if candidate is None or not Path(candidate).is_file():
        raise FileNotFoundError(
            f"EnergyPlus not found at {candidate!s}; pass --engine or set ENERGYPLUS_EXE"
        )
    return Path(candidate)


def run_energyplus(model_path: Path, epw_path: Path, out_dir: Path, engine: str | Path | None = None) -> Path:
    """Run a simulation with ReadVars (CSV output). Returns out_dir. Raises on a fatal error."""
    exe = find_engine(engine).resolve()
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [str(exe), "--weather", str(Path(epw_path).resolve()), "--output-directory", str(out_dir), "--readvars",
           str(Path(model_path).resolve())]
    # cwd=out_dir: ReadVars writes readvars.audit to the working directory, so parallel runs sharing one
    # directory fail on Windows when they collide on that file.
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=out_dir)
    err_file = out_dir / "eplusout.err"
    err_text = err_file.read_text(encoding="utf-8", errors="replace") if err_file.exists() else ""
    if proc.returncode != 0 or "EnergyPlus Terminated--Fatal Error" in err_text:
        severe = "\n".join(line for line in err_text.splitlines() if "** Severe" in line or "**  Fatal" in line
                           or "**   ~~~" in line)
        raise RuntimeError(f"EnergyPlus failed (exit {proc.returncode}). See {err_file}\n{severe[-4000:]}")
    return out_dir


def error_summary(out_dir: Path) -> tuple[int, int]:
    """(warnings, severe errors) from the final line of eplusout.err."""
    text = (out_dir / "eplusout.err").read_text(encoding="utf-8", errors="replace")
    match = re.search(r"Completed Successfully-- (\d+) Warning; (\d+) Severe Errors", text)
    if not match:
        raise RuntimeError(f"could not read the error summary in {out_dir / 'eplusout.err'}")
    return int(match.group(1)), int(match.group(2))

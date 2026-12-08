"""EnergyPlus model: compose an epJSON from a sized project, run it, and read annual PUE."""
from __future__ import annotations

from pathlib import Path

from ..config import Project
from ..sizing import SizingResult
from .compose import build_model, plant_specs, schedule_files, to_epjson
from .results import EnergyPlusResult, format_results, read_results
from .run import error_summary, run_energyplus

__all__ = ["simulate", "read_run", "build_model", "format_results", "EnergyPlusResult"]


def simulate(project: Project, result: SizingResult, out_dir: Path, engine: str | None = None) -> EnergyPlusResult:
    """Write model.epJSON to out_dir, run EnergyPlus, and return annual results."""
    if project.site.weather is None or project.site.weather.path is None:
        raise ValueError("the EnergyPlus model needs site.epw")
    out_dir.mkdir(parents=True, exist_ok=True)
    model_path = out_dir / "model.epJSON"
    for name, text in schedule_files(project, result).items():
        (out_dir / name).write_text(text, encoding="utf-8")
    model_path.write_text(to_epjson(build_model(project, result, out_dir.resolve())), encoding="utf-8")
    run_energyplus(model_path, project.site.weather.path, out_dir, engine)
    return read_run(project, result, out_dir)


def read_run(project: Project, result: SizingResult, out_dir: Path) -> EnergyPlusResult:
    """Annual results of a finished run in out_dir, without running EnergyPlus again."""
    warnings, severe = error_summary(out_dir)
    specs = plant_specs(project, result)
    return read_results(out_dir, [s.key for s in specs], [s.load_w for s in specs], [s.supply_c for s in specs],
                        warnings, severe)

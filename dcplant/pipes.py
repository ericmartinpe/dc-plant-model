"""Secondary-loop pipe selection and Darcy-Weisbach pressure drop.

Pipe data: ASME/ANSI Schedule 40 steel pipe, from dcplant/data/pipe_schedule_40.csv.
See the README for the source and its caveat.
"""
from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .constants import IN_TO_M, MU_WATER_PA_S, PIPE_ROUGHNESS_M, RHO_WATER_KG_M3

SCHEDULE_40_CSV = Path(__file__).parent / "data" / "pipe_schedule_40.csv"


@dataclass(frozen=True)
class Pipe:
    nps_in: float
    od_in: float
    wall_in: float
    id_in: float

    @property
    def id_m(self) -> float:
        return self.id_in * IN_TO_M

    @property
    def label(self) -> str:
        return f'{self.nps_in:g}"'


@dataclass(frozen=True)
class HeaderSizing:
    pipe: Pipe
    flow_m3s: float
    velocity_ms: float
    reynolds: float
    friction_factor: float
    dp_per_100m_pa: float

    @property
    def dp_per_100m_kpa(self) -> float:
        return self.dp_per_100m_pa / 1000.0


@lru_cache(maxsize=1)
def load_schedule_40() -> tuple[Pipe, ...]:
    """Return Schedule 40 pipe sizes, sorted by inside diameter."""
    pipes = []
    with SCHEDULE_40_CSV.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            pipes.append(
                Pipe(
                    nps_in=float(row["nps_in"]),
                    od_in=float(row["od_in"]),
                    wall_in=float(row["wall_in"]),
                    id_in=float(row["id_in"]),
                )
            )
    return tuple(sorted(pipes, key=lambda p: p.id_in))


def select_pipe(required_id_m: float) -> Pipe:
    """Smallest Schedule 40 pipe whose inside diameter is at least required_id_m."""
    for pipe in load_schedule_40():
        if pipe.id_m >= required_id_m:
            return pipe
    raise ValueError(
        f"No Schedule 40 pipe in the table has an inside diameter of at least "
        f"{required_id_m / IN_TO_M:.2f} in. Reduce the flow or raise the velocity limit."
    )


def friction_factor(reynolds: float, id_m: float) -> float:
    """Swamee-Jain explicit approximation to the Colebrook equation.

    Valid for 5e3 < Re < 1e8 and 1e-6 < roughness/D < 1e-2.
    """
    rel_rough = PIPE_ROUGHNESS_M / id_m
    return 0.25 / (math.log10(rel_rough / 3.7 + 5.74 / reynolds**0.9)) ** 2


def size_header(
    flow_m3s: float,
    velocity_ms: float,
    length_m: float,
) -> HeaderSizing | None:
    """Pick the smallest Schedule 40 pipe whose velocity is at or below velocity_ms,
    then compute the pressure drop over length_m.

    Returns None when there is no flow (for example, zero liquid capture).
    """
    if flow_m3s <= 0:
        return None
    if velocity_ms <= 0:
        raise ValueError("pipe velocity must be positive")

    required_area = flow_m3s / velocity_ms
    required_id_m = math.sqrt(4.0 * required_area / math.pi)
    pipe = select_pipe(required_id_m)

    area = math.pi * pipe.id_m**2 / 4.0
    velocity = flow_m3s / area
    reynolds = RHO_WATER_KG_M3 * velocity * pipe.id_m / MU_WATER_PA_S
    f = friction_factor(reynolds, pipe.id_m)
    dp_per_m = f * (1.0 / pipe.id_m) * RHO_WATER_KG_M3 * velocity**2 / 2.0
    return HeaderSizing(
        pipe=pipe,
        flow_m3s=flow_m3s,
        velocity_ms=velocity,
        reynolds=reynolds,
        friction_factor=f,
        dp_per_100m_pa=dp_per_m * 100.0,
    )

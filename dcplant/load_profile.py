"""Hourly IT load profile: 8760 fractions of nameplate IT power (racks x kW/rack).

Two sources:
  - csv: one value per hour, either a single numeric column or a column named
    fraction_IT_capacity (the column name shape_maker writes). An optional header row is allowed.
  - shape_maker: generated with LBNL's shape_maker (github.com/LBNL-DataCenter-CoE/shape_maker),
    an optional dependency imported only when this source is used.

Nameplate is the peak: equipment is sized at fraction 1.0, and the profile only changes annual energy.
A CSV value above 1 is an input error. shape_maker adds uniform noise without clamping, so its output
is clipped to 1.0.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

HOURS = 8760
SHAPE_MAKER_COLUMN = "fraction_IT_capacity"
DIURNAL_STYLES = ("flat", "business_diurnal", "business_high_diurnal", "customer_diurnal", "customer_high_diurnal")
NOISE_STYLES = ("low_noise", "high_noise")


@dataclass(frozen=True)
class LoadProfile:
    fractions: tuple[float, ...]  # 8760 hourly values, 0-1
    source: str  # short description for reports

    @property
    def mean(self) -> float:
        return sum(self.fractions) / len(self.fractions)


def _check(values: list[float], source: str) -> LoadProfile:
    if len(values) != HOURS:
        raise ValueError(f"load profile {source} has {len(values)} hourly values; expected {HOURS}")
    bad = [(i + 1, v) for i, v in enumerate(values) if not 0.0 <= v <= 1.0]
    if bad:
        hour, v = bad[0]
        raise ValueError(f"load profile {source}: hour {hour} is {v}; values must be fractions of nameplate, 0-1 "
                         f"({len(bad)} values out of range)")
    return LoadProfile(fractions=tuple(values), source=source)


def read_profile_csv(path: Path) -> LoadProfile:
    with path.open(newline="", encoding="utf-8-sig") as fh:
        rows = [r for r in csv.reader(fh) if r and any(c.strip() for c in r)]
    if not rows:
        raise ValueError(f"load profile {path} is empty")
    col = 0
    try:
        float(rows[0][0])
    except ValueError:  # header row
        header = [h.strip() for h in rows.pop(0)]
        if SHAPE_MAKER_COLUMN in header:
            col = header.index(SHAPE_MAKER_COLUMN)
        elif len(header) != 1:
            raise ValueError(f"load profile {path}: with several columns, one must be named {SHAPE_MAKER_COLUMN}")
    try:
        values = [float(r[col]) for r in rows]
    except (ValueError, IndexError) as exc:
        raise ValueError(f"load profile {path}: non-numeric or missing value ({exc})") from None
    return _check(values, str(path.name))


def generate_shape_maker(diurnal_style: str, noise_style: str, l0: float, seed: int) -> LoadProfile:
    if diurnal_style not in DIURNAL_STYLES:
        raise ValueError(f"load_profile.shape_maker.diurnal_style must be one of {DIURNAL_STYLES}")
    if noise_style not in NOISE_STYLES:
        raise ValueError(f"load_profile.shape_maker.noise_style must be one of {NOISE_STYLES}")
    if not 0.0 < l0 <= 1.0:
        raise ValueError(f"load_profile.shape_maker.l0 must be in (0, 1], got {l0}")
    try:
        import numpy as np
        from shape_maker.load_shapes import generate_specific_it_load_profiles
    except ImportError:
        raise ValueError("load_profile.shape_maker needs the shape_maker package: "
                         "pip install git+https://github.com/LBNL-DataCenter-CoE/shape_maker") from None
    # random_state must be a numpy RandomState: shape_maker calls .choice() and .uniform() on it.
    df = generate_specific_it_load_profiles(l0=l0, noise_style=noise_style, diurnal_style=diurnal_style,
                                            random_state=np.random.RandomState(seed), num_days=365,
                                            hourly_averaging=True)
    values = [min(max(float(v), 0.0), 1.0) for v in df[SHAPE_MAKER_COLUMN]]
    return _check(values, f"shape_maker {diurnal_style}, {noise_style}, l0 {l0}, seed {seed}")


def load_profile_from_config(raw: dict, base_dir: Path) -> LoadProfile:
    if ("csv" in raw) == ("shape_maker" in raw):
        raise ValueError("load_profile needs exactly one of 'csv' or 'shape_maker'")
    if "csv" in raw:
        path = Path(str(raw["csv"]))
        return read_profile_csv(path if path.is_absolute() else base_dir / path)
    sm = raw["shape_maker"] or {}
    return generate_shape_maker(
        diurnal_style=str(sm.get("diurnal_style", "flat")),
        noise_style=str(sm.get("noise_style", "low_noise")),
        l0=float(sm.get("l0", 0.7)),
        seed=int(sm.get("seed", 0)),
    )


def to_csv(profile: LoadProfile) -> str:
    return f"{SHAPE_MAKER_COLUMN}\n" + "".join(f"{v:.6f}\n" for v in profile.fractions)

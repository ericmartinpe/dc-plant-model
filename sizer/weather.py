"""EnergyPlus weather (EPW) reader: dry-bulb design value and economizer hours.

EPW layout: 8 header records, then 8760 hourly records of comma-separated fields.
Field index 6 is dry-bulb (C). Missing dry-bulb is coded 99.9 in the standard.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from pathlib import Path

DRY_BULB_COL = 6
REL_HUMIDITY_COL = 8
MISSING_DRY_BULB = 99.0  # values >= this are treated as missing (EPW uses 99.9)
HEADER_RECORDS = 8
HOURS_PER_YEAR = 8760
DESIGN_FRACTION_0_4_PCT = 0.004


@dataclass(frozen=True)
class Weather:
    location: str
    dry_bulb_c: tuple[float, ...]
    header_db_0_4pct_c: float | None  # ASHRAE 0.4% cooling DB as printed in the EPW DESIGN CONDITIONS record
    rel_humidity_pct: tuple[float, ...] = field(default=(), repr=False)
    path: Path | None = None

    def design_db_0_4pct_hourly(self) -> float:
        """Dry-bulb exceeded in 0.4% of hours: the 35th-highest of 8760 (8760 * 0.004 = 35.04).

        A cross-check only. TMY files trim extremes, so this can run below the ASHRAE value.
        """
        n = len(self.dry_bulb_c)
        k = max(1, round(n * DESIGN_FRACTION_0_4_PCT))
        return sorted(self.dry_bulb_c, reverse=True)[k - 1]

    def design_db_0_4pct(self) -> float:
        """Design dry-bulb for sizing: the ASHRAE value from the header, else the hourly estimate."""
        if self.header_db_0_4pct_c is not None:
            return self.header_db_0_4pct_c
        return self.design_db_0_4pct_hourly()

    def coincident_wet_bulb(self, dry_bulb_c: float, band_k: float = 1.0) -> float:
        """Wet-bulb at a given dry-bulb, using the median RH of hours within +/- band_k of it
        (or of the 24 hours nearest to it, if none fall in the band).

        Wet-bulb from Stull (2011), J. Appl. Meteor. Climatol. 50, 2267-2269, valid at sea-level
        pressure for RH 5-99% and -20 to 50 C (stated error about 0.3 K).
        """
        if not self.rel_humidity_pct:
            raise ValueError("no relative humidity data")
        pairs = list(zip(self.dry_bulb_c, self.rel_humidity_pct))
        rh = [h for t, h in pairs if abs(t - dry_bulb_c) <= band_k]
        if not rh:
            rh = [h for _, h in sorted(pairs, key=lambda p: abs(p[0] - dry_bulb_c))[:24]]
        return stull_wet_bulb(dry_bulb_c, statistics.median(rh))

    def hours_at_or_below(self, threshold_c: float) -> int:
        """Count of hours where dry-bulb <= threshold: the free-cooling (economizer) hours."""
        return sum(1 for t in self.dry_bulb_c if t <= threshold_c)


def read_epw(path: str | Path) -> Weather:
    path = Path(path)
    with path.open(encoding="utf-8", errors="replace") as fh:
        lines = fh.read().splitlines()

    if len(lines) < HEADER_RECORDS + HOURS_PER_YEAR:
        raise ValueError(f"{path.name}: expected {HEADER_RECORDS + HOURS_PER_YEAR} lines, got {len(lines)}")
    if not lines[0].upper().startswith("LOCATION"):
        raise ValueError(f"{path.name}: first record is not LOCATION; not an EPW file")

    location = lines[0].split(",")[1].strip() if "," in lines[0] else path.name
    header_db = _header_db_0_4pct(lines[1])

    dry_bulb: list[float] = []
    rel_humidity: list[float] = []
    for lineno, line in enumerate(lines[HEADER_RECORDS : HEADER_RECORDS + HOURS_PER_YEAR], start=HEADER_RECORDS + 1):
        fields = line.split(",")
        try:
            value = float(fields[DRY_BULB_COL])
        except (IndexError, ValueError) as exc:
            raise ValueError(f"{path.name} line {lineno}: unreadable dry-bulb") from exc
        if value >= MISSING_DRY_BULB:
            raise ValueError(f"{path.name} line {lineno}: dry-bulb is missing ({value})")
        dry_bulb.append(value)
        rel_humidity.append(float(fields[REL_HUMIDITY_COL]))

    return Weather(location=location, dry_bulb_c=tuple(dry_bulb), header_db_0_4pct_c=header_db,
                   rel_humidity_pct=tuple(rel_humidity), path=path.resolve())


def stull_wet_bulb(t_c: float, rh_pct: float) -> float:
    """Stull (2011) empirical wet-bulb temperature, C."""
    return (t_c * math.atan(0.151977 * math.sqrt(rh_pct + 8.313659))
            + math.atan(t_c + rh_pct) - math.atan(rh_pct - 1.676331)
            + 0.00391838 * rh_pct ** 1.5 * math.atan(0.023101 * rh_pct) - 4.686035)


def _header_db_0_4pct(design_line: str) -> float | None:
    """Read the cooling DB 0.4% value from the DESIGN CONDITIONS record.

    Layout after the 'Cooling' token: hottest month, DB range, DB 0.4%, ...
    Returns None if the record is missing or unparseable; the caller then falls back to hourly data.
    """
    if not design_line.upper().startswith("DESIGN CONDITIONS"):
        return None
    fields = [f.strip() for f in design_line.split(",")]
    try:
        idx = fields.index("Cooling")
        return float(fields[idx + 3])
    except (ValueError, IndexError):
        return None

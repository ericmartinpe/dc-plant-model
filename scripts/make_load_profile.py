"""Write an 8760-hour IT load profile CSV with LBNL's shape_maker, for use as load_profile.csv in an input.

Usage: python scripts/make_load_profile.py OUT.csv [--style business_high_diurnal] [--noise low_noise]
                                           [--l0 0.6] [--seed 42]
Needs shape_maker: pip install git+https://github.com/LBNL-DataCenter-CoE/shape_maker
Values are fractions of nameplate IT power, clipped to 0-1 (see dcplant/load_profile.py).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dcplant.load_profile import DIURNAL_STYLES, NOISE_STYLES, generate_shape_maker, to_csv  # noqa: E402


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("out", type=Path)
    ap.add_argument("--style", default="business_high_diurnal", choices=DIURNAL_STYLES)
    ap.add_argument("--noise", default="low_noise", choices=NOISE_STYLES)
    ap.add_argument("--l0", type=float, default=0.6, help="target annual average fraction (shape_maker l0)")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args(argv)
    profile = generate_shape_maker(a.style, a.noise, a.l0, a.seed)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(to_csv(profile), encoding="utf-8")
    f = profile.fractions
    print(f"{a.out}: {profile.source}; mean {profile.mean:.3f}, min {min(f):.3f}, max {max(f):.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""Write synthetic AWI-ESM3 output for the tutorial: yearly files as XIOS names and shapes them.

    uv run python examples/awiesm3/make_demo_input.py

Writes ``demo/outdata/`` next to this file: monthly 2t, tisr, tsr, t on pressure levels and
skt (for docs/getting-started.md, which has no rule for it), daily 2t, and daily maximum and
minimum 2 m temperature on a small native grid (``atmos_day_minmax_*``, 8 x 16 cells with their
vertices; the real one has 40320), for 2000-2001.
``tisr`` is written without a units attribute, as some model output is, so the run file's units
table has something to do. The data are random numbers; the builder is the one the tests use
(``tests/conftest.py``).
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "tests"))

from conftest import XIOS_PLEV_HPA, write_xios  # noqa: E402  # ty: ignore[import-not-found]

# Plausible ranges, so that the written values look like the variables: temperatures in K, and
# the radiation as XIOS accumulates it over each one-hour step, in J m-2 (rsut 30 .. 190 W m-2).
RANGES = {
    "2t": (220.0, 310.0),
    "skt": (215.0, 320.0),
    "t": (190.0, 300.0),
    "tisr": (1.1e6, 1.4e6),
    "tsr": (0.7e6, 1.0e6),
    "tasmax": (285.0, 320.0),
    "tasmin": (215.0, 285.0),
}
NATIVE = {"daily": True, "cells": (8, 16)}
FILES = [
    ("atm_remapped_1m_2t", {"2t": "K"}, {}),
    ("atm_remapped_1m_tisr", {"tisr": None}, {}),
    ("atm_remapped_1m_tsr", {"tsr": "J m-2"}, {"seed": 2}),
    ("atm_remapped_1m_pl_t", {"t": "K"}, {"levels": XIOS_PLEV_HPA}),
    ("atm_remapped_1d_2t", {"2t": "K"}, {"daily": True}),
    ("atm_remapped_1m_skt", {"skt": "K"}, {"seed": 3}),
    ("atmos_day_minmax_tasmax", {"tasmax": "K"}, {**NATIVE, "operation": "maximum"}),
    ("atmos_day_minmax_tasmin", {"tasmin": "K"}, {**NATIVE, "operation": "minimum", "seed": 4}),
]


def main() -> None:
    out = HERE / "demo" / "outdata"
    out.mkdir(parents=True, exist_ok=True)
    for stem, variables, kw in FILES:
        for path in write_xios(out, stem, variables, range(2000, 2002), ranges=RANGES, **kw):
            print(path.relative_to(HERE))


if __name__ == "__main__":
    main()

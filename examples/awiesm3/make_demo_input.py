"""Write synthetic AWI-ESM3 output for the tutorial: yearly files as XIOS names and shapes them.

    uv run python examples/awiesm3/make_demo_input.py

Writes ``demo/outdata/`` next to this file: monthly 2t, tisr, tsr, t on pressure levels and
skt (for docs/getting-started.md, which has no rule for it), and daily 2t, for 2000-2001.
``tisr`` is written without a units attribute, as some model output is, so the run file's units
table has something to do. The data are random numbers; the builder is the one the tests use
(``tests/conftest.py``).
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "tests"))

from conftest import XIOS_PLEV_HPA, write_xios  # noqa: E402  # ty: ignore[import-not-found]

FILES = [
    ("atm_remapped_1m_2t_1m", {"2t": "K"}, {}),
    ("atm_remapped_1m_tisr_1m", {"tisr": None}, {}),
    ("atm_remapped_1m_tsr_1m", {"tsr": "J m-2"}, {"seed": 2}),
    ("atm_remapped_1m_pl_t_1m_pl", {"t": "K"}, {"levels": XIOS_PLEV_HPA}),
    ("atm_remapped_1d_2t_1d", {"2t": "K"}, {"daily": True}),
    ("atm_remapped_1m_skt_1m", {"skt": "K"}, {"seed": 3}),
]


def main() -> None:
    out = HERE / "demo" / "outdata"
    out.mkdir(parents=True, exist_ok=True)
    for stem, variables, kw in FILES:
        for path in write_xios(out, stem, variables, range(2000, 2002), **kw):
            print(path.relative_to(HERE))


if __name__ == "__main__":
    main()

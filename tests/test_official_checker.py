"""The official CMIP7 checker (cc-plugin-wcrp) as referee of the files toypycmor writes.

The project's own checks say a file is right; this test asks the checker CMIP7 data is
published with. Every mandatory finding and warning it reports on the example outputs must be
in ``KNOWN``, with the reason it isn't fixed yet; an entry no file triggers any more must go.
Informational findings (an optional ``comment``) are not tracked.
"""

import re

import pytest
from conftest import G235_CELLS, IDENTITY, MODEL, RULES, XIOS_PLEV_HPA, XiosFiles, load_native_rule

from toypycmor import cv
from toypycmor.cmorize import cmorize
from toypycmor.rules import RunConfig

pytest.importorskip("compliance_checker")
from compliance_checker.suite import CheckSuite

SUITE = "wcrp_cmip7:1.0"
MANDATORY, WARNING = 3, 2  # the checker's weights; 1 is information

# Finding names with the variable's name replaced by {var}, each with why it is still there.
KNOWN = {
    "[COORD011] Horizontal grid cell count": (
        "the synthetic grid is 8 x 16; g271 is registered as 192 x 400 (76800 cells). Real "
        "AWI-ESM3 output on g271 has no findings (Levante, 2026-12-19)"
    ),
}

FILES = {
    "tas": [("atm_remapped_1m_2t", {"2t": "K"}, {})],
    "rsut": [
        ("atm_remapped_1m_tisr", {"tisr": "J m-2"}, {}),
        ("atm_remapped_1m_tsr", {"tsr": "J m-2"}, {"seed": 2}),
    ],
    "ta": [("atm_remapped_1m_pl_t", {"t": "K"}, {"levels": XIOS_PLEV_HPA})],
}


def findings(path, variable: str) -> dict[str, list[str]]:
    """Mandatory findings and warnings of the official checker: name -> messages."""
    suite = CheckSuite()
    suite.load_all_available_checkers()
    results, errors = suite.run_all(suite.load_dataset(str(path)), [SUITE], skip_checks=[])[SUITE]
    assert not errors, errors  # the checker itself broke
    found = {}
    for r in results:
        passed, total = r.value if isinstance(r.value, tuple) else (r.value, True)
        if passed != total and r.weight >= WARNING:
            name = re.sub(rf"'{re.escape(variable)}'", "'{var}'", r.name)
            found[name] = list(r.msgs)
    return found


@pytest.fixture(scope="module", autouse=True)
def universe():
    """The checker looks grid labels up in esgvoc's universe database; without it COORD011
    reports a failed lookup instead of checking the grid."""
    import esgvoc.api as ev

    try:
        grid = ev.get_term_in_data_descriptor("grid", "g271")
    except Exception as err:  # esgvoc raises several types when nothing is installed
        pytest.fail(f"no esgvoc universe database ({err}); run: uv run {cv.INSTALL}")
    if grid is None:
        pytest.fail(f"g271 not in the esgvoc universe database; run: uv run {cv.INSTALL}")


@pytest.fixture(scope="module")
def written(tmp_path_factory) -> dict[str, dict[str, list[str]]]:
    """The checker's findings on each example output, written once for the module."""
    return _write_and_check(tmp_path_factory)


def _native(base) -> dict[str, list[str]]:
    """Daily maximum on the native grid (g235), with as many cells as g235 registers."""
    inputs = XiosFiles(base / "outdata")
    inputs.directory.mkdir()
    inputs(
        "atmos_day_minmax_tasmax",
        {"tasmax": "K"},
        years=range(2000, 2001),
        daily=True,
        cells=G235_CELLS,
        operation="maximum",
        ranges={"tasmax": (220.0, 320.0)},
    )
    run = RunConfig(IDENTITY, model=MODEL, input_dir=inputs.directory, output_root=base / "cmor")
    path = cmorize(load_native_rule(base), run, version="v20261220")[0].path
    return findings(path, "tas")


def _write_and_check(tmp_path_factory) -> dict[str, dict[str, list[str]]]:
    out = {}
    out["tasmax"] = _native(tmp_path_factory.mktemp("tasmax"))
    for name, files in FILES.items():
        base = tmp_path_factory.mktemp(name)
        inputs = XiosFiles(base / "outdata")
        inputs.directory.mkdir()
        for stem, variables, kw in files:
            inputs(stem, variables, **kw)
        run = RunConfig(
            IDENTITY,
            model=MODEL,
            input_dir=inputs.directory,
            years=(2000, 2001),
            output_root=base / "cmor",
        )
        rule = RULES[name]
        path = cmorize(rule, run, version="v20261219")[0].path
        out[name] = findings(path, rule.contract(IDENTITY, MODEL).output_name)
    return out


@pytest.mark.parametrize("name", [*FILES, "tasmax"])
def test_only_known_findings(written, name):
    unknown = {k: v for k, v in written[name].items() if k not in KNOWN}
    assert not unknown, f"{name}: the official checker reports new problems: {unknown}"


def test_every_known_finding_still_happens(written):
    # A finding no example triggers any more is fixed: take it off the list.
    seen = {k for found in written.values() for k in found}
    assert set(KNOWN) <= seen, f"fixed, remove from KNOWN: {sorted(set(KNOWN) - seen)}"

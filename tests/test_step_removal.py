"""Leave out one step: what catches it? Measured, so the docs can't claim more than this.

Each step of each example rule is removed in turn and the rule is diagnosed, then written if
diagnose passes. The outcomes, from earliest to latest:

- ``declarations``: refused when the step list is validated, before any file is opened;
- ``input``: stopped by the checks on the opened input files, before any step runs;
- ``step``: stopped at a later step;
- ``same file``: written, identical to the full rule's file (the step did nothing for this rule).

No removal may write a different file. The counts are quoted in DESIGN.md ("Validation, before
any data is read"); when they change, update the text there with them.
"""

import dataclasses
from collections import Counter
from pathlib import Path

import pytest
import xarray as xr
from conftest import IDENTITY, MODEL, RULES, XIOS_PLEV_HPA, XiosFiles

from toypycmor.cmorize import cmorize
from toypycmor.diagnose import Status, diagnose
from toypycmor.rules import Rule, RunConfig

FILES = {
    "tas": [("atm_remapped_1m_2t_1m", {"2t": "K"}, {})],
    "rsut": [
        ("atm_remapped_1m_tisr_1m", {"tisr": "J m-2"}, {}),
        ("atm_remapped_1m_tsr_1m", {"tsr": "J m-2"}, {"seed": 2}),
    ],
    "ta": [("atm_remapped_1m_pl_t_1m_pl", {"t": "K"}, {"levels": XIOS_PLEV_HPA})],
    "tas_from_daily": [("atm_remapped_1d_2t_1d", {"2t": "K"}, {"daily": True})],
}
EXPECTED = {"declarations": 4, "input": 29, "step": 1, "same file": 3}
DESIGN = Path(__file__).parents[1] / "DESIGN.md"
VERSION = "v20261219"
PER_FILE = ("tracking_id", "creation_date", "history")


def _without(rule: Rule, i: int) -> Rule:
    kept = rule.steps[:i] + rule.steps[i + 1 :]
    return dataclasses.replace(
        rule, steps=tuple(dataclasses.replace(s, position=n + 1) for n, s in enumerate(kept))
    )


def _run(input_dir: Path, output_root: Path) -> RunConfig:
    return RunConfig(
        IDENTITY, model=MODEL, input_dir=input_dir, years=(2000, 2001), output_root=output_root
    )


def _outcome(rule: Rule, run: RunConfig, full: Path) -> str:
    stages = {s.name: s for s in diagnose(rule, run).stages}
    if stages["rule"].status == Status.FAILED:
        return "declarations"
    if stages["inputs"].status == Status.FAILED:
        return "input"
    if stages["run"].status == Status.FAILED:
        return "input" if stages["run"].findings[0].step == "input" else "step"
    written = cmorize(rule, run, version=VERSION).path
    with xr.open_dataset(written) as got, xr.open_dataset(full) as want:
        for ds in (got, want):
            for key in PER_FILE:
                ds.attrs.pop(key, None)
        return "same file" if got.identical(want) else f"a different file ({written.name})"


@pytest.fixture(scope="module")
def outcomes(tmp_path_factory) -> dict[tuple[str, str], str]:
    found = {}
    for name, files in FILES.items():
        base = tmp_path_factory.mktemp(name)
        inputs = XiosFiles(base / "outdata")
        inputs.directory.mkdir()
        for stem, variables, kw in files:
            inputs(stem, variables, **kw)

        rule = RULES[name]
        full = cmorize(rule, _run(inputs.directory, base / "full"), version=VERSION).path
        for i, step in enumerate(rule.steps):
            run = _run(inputs.directory, base / str(i))
            found[name, f"{i + 1} {step.name}"] = _outcome(_without(rule, i), run, full)
    return found


def test_no_removal_writes_a_different_file(outcomes):
    wrong = {k: v for k, v in outcomes.items() if v not in EXPECTED}
    assert not wrong, wrong


def test_the_counts_design_quotes(outcomes):
    counts = dict(Counter(outcomes.values()))
    assert counts == EXPECTED, counts
    text = " ".join(DESIGN.read_text().split())
    total = sum(EXPECTED.values())
    for outcome, n in EXPECTED.items():
        assert f"{n} of {total}" in text, f"DESIGN.md should say {n} of {total} ({outcome})"

"""Rule and run files: the AWI examples load; mistakes are reported by file, rule and field."""

from pathlib import Path

import pytest
from conftest import FRAGMENTS

from toypycmor.checks import run_checks
from toypycmor.rules import RuleError, load_rule, load_rules, load_run

EXAMPLES = Path(__file__).parents[1] / "examples" / "awiesm3"
RULES = EXAMPLES / "rules"


def test_the_awi_examples_load():
    rules = {r.name: r for r in load_rules(RULES, fragments=FRAGMENTS)}
    assert sorted(rules) == ["rsut", "ta", "tas", "tas_from_daily"]
    assert str(rules["ta"].variable.compound_name) == "atmos.ta.tavg-p19-hxy-air.mon.glb"
    assert list(rules["rsut"].inputs) == ["tisr", "tsr"]
    assert rules["tas"].inputs["2t"].units == "K"
    assert rules["tas"].grid.label == "g271"


def test_steps_keep_order_and_parameters():
    rsut = load_rule(RULES / "rsut.toml", FRAGMENTS)
    names = [s.name for s in rsut.steps]
    assert names[:2] == ["linear_combination", "awiesm3.steps:xios_time"]
    assert rsut.steps[1].is_model_step and not rsut.steps[0].is_model_step
    combo = rsut.steps[0]
    assert combo.position == 1
    assert [(t["input"], t["factor"]) for t in combo.params["terms"]] == [("tisr", 1), ("tsr", -1)]
    assert rsut.steps[2].name == "deaccumulate" and rsut.steps[2].params == {}  # period: run file
    with pytest.raises(TypeError):
        combo.params["terms"] = ()  # ty: ignore[invalid-assignment]


def test_run_file_and_contract(tas_contract, make_cmorized):
    run = load_run(EXAMPLES / "run.toml")
    assert run.identity.source_id == "AWI-ESM3-5-2-cc-LR"
    assert run.identity.mip_era == "CMIP7"
    contract = load_rule(RULES / "tas.toml", FRAGMENTS).contract(run.identity)
    assert contract.output_name == "tas"
    assert run_checks(make_cmorized(contract), contract, scope="output").ok


GOOD = """\
[rule]
name = "tas"
compound_name = "atmos.tas.tavg-h2m-hxy-u.mon.glb"

[inputs.2t]
units = "K"

[grid]
label = "gr"

[[steps]]
step = "convert_units"
"""


def write(tmp_path, text, name="rule.toml"):
    path = tmp_path / name
    path.write_text(text)
    return path


def problems(path):
    with pytest.raises(RuleError) as info:
        load_rule(path)
    return info.value.problems, str(info.value)


def test_good_minimal_rule(tmp_path):
    rule = load_rule(write(tmp_path, GOOD))
    assert rule.name == "tas" and rule.source == tmp_path / "rule.toml"


@pytest.mark.parametrize(
    "change, expected",
    [
        (('units = "K"', 'unit = "K"'), "inputs.2t.unit: unknown key; did you mean 'units'?"),
        (('units = "K"', "units = 3"), "inputs.2t.units: expected str, got int 3"),
        (('label = "gr"\n', ""), "grid.label: missing"),
        (('label = "gr"', 'label = "gr"\ntype = "unstructured"'), "grid.type: 'unstructured'"),
        (
            ("atmos.tas.tavg-h2m-hxy-u.mon.glb", "Amon.tas"),
            "rule.compound_name: 'Amon.tas' is not a CMIP7 compound name",
        ),
        (
            ("tavg-h2m-hxy-u", "tavg-h10m-hxy-u"),
            "rule.compound_name: atmos.tas.tavg-h10m-hxy-u.mon.glb: no 'tas_tavg-h10m-hxy-u'",
        ),
        (('step = "convert_units"', 'stpe = "convert_units"'), "steps[1]: no 'step' key"),
        (('step = "convert_units"', 'step = "convert units"'), "steps[1].step: 'convert units'"),
        (("[[steps]]\nstep", "[[stepz]]\nstep"), "stepz: unknown key; did you mean 'steps'?"),
        (('[inputs.2t]\nunits = "K"\n', "[inputs]\n"), "inputs: a rule needs at least one input"),
        (('units = "K"', "units = \"K\"\npattern = '[a-'"), "inputs.2t.pattern: not a valid"),
    ],
)
def test_mistakes_are_named(tmp_path, change, expected):
    old, new = change
    assert old in GOOD
    found, _ = problems(write(tmp_path, GOOD.replace(old, new)))
    assert any(p.startswith(expected) for p in found), found


def test_all_problems_at_once_with_rule_and_file(tmp_path):
    text = GOOD.replace('units = "K"', 'unit = "K"').replace('label = "gr"\n', "")
    found, message = problems(write(tmp_path, text))
    assert len(found) == 2
    assert message.startswith(f"rule 'tas' ({tmp_path / 'rule.toml'}):")


def test_invalid_toml(tmp_path):
    found, _ = problems(write(tmp_path, GOOD + "\nname = \n"))
    assert found[0].startswith("not valid TOML")


def test_duplicate_rule_names_in_a_directory(tmp_path):
    write(tmp_path, GOOD, "a.toml")
    write(tmp_path, GOOD, "b.toml")
    with pytest.raises(RuleError, match="rule 'tas' defined twice"):
        load_rules(tmp_path)


def test_bad_files_in_a_directory_are_reported_together(tmp_path):
    write(tmp_path, GOOD.replace('label = "gr"\n', ""), "a.toml")
    write(tmp_path, GOOD.replace('units = "K"', "units = 1"), "b.toml")
    with pytest.raises(RuleError) as info:
        load_rules(tmp_path)
    assert len(info.value.problems) == 2


def test_run_file_mistakes(tmp_path):
    path = write(tmp_path, '[identity]\nactivity_id = "CMIP"\nsource = "x"\n', "run.toml")
    with pytest.raises(RuleError) as info:
        load_run(path)
    found = info.value.problems
    assert "identity.institution_id: missing" in found
    assert "identity.source: unknown key; did you mean 'source_id'?" in found


def test_run_file_compute_table(tmp_path):
    base = (EXAMPLES / "run.toml").read_text().split("\n[rules]")[0]
    good = write(
        tmp_path,
        base + '\n[compute]\nmemory_budget = "8 GB"\nthreads = 4\nworkers = 8\n',
        "run.toml",
    )
    run = load_run(good)
    assert (run.memory_budget, run.threads, run.workers) == (8 * 10**9, 4, 8)
    assert load_run(write(tmp_path, base, "plain.toml")).memory_budget is None
    bad = write(
        tmp_path,
        base + '\n[compute]\nmemory_budget = "lots"\nthreads = 0\nworkers = 0\n',
        "bad.toml",
    )
    with pytest.raises(RuleError) as info:
        load_run(bad)
    assert info.value.problems == [
        "compute.memory_budget: 'lots' is not a size like '8 GB'",
        "compute.threads: must be at least 1, not 0",
        "compute.workers: must be at least 1, not 0",
    ]

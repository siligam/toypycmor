"""Run files and rule sets: the AWI examples load; mistakes are reported by file, rule and field."""

import pytest
from conftest import EXAMPLES, RULES, write_run

from toypycmor.checks import run_checks
from toypycmor.rules import RuleError, load_rule, load_rule_set, load_run, pick_rules


def test_the_awi_examples_load():
    assert sorted(RULES) == ["rsut", "ta", "tas", "tas_from_daily", "tasmax", "tasmin"]
    assert RULES["tasmax"].grid.type == "unstructured" and RULES["tas"].grid.type == "regular"
    assert str(RULES["ta"].variable.compound_name) == "atmos.ta.tavg-p19-hxy-air.mon.glb"
    assert list(RULES["rsut"].inputs) == ["tisr", "tsr"]
    assert RULES["tas"].inputs["2t"].units == "K"
    assert RULES["tas"].grid.label == "g271"  # the rule set's grid, not repeated per rule
    assert RULES["tas"].grid.description.startswith("OpenIFS TCO95")


def test_file_names_come_from_the_template_unless_the_input_says_its_own():
    assert (
        RULES["tas"].inputs["2t"].pattern
        == r"atm_remapped_1m_2t_(?P<first>\d{4})-(?P<last>\d{4})\.nc$"
    )
    assert (
        RULES["rsut"].inputs["tsr"].pattern
        == r"atm_remapped_1m_tsr_(?P<first>\d{4})-(?P<last>\d{4})\.nc$"
    )
    assert (
        RULES["ta"].inputs["t"].pattern
        == r"atm_remapped_1m_pl_t_(?P<first>\d{4})-(?P<last>\d{4})\.nc$"
    )
    assert (
        RULES["tas_from_daily"].inputs["2t"].pattern
        == r"atm_remapped_1d_2t_(?P<first>\d{4})-(?P<last>\d{4})\.nc$"
    )


def test_steps_keep_order_and_parameters():
    rsut = RULES["rsut"]
    names = [s.name for s in rsut.steps]
    assert names[:2] == ["linear_combination", "awiesm3.steps:xios_time"]
    assert rsut.steps[1].is_model_step and not rsut.steps[0].is_model_step
    combo = rsut.steps[0]
    assert combo.position == 1
    assert dict(combo.params) == {"tisr": 1, "tsr": -1}  # input: factor, in this order
    assert rsut.steps[2].name == "deaccumulate" and rsut.steps[2].params == {}  # period: run file
    with pytest.raises(TypeError):
        combo.params["tisr"] = 2  # ty: ignore[invalid-assignment]


def test_run_file_and_contract(tas_contract, make_cmorized):
    run = load_run(EXAMPLES / "run.yaml")
    assert run.identity.source_id == "AWI-ESM3-5-2-cc-LR"
    assert run.identity.mip_era == "CMIP7"
    assert run.rules.keys() == RULES.keys() and run.select == (
        "tas",
        "rsut",
        "ta",
        "tasmax",
        "tasmin",
    )
    contract = run.rules["tas"].contract(run.identity)
    assert contract.output_name == "tas"
    assert run_checks(make_cmorized(contract), contract, scope="output").ok


def test_the_rule_set_loads_by_itself_and_one_rule_by_name():
    assert load_rule_set(EXAMPLES / "rules.yaml").rules.keys() == RULES.keys()
    assert load_rule(EXAMPLES / "rules.yaml", "ta").name == "ta"
    assert load_rule(EXAMPLES / "run.yaml", "ta").name == "ta"
    with pytest.raises(RuleError, match="no rule 'tass'; did you mean 'tas'"):
        load_rule(EXAMPLES / "rules.yaml", "tass")


GOOD = """\
grid: {label: g271}
fragments:
  finish: [convert_units]
rules:
  tas:
    compound_name: atmos.tas.tavg-h2m-hxy-u.mon.glb
    inputs: {2t: K}
    steps: [convert_units]
"""


def write(tmp_path, text, name="rules.yaml"):
    path = tmp_path / name
    path.write_text(text)
    return path


def problems(path):
    with pytest.raises(RuleError) as info:
        load_rule_set(path)
    return info.value.problems, str(info.value)


def test_good_minimal_rule_set(tmp_path):
    path = write(tmp_path, GOOD)
    rule = load_rule_set(path).rules["tas"]
    assert rule.name == "tas" and rule.source == path
    assert rule.inputs["2t"].pattern is None  # no template, no pattern


def test_inputs_may_be_a_list_of_names_or_leave_the_units_open(tmp_path):
    text = GOOD.replace("inputs: {2t: K}", "inputs: [2t]")
    assert load_rule_set(write(tmp_path, text)).rules["tas"].inputs["2t"].units is None
    text = GOOD.replace("inputs: {2t: K}", "inputs: {2t: }")
    assert load_rule_set(write(tmp_path, text)).rules["tas"].inputs["2t"].units is None


def test_a_rule_may_override_the_grid(tmp_path):
    text = GOOD.replace("steps:", "grid: {label: g272}\n    steps:")
    assert load_rule_set(write(tmp_path, text)).rules["tas"].grid.label == "g272"


def test_input_pattern_template(tmp_path):
    text = "input_pattern: 'x_{variable}_\\d{4}.nc$'\n" + GOOD
    pattern = load_rule_set(write(tmp_path, text)).rules["tas"].inputs["2t"].pattern
    assert pattern == "x_2t_\\d{4}.nc$"  # {variable} replaced, the regex's own braces left alone


@pytest.mark.parametrize(
    "change, expected",
    [
        (
            ("{2t: K}", "{2t: {unit: K}}"),
            "rules.tas.inputs.2t.unit: unknown key; did you mean 'units'?",
        ),
        (("{2t: K}", "{2t: 1}"), "rules.tas.inputs.2t: expected units (text) or a mapping"),
        (
            ("{2t: K}", "{2t: {units: 1}}"),
            "rules.tas.inputs.2t.units: expected str, got int 1 (YAML",
        ),
        (("{2t: K}", "{2t: {pattern: '[a-'}}"), "rules.tas.inputs.2t: pattern is not a valid"),
        (
            ("{2t: K}", "{2t: {pattern: 'x_(?P<first>\\d{4})\\.nc$'}}"),
            "rules.tas.inputs.2t: pattern names only one of the groups first and last",
        ),
        (("{2t: K}", "{}"), "rules.tas.inputs: a rule needs at least one input"),
        (("    inputs: {2t: K}\n", ""), "rules.tas.inputs: missing"),
        (("grid: {label: g271}\n", ""), "rules.tas.grid: missing (set it on the rule"),
        (("{label: g271}", "{description: x}"), "rules.tas.grid.label: missing"),
        (
            ("{label: g271}", "{label: g271, type: curvilinear}"),
            "rules.tas.grid.type: 'curvilinear'; known: regular, unstructured",
        ),
        (
            ("atmos.tas.tavg-h2m-hxy-u.mon.glb", "Amon.tas"),
            "rules.tas.compound_name: 'Amon.tas' is not a CMIP7 compound name",
        ),
        (
            ("tavg-h2m-hxy-u", "tavg-h10m-hxy-u"),
            "rules.tas.compound_name: atmos.tas.tavg-h10m-hxy-u.mon.glb: no 'tas_tavg-h10m-hxy-u'",
        ),
        (
            ("steps: [convert_units]", "steps: [convert units]"),
            "rules.tas.steps[1]: 'convert units'",
        ),
        (
            ("steps: [convert_units]", "steps: [{convert_units: 3}]"),
            "rules.tas.steps[1].convert_units: expected a mapping",
        ),
        (
            ("steps: [convert_units]", "steps: [{a: {}, b: {}}]"),
            "rules.tas.steps[1]: expected a step name or one",
        ),
        (
            ("steps: [convert_units]", "steps: [3]"),
            "rules.tas.steps[1]: expected a step name or one",
        ),
        (("finish: [convert_units]", "finish: []"), "fragments.finish: empty"),
        (
            ("steps: [convert_units]", "stepz: [convert_units]"),
            "rules.tas.stepz: unknown key; did you mean 'steps'?",
        ),
        (("    steps:", "    stuff: 1\n    steps:"), "rules.tas.stuff: unknown key"),
        (("\nrules:", "\nrulez:"), "rulez: unknown key; did you mean 'rules'?"),
    ],
)
def test_mistakes_are_named(tmp_path, change, expected):
    old, new = change
    assert old in GOOD
    found, _ = problems(write(tmp_path, GOOD.replace(old, new)))
    assert any(p.startswith(expected) for p in found), found


@pytest.mark.parametrize("steps", ["steps: []", ""])
def test_a_rule_without_steps_loads_as_a_draft(tmp_path, steps):
    rules = load_rule_set(write(tmp_path, GOOD.replace("steps: [convert_units]", steps)))
    assert rules.rules["tas"].steps == ()


def test_the_template_needs_a_place_for_the_name(tmp_path):
    found, _ = problems(write(tmp_path, "input_pattern: 'x.nc$'\n" + GOOD))
    assert found == ["input_pattern: must contain {variable}, where each input's name goes"]


def test_all_problems_at_once_with_the_file(tmp_path):
    text = GOOD.replace("{2t: K}", "{2t: {unit: K}}").replace("{label: g271}", "{}")
    path = write(tmp_path, text)
    found, message = problems(path)
    assert len(found) == 2
    assert message.startswith(f"rule set {path}:")


def test_a_linear_combination_is_a_mapping_of_numbers(tmp_path):
    from conftest import IDENTITY, MODEL

    from toypycmor.pipeline import PipelineError, validate_rule

    def rule_with(combo):
        text = GOOD.replace("steps: [convert_units]", f"steps: [{{linear_combination: {combo}}}]")
        return load_rule_set(write(tmp_path, text)).rules["tas"]

    for combo, message in (
        ("{2t: x}", r"parameters \(linear_combination\): 2t: expected a number, got 'x'"),
        ("{2t: true}", r"parameters \(linear_combination\): 2t: expected a number, got True"),
        ("{tas: 1}", r"tas: not an input of this rule \(inputs: 2t\)"),
    ):
        rule = rule_with(combo)
        with pytest.raises(PipelineError, match=message):
            validate_rule(rule, rule.contract(IDENTITY, MODEL))


def test_a_linear_combination_given_a_list_is_refused_on_loading(tmp_path):
    text = GOOD.replace("steps: [convert_units]", "steps: [{linear_combination: [2t, -1]}]")
    found, _ = problems(write(tmp_path, text))
    assert "expected a mapping of parameters" in found[0]


def test_invalid_yaml_names_the_line(tmp_path):
    found, _ = problems(write(tmp_path, GOOD + "\nrules: [\n"))
    assert found[0].startswith("not valid YAML") and "line" in found[0]


def test_a_repeated_key_is_an_error_not_an_overwrite(tmp_path):
    text = GOOD + GOOD.split("rules:\n")[1].replace("  tas:", "rules:\n  tas:", 1)
    found, _ = problems(write(tmp_path, text))
    assert "duplicate key 'rules'" in found[0]


def test_a_missing_file(tmp_path):
    found, _ = problems(tmp_path / "nope.yaml")
    assert found[0].startswith("can't read")


def test_run_file_mistakes(tmp_path):
    path = write(tmp_path, "identity:\n  activity_id: CMIP\n  source: x\n", "run.yaml")
    with pytest.raises(RuleError) as info:
        load_run(path)
    found = info.value.problems
    assert "identity.institution_id: missing" in found
    assert "identity.source: unknown key; did you mean 'source_id'?" in found


def test_the_old_compute_table_is_refused(tmp_path):
    """compute: fed a memory estimate that is gone (no peak number, see toypycmor.memory)."""
    path = write_run(tmp_path, compute={"threads": 4})
    with pytest.raises(RuleError) as info:
        load_run(path)
    assert info.value.problems == ["compute: unknown key; did you mean 'output'?"]


def test_a_run_file_may_hold_its_rules(tmp_path):
    path = write_run(
        tmp_path, rule_set=None, grid={"label": "g271"}, rules=load_yaml_rules(tmp_path)
    )
    run = load_run(path)
    assert list(run.rules) == ["tas"] and run.rules["tas"].source == path


def load_yaml_rules(tmp_path):
    import yaml

    return yaml.safe_load(GOOD)["rules"]


def test_rules_in_the_run_file_and_in_a_file_are_two_ways_not_both(tmp_path):
    path = write_run(tmp_path, rules=load_yaml_rules(tmp_path))
    with pytest.raises(RuleError, match=r"rule_set: give either a rule set file or .*, not both"):
        load_run(path)


def test_a_missing_rule_set_file(tmp_path):
    path = write_run(tmp_path, rule_set="nope.yaml")
    with pytest.raises(RuleError, match=r"rule_set: no file .*nope.yaml"):
        load_run(path)


def test_a_mistake_in_the_rule_set_is_reported_with_its_file(tmp_path):
    rules = write(tmp_path, GOOD.replace("{2t: K}", "{2t: {unit: K}}"), "rs.yaml")
    with pytest.raises(RuleError, match=rf"run file .*:\n  rule set {rules}:"):
        load_run(write_run(tmp_path, rule_set=str(rules)))


def test_picking_rules():
    run = load_run(EXAMPLES / "run.yaml")
    assert [r.name for r in pick_rules(run)] == ["tas", "rsut", "ta", "tasmax", "tasmin"]  # select
    assert [r.name for r in pick_rules(run, ["rsut", "tas_from_daily"])] == [
        "rsut",
        "tas_from_daily",
    ]
    with pytest.raises(RuleError, match="no rule 'rsutt'; did you mean 'rsut'"):
        pick_rules(run, ["rsutt"])


def test_without_select_all_rules_run(tmp_path):
    run = load_run(write_run(tmp_path))
    assert [r.name for r in pick_rules(run)] == list(RULES)


def test_select_names_must_exist(tmp_path):
    with pytest.raises(RuleError, match="select: no rule 'tass'; did you mean 'tas'"):
        load_run(write_run(tmp_path, select=["tass"]))


def test_a_rule_grid_written_as_text_is_reported_not_a_crash(tmp_path):
    text = GOOD.replace("    inputs:", "    grid: g271\n    inputs:", 1)
    found, _ = problems(write(tmp_path, text))
    assert found == ["rules.tas.grid: expected a mapping, got str 'g271'"]


def test_time_stamps_must_be_start_middle_or_end(tmp_path):
    inputs = {"directory": "outdata", "years": [2000, 2001]}
    assert (
        load_run(write_run(tmp_path, input={**inputs, "time_stamps": "end"})).time_stamps == "end"
    )
    with pytest.raises(RuleError) as info:
        load_run(write_run(tmp_path, input={**inputs, "time_stamps": "centre"}))
    assert info.value.problems == [
        "input.time_stamps: expected one of start, middle, end, got 'centre'"
    ]


def test_the_parent_section_is_read_and_its_mistakes_named(tmp_path):
    loaded = load_run(EXAMPLES / "run.yaml").identity.parent
    assert loaded is not None
    assert (loaded.variant_label, loaded.branch_time_in_parent) == ("r1i1p1f1", 1826.0)
    identity = load_run(EXAMPLES / "run.yaml").identity
    data = {
        k: getattr(identity, k)
        for k in ("activity_id", "institution_id", "source_id", "experiment_id", "variant_label")
    }
    data["parent"] = {"variant_label": "r1i1p1f1", "branch_time_in_parent": "soon"}
    with pytest.raises(RuleError) as info:
        load_run(write_run(tmp_path, identity=data))
    assert info.value.problems == [
        "identity.parent.time_units: missing",
        "identity.parent.branch_time_in_parent: expected float, got str 'soon'",
        "identity.parent.branch_time_in_child: missing",
    ]

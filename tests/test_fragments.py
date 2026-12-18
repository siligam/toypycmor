"""Fragments: named step lists a rule includes as they are, with every mistake named."""

import pytest
from conftest import EXAMPLES, FRAGMENTS, IDENTITY, MODEL, RULES, write_run

from toypycmor.pipeline import PipelineError, validate_rule
from toypycmor.rules import RuleError, load_rule_set, load_run

FINISH = [
    "set_time_bounds",
    "set_time_midpoint",
    "set_spatial_bounds",
    "set_scalar_coordinates",
    "set_coordinate_attributes",
    "set_variable_attributes",
]


def test_the_example_rules_share_one_finish():
    assert [c.name for c in FRAGMENTS.lists["finish"]] == FINISH
    for name in ("tas", "rsut", "ta", "tas_from_daily"):
        rule = RULES[name]
        tail = rule.steps[-len(FINISH) :]
        assert [c.name for c in tail] == FINISH
        assert {c.fragment for c in tail} == {"finish"}
        assert all(c.fragment is None for c in rule.steps[: -len(FINISH)])
        assert [c.position for c in rule.steps] == list(range(1, len(rule.steps) + 1))


@pytest.mark.usefixtures("awiesm3_steps")
def test_labels_say_where_a_step_came_from():
    rule = RULES["rsut"]
    labels = [s.label for s in validate_rule(rule, rule.contract(IDENTITY, MODEL)).steps]
    assert labels[3:6] == [
        "4 convert_units",
        "5 set_time_bounds (finish)",
        "6 set_time_midpoint (finish)",
    ]


def test_the_rule_set_holds_the_fragments():
    run = load_run(EXAMPLES / "run.yaml")
    assert run.fragments is not None and run.fragments.lists == FRAGMENTS.lists
    assert load_rule_set(EXAMPLES / "rules.yaml").fragments.lists == FRAGMENTS.lists


def rules_with(tmp_path, steps, fragments="finish: [convert_units]"):
    text = f"""\
grid: {{label: g271}}
fragments:
  {fragments}
rules:
  tas:
    compound_name: atmos.tas.tavg-h2m-hxy-u.mon.glb
    inputs: {{2t: K}}
    steps: {steps}
"""
    path = tmp_path / "rules.yaml"
    path.write_text(text)
    return path


@pytest.mark.parametrize(
    ("steps", "message"),
    [
        (
            "[{use: finsh}]",
            r"rules.tas.steps\[1\].use: no fragment 'finsh'; did you mean 'finish'\?",
        ),
        (
            "[{use: finish, convert_units: {}}]",
            r"steps\[1\]: 'use' takes no other keys, got convert_units \(a fragment is used as it",
        ),
        ("[{use: 3}]", r"rules.tas.steps\[1\].use: expected a fragment name, got 3"),
    ],
)
def test_use_mistakes(tmp_path, steps, message):
    with pytest.raises(RuleError, match=message):
        load_rule_set(rules_with(tmp_path, steps))


def test_use_without_any_fragments(tmp_path):
    text = (
        rules_with(tmp_path, "[{use: finish}]")
        .read_text()
        .replace("fragments:\n  finish: [convert_units]\n", "")
    )
    path = tmp_path / "bare.yaml"
    path.write_text(text)
    with pytest.raises(RuleError, match=r"no fragment 'finish'; the rule set defines no fragments"):
        load_rule_set(path)


def test_steps_around_a_fragment_are_numbered_through(tmp_path):
    steps = "[awiesm3.steps:xios_time, {use: finish}, convert_units]"
    rule = load_rule_set(rules_with(tmp_path, steps)).rules["tas"]
    assert [(c.position, c.name, c.fragment) for c in rule.steps] == [
        (1, "awiesm3.steps:xios_time", None),
        (2, "convert_units", "finish"),
        (3, "convert_units", None),
    ]


@pytest.mark.parametrize(
    ("fragments", "message"),
    [
        ("a: [{use: b}]\n  b: [convert_units]", r"fragments.a\[1\]: a fragment can't use another"),
        ("a: convert_units", r"fragments.a: expected a list of steps, got str"),
        ("a: []", r"fragments.a: empty"),
        ("a: [{stpe: {}, other: {}}]", r"fragments.a\[1\]: expected a step name or one"),
    ],
)
def test_fragment_mistakes(tmp_path, fragments, message):
    with pytest.raises(RuleError, match=message):
        load_rule_set(rules_with(tmp_path, "[convert_units]", fragments))


def test_a_fragment_mistake_names_the_fragment(tmp_path):
    path = rules_with(tmp_path, "[{use: finish}]", "finish: [set_time_bound]")
    rule = load_rule_set(path).rules["tas"]
    with pytest.raises(PipelineError, match=r"\[1 set_time_bound \(finish\)\] step"):
        validate_rule(rule, rule.contract(IDENTITY, MODEL))


def test_a_missing_rule_set_file(tmp_path):
    with pytest.raises(RuleError, match=r"rule_set: no file .*nope.yaml"):
        load_run(write_run(tmp_path, rule_set="nope.yaml"))

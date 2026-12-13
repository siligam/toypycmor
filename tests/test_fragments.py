"""Fragments: named step lists a rule includes as they are, with every mistake named."""

import pytest
from conftest import EXAMPLES, FRAGMENTS, IDENTITY, MODEL

from toypycmor.pipeline import PipelineError, validate_rule
from toypycmor.rules import RuleError, load_fragments, load_rule, load_run

RULES = EXAMPLES / "rules"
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
        rule = load_rule(RULES / f"{name}.toml", FRAGMENTS)
        tail = rule.steps[-len(FINISH) :]
        assert [c.name for c in tail] == FINISH
        assert {c.fragment for c in tail} == {"finish"}
        assert all(c.fragment is None for c in rule.steps[: -len(FINISH)])
        assert [c.position for c in rule.steps] == list(range(1, len(rule.steps) + 1))


@pytest.mark.usefixtures("awiesm3_steps")
def test_labels_say_where_a_step_came_from():
    rule = load_rule(RULES / "rsut.toml", FRAGMENTS)
    labels = [s.label for s in validate_rule(rule, rule.contract(IDENTITY, MODEL)).steps]
    assert labels[3:6] == [
        "4 convert_units",
        "5 set_time_bounds (finish)",
        "6 set_time_midpoint (finish)",
    ]


def test_the_run_file_names_the_fragments_file():
    run = load_run(EXAMPLES / "run.toml")
    assert run.fragments is not None and run.fragments.lists == FRAGMENTS.lists


def write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text)
    return path


def rule_with(tmp_path, steps_text):
    text = (RULES / "tas.toml").read_text()
    head = text[: text.index("[[steps]]")]
    return write(tmp_path, "tas.toml", head + steps_text)


@pytest.mark.parametrize(
    ("steps", "message"),
    [
        (
            '[[steps]]\nuse = "finsh"\n',
            "steps\\[1\\].use: no fragment 'finsh' in .*; did you mean 'finish'\\?",
        ),
        (
            '[[steps]]\nuse = "finish"\nstep = "convert_units"\n',
            "steps\\[1\\]: 'use' takes no other keys, got step \\(a fragment is used as it is",
        ),
        ("[[steps]]\nuse = 3\n", "steps\\[1\\].use: expected a fragment name, got 3"),
    ],
)
def test_use_mistakes(tmp_path, steps, message):
    with pytest.raises(RuleError, match=message):
        load_rule(rule_with(tmp_path, steps), FRAGMENTS)


def test_use_without_a_fragments_file(tmp_path):
    with pytest.raises(RuleError, match=r"fragment 'finish', but no fragments file is given"):
        load_rule(rule_with(tmp_path, '[[steps]]\nuse = "finish"\n'))


def test_steps_around_a_fragment_are_numbered_through(tmp_path):
    steps = (
        '[[steps]]\nstep = "awiesm3.steps:xios_time"\n[[steps]]\nuse = "finish"\n'
        '[[steps]]\nstep = "convert_units"\n'
    )
    rule = load_rule(rule_with(tmp_path, steps), FRAGMENTS)
    assert [(c.position, c.name) for c in rule.steps][::7] == [
        (1, "awiesm3.steps:xios_time"),
        (8, "convert_units"),
    ]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (
            '[[a]]\nuse = "b"\n[[b]]\nstep = "convert_units"\n',
            r"a\[1\]: a fragment can't use another",
        ),
        ('a = "convert_units"\n', r"a: expected a list of steps \(\[\[a\]\] tables\)"),
        ("[[a]]\nstpe = 'x'\n", r"a\[1\]: no 'step' key"),
    ],
)
def test_fragment_file_mistakes(tmp_path, text, message):
    with pytest.raises(RuleError, match=message):
        load_fragments(write(tmp_path, "steps.toml", text))


def test_a_fragment_mistake_names_the_fragment(tmp_path):
    fragments = load_fragments(
        write(tmp_path, "steps.toml", '[[finish]]\nstep = "set_time_bound"\n')
    )
    rule = load_rule(rule_with(tmp_path, '[[steps]]\nuse = "finish"\n'), fragments)
    with pytest.raises(PipelineError, match=r"\[1 set_time_bound \(finish\)\] step"):
        validate_rule(rule, rule.contract(IDENTITY, MODEL))


def test_a_missing_fragments_file(tmp_path):
    text = (EXAMPLES / "run.toml").read_text().replace('"steps.toml"', '"nope.toml"')
    with pytest.raises(RuleError, match=r"rules.fragments: no file .*nope.toml"):
        load_run(write(tmp_path, "run.toml", text))

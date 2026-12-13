"""Static validation: wrong step lists are refused by name, before any data is read."""

import pytest
from conftest import EXAMPLES, IDENTITY

from toypycmor.checks import CHECKS, Status, run_checks
from toypycmor.pipeline import PipelineError, validate, validate_rule
from toypycmor.rules import StepCall, load_rule, load_rules

TAIL = [
    "set_time_bounds",
    "set_time_midpoint",
    "set_spatial_bounds",
    "set_scalar_coordinates",
    "set_coordinate_attributes",
    "set_variable_attributes",
]


def calls(*entries):
    """Step calls from names or (name, params) pairs, positions from 1."""
    out = []
    for i, entry in enumerate(entries, start=1):
        name, params = (entry, {}) if isinstance(entry, str) else entry
        out.append(StepCall(name, params, i))
    return out


TAS_STEPS = [
    "awiesm3.steps:xios_time",
    ("rename_to_output", {"input": "2t"}),
    "convert_units",
    *TAIL,
]


def findings(contract, steps):
    with pytest.raises(PipelineError) as info:
        validate(contract, calls(*steps))
    return [str(f) for f in info.value.findings]


@pytest.mark.usefixtures("awiesm3_steps")
def test_the_examples_validate():
    for rule in load_rules(EXAMPLES / "rules"):
        pipeline = validate_rule(rule, rule.contract(IDENTITY))
        assert [s.position for s in pipeline.steps] == [c.position for c in rule.steps]


@pytest.mark.usefixtures("awiesm3_steps")
def test_what_the_tas_list_assumes_of_its_input(tas_contract):
    pipeline = validate(tas_contract, calls(*TAS_STEPS))
    assert pipeline.assumed == {
        "inputs_present",
        "input_units_match",
        "units_known",
        "coordinate_values_in_range",
        "coordinates_monotonic",
        "frequency_matches",
    }
    assert pipeline.not_applicable == {"vertical_levels_correct"}
    assert "assumed of the input: coordinate_values_in_range" in str(pipeline)


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_step_before_what_it_needs(tas_contract):
    steps = TAS_STEPS.copy()
    steps.remove("set_time_midpoint")
    steps.insert(1, "set_time_midpoint")
    assert findings(tas_contract, steps) == [
        "[2 set_time_midpoint] time_bounds_present (set_time_midpoint): required, but only "
        "provided later, by step 5 set_time_bounds; move that step earlier"
    ]


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_time_mean_after_the_bounds(tas_contract):
    steps = [*TAS_STEPS[:3], *TAIL[:2], "time_mean", *TAIL[2:]]
    assert findings(tas_contract, steps) == [
        # With a time mean in the list, the frequency only holds after it.
        "[4 set_time_bounds] frequency_matches (set_time_bounds): required, but only provided "
        "later, by step 6 time_mean; move that step earlier",
        "[6 time_mean] time_bounds_present (time_mean): invalidated here and not provided again",
        "[6 time_mean] time_midpoint_correct (time_mean): invalidated here and not provided again",
    ]


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_time_mean_between_bounds_and_midpoint(tas_contract):
    steps = [*TAS_STEPS[:3], "set_time_bounds", "time_mean", *TAIL[1:]]
    assert (
        "[6 set_time_midpoint] time_bounds_present (set_time_midpoint): required, but step "
        "5 time_mean invalidated it and nothing provides it again before"
    ) in findings(tas_contract, steps)


def test_a_missing_step_leaves_a_check_unprovided_but_assumed(tas_contract):
    # Without set_variable_attributes nothing provides variable_attrs_correct: it becomes an
    # assumption about the input, which the run then refuses. Validation says so up front.
    pipeline = validate(tas_contract, calls(*TAS_STEPS[1:-1]))
    assert "variable_attrs_correct" in pipeline.assumed


def test_step_and_parameter_mistakes_all_at_once(rsut_contract):
    steps = [
        ("linear_combination", {"terms": [{"input": "tisr", "factor": "1/3600"}], "unit": "W"}),
        ("rename_to_output", {"input": "rsut"}),
        ("convert_units", {"to": "K"}),
        "set_time_bound",
        "nowhere.at_all:step",
        "toypycmor.units:same_units",
    ]
    assert findings(rsut_contract, steps) == [
        "[1 linear_combination] parameters (linear_combination): terms[1].factor: "
        "expected float, got str '1/3600'",
        "[1 linear_combination] parameters (linear_combination): units: missing",
        "[1 linear_combination] parameters (linear_combination): unit: unknown parameter; "
        "did you mean 'units'?",
        "[2 rename_to_output] parameters (rename_to_output): input: 'rsut' is not an input of "
        "this rule (inputs: tisr, tsr)",
        "[3 convert_units] parameters (convert_units): to: convert_units takes no parameters",
        "[4 set_time_bound] step (set_time_bound): no step 'set_time_bound'; "
        "did you mean 'set_time_bounds'?",
        "[5 nowhere.at_all:step] step (nowhere.at_all:step): can't import module "
        "'nowhere.at_all': No module named 'nowhere'",
        "[6 toypycmor.units:same_units] step (toypycmor.units:same_units): "
        "'toypycmor.units:same_units' is not a step (decorate it with @step)",
    ]


def test_linear_combination_checks_its_terms(rsut_contract, tas_contract):
    terms = [{"input": "tisr", "factor": 1}, {"input": "tisr", "factor": -1}]
    found = findings(rsut_contract, [("linear_combination", {"terms": terms, "units": "W m-9x"})])
    assert any("terms[2].input: 'tisr' appears twice" in f for f in found)
    assert any("units: can't parse units 'W m-9x'" in f for f in found)
    # An input without expected units: nothing would check what the factor assumes.
    contract = load_rule(EXAMPLES / "rules" / "tas.toml").contract(IDENTITY)
    unchecked = contract.inputs["2t"].__class__("2t")
    contract = contract.__class__(
        contract.variable,
        contract.identity,
        contract.inputs.__class__([unchecked]),
        contract.grid,
        contract.processing,
    )
    found = findings(
        contract, [("linear_combination", {"terms": [terms[0] | {"input": "2t"}], "units": "K"})]
    )
    assert any("'2t' has no expected units in the rule" in f for f in found)


def test_the_rule_is_named_in_the_error(tmp_path):
    text = (
        (EXAMPLES / "rules" / "ta.toml")
        .read_text()
        .replace('"set_time_bounds"', '"set_time_bound"')
    )
    path = tmp_path / "ta.toml"
    path.write_text(text)
    rule = load_rule(path)
    with pytest.raises(PipelineError, match=rf"rule 'ta' \({path}\):\n  \[4 set_time_bound\]"):
        validate_rule(rule, rule.contract(IDENTITY))


def test_empty_list(tas_contract):
    assert findings(tas_contract, []) == ["steps: no steps"]


@pytest.mark.parametrize("which", ["tas_contract", "rsut_contract", "ta_contract"])
def test_not_applicable_checks_are_na_on_data(which, request, make_cmorized):
    """``applies`` and the check itself agree: what the contract rules out is ``na``."""
    contract = request.getfixturevalue(which)
    report = run_checks(make_cmorized(contract), contract)
    for name, check in CHECKS.items():
        if not check.applies(contract):
            assert report[name].status is Status.NA, name

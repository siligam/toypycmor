"""Static validation: wrong step lists are refused by name, before any data is read."""

import pytest
from conftest import EXAMPLES, GRID, IDENTITY, MODEL, RULES

from toypycmor.checks import CHECKS, Status, run_checks
from toypycmor.contract import CompoundName, Input, InputSpec, build_contract
from toypycmor.contract.variable import VariableSpec
from toypycmor.pipeline import NO_STEPS, PipelineError, validate, validate_rule
from toypycmor.rules import StepCall, load_rule_set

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
    for rule in RULES.values():
        pipeline = validate_rule(rule, rule.contract(IDENTITY, MODEL))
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
        "time_method_matches",  # monthly XIOS means are already time means
    }
    assert pipeline.not_applicable == {"vertical_levels_correct"}
    assert "assumed of the input: coordinate_values_in_range" in str(pipeline)


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_step_before_what_it_needs(tas_contract):
    steps = TAS_STEPS.copy()
    steps.remove("set_time_midpoint")
    steps.insert(1, "set_time_midpoint")
    assert findings(tas_contract, steps) == [
        "[2 set_time_midpoint] output_present (set_time_midpoint): required, but only "
        "provided later, by step 3 rename_to_output; move that step earlier",
        "[2 set_time_midpoint] time_bounds_present (set_time_midpoint): required, but only "
        "provided later, by step 5 set_time_bounds; move that step earlier",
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
def test_a_step_after_the_describing_steps_validates_with_advice(tas_contract):
    steps = TAS_STEPS.copy()
    steps.remove("convert_units")
    steps.append("convert_units")
    pipeline = validate(tas_contract, calls(*steps))
    assert [str(f) for f in pipeline.advice] == [
        "[9 convert_units] order (convert_units): runs after the describing step "
        "3 set_time_bounds; describing steps belong at the end, after every step that changes "
        "the data or its structure: move it before 3 set_time_bounds"
    ]
    assert [s.step.name for s in pipeline.steps][-1] == "convert_units"  # never reordered
    assert "advice: [9 convert_units] order" in str(pipeline)


@pytest.mark.usefixtures("awiesm3_steps")
def test_the_written_tas_list_gets_no_advice(tas_contract):
    assert validate(tas_contract, calls(*TAS_STEPS)).advice == ()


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
        ("linear_combination", {"tisr": "1/3600", "tsr": 1}),
        ("rename_to_output", {"input": "rsut"}),
        ("convert_units", {"to": "K"}),
        "set_time_bound",
        "nowhere.at_all:step",
        "toypycmor.units:same_units",
    ]
    assert findings(rsut_contract, steps) == [
        "[1 linear_combination] parameters (linear_combination): tisr: expected a number, "
        "got '1/3600'",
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


def test_linear_combination_checks_its_terms(rsut_contract):
    found = findings(rsut_contract, [("linear_combination", {"tisr": 1, "tsw": -1})])
    assert any("tsw: not an input of this rule (inputs: tisr, tsr)" in f for f in found), found


@pytest.mark.parametrize(
    ("period", "message"),
    [
        ("1 metre", "period: '1 metre' is not a duration"),
        ("0 s", "period: '0 s' is not a positive duration"),
        ("an hour", "period: can't parse duration 'an hour'"),
        (None, "period: no accumulation period: set model.accumulation_period in the run file"),
    ],
)
def test_deaccumulate_checks_its_period(rsut_contract, period, message):
    steps = [("linear_combination", {"tisr": 1})]
    params = {} if period is None else {"period": period}
    found = findings(rsut_contract, [*steps, ("deaccumulate", params)])
    assert any(message in f for f in found), found


def test_the_rule_is_named_in_the_error(tmp_path):
    text = (
        (EXAMPLES / "rules.yaml")
        .read_text()
        .replace("- select_pressure_levels", "- select_pressure_level")
    )
    path = tmp_path / "rules.yaml"
    path.write_text(text)
    rule = load_rule_set(path).rules["ta"]
    with pytest.raises(
        PipelineError, match=rf"rule 'ta' \({path}\):\n  \[3 select_pressure_level\]"
    ):
        validate_rule(rule, rule.contract(IDENTITY, MODEL))


def test_empty_list(tas_contract):
    assert findings(tas_contract, []) == [f"steps: {NO_STEPS}"]


def test_a_draft_assumes_every_output_check_of_the_input(tas_contract):
    pipeline = validate(tas_contract, [], draft=True)
    applicable = {n for n, c in CHECKS.items() if c.scope == "output"} - pipeline.not_applicable
    assert pipeline.steps == () and applicable <= pipeline.assumed


@pytest.mark.parametrize("which", ["tas_contract", "rsut_contract", "ta_contract"])
def test_not_applicable_checks_are_na_on_data(which, request, make_cmorized):
    """``applies`` and the check itself agree: what the contract rules out is ``na``."""
    contract = request.getfixturevalue(which)
    report = run_checks(make_cmorized(contract), contract)
    for name, check in CHECKS.items():
        if not check.applies(contract):
            assert report[name].status is Status.NA, name


@pytest.mark.usefixtures("awiesm3_steps")
@pytest.mark.parametrize("frequency", ["6hr", "1hr"])
def test_a_frequency_toypycmor_cant_write_is_refused_before_the_run(frequency):
    # Valid CMIP7 compound names, but the file name needs a time range format toypycmor lacks:
    # without this, diagnose passed and cmorize failed only when writing, after the steps.
    name = CompoundName.parse(f"atmos.tas.tavg-h2m-hxy-u.{frequency}.glb")
    contract = build_contract(
        VariableSpec.from_tables(name), IDENTITY, InputSpec([Input("2t", units="K")]), GRID
    )
    assert (
        f"frequency ({name}): toypycmor writes mon, day, yr only; "
        f"this compound name asks for {frequency!r}"
    ) in findings(contract, TAS_STEPS)

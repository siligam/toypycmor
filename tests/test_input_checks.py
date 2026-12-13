from toypycmor.checks import Status, run_checks
from toypycmor.contract import Input, InputSpec, build_contract
from toypycmor.contract.contract import Contract


def inputs(ds, contract):
    return run_checks(ds, contract, scope="input")


def test_raw_xios_input_passes(tas_contract, make_xios_tas):
    report = inputs(make_xios_tas(), tas_contract)
    assert report.ok, str(report)
    assert report.passed == {"inputs_present", "input_units_match"}


def test_missing_input_is_named(rsut_contract, make_xios_tas):
    ds = make_xios_tas().rename({"2t": "tisr"})
    result = inputs(ds, rsut_contract)["inputs_present"]
    assert result.status is Status.FAIL and "missing ['tsr']" in result.message


def test_celsius_under_a_kelvin_rule_is_refused(tas_contract, make_xios_tas):
    ds = make_xios_tas()
    ds["2t"].attrs["units"] = "degC"
    result = inputs(ds, tas_contract)["input_units_match"]
    assert result.status is Status.FAIL
    assert result.message == "'2t' says units='degC', but the rule expects 'K'"


def test_same_unit_spelled_differently_passes(tas_contract, make_xios_tas):
    ds = make_xios_tas()
    ds["2t"].attrs["units"] = "kelvin"
    assert inputs(ds, tas_contract)["input_units_match"].status is Status.PASS


def test_no_units_fails_and_says_how_to_opt_in(tas_contract, make_xios):
    ds = make_xios({"2t": "K"})
    del ds["2t"].attrs["units"]
    result = inputs(ds, tas_contract)["input_units_match"]
    assert result.status is Status.FAIL
    assert result.message == (
        "'2t' has no units attribute; the rule expects 'K' "
        "(if the model writes none, add it to the model's units table)"
    )


def test_nothing_expected_is_na(tas_contract: Contract, make_xios_tas):
    contract = build_contract(
        tas_contract.variable, tas_contract.identity, InputSpec([Input("2t")]), tas_contract.grid
    )
    assert inputs(make_xios_tas(), contract)["input_units_match"].status is Status.NA

"""How values are taken over time (``cell_methods``): read from the input, kept or set by the
steps, compared with the table; the table's string is no longer written on trust."""

import dataclasses

import pytest
from conftest import GRID, IDENTITY, MODEL, RULES
from test_steps import _rsut, inputs, run

from toypycmor.checks import Status, run_checks
from toypycmor.contract import CompoundName, Input, InputSpec, build_contract
from toypycmor.contract.cell_methods import CellMethodsError, time_method, time_methods
from toypycmor.contract.variable import VariableSpec
from toypycmor.diagnose import Status as Stage
from toypycmor.diagnose import diagnose
from toypycmor.rules import RunConfig
from toypycmor.run import RunError
from toypycmor.steps import StepError, resolve_step

TASMAX = "atmos.tas.tmax-h2m-hxy-u.mon.glb"  # 'area: mean time: maximum'


@pytest.mark.parametrize(
    "text, methods, word",
    [
        ("area: time: mean", ["mean"], "mean"),
        ("area: mean time: point", ["point"], "point"),
        ("area: mean time: maximum", ["maximum"], "maximum"),
        ("area: time: mean where air", ["mean where air"], "mean"),
        ("longitude: time: mean where air", ["mean where air"], "mean"),
        ("area: mean where crops time: minimum", ["minimum"], "minimum"),
        ("time: mean (interval: 6 h)", ["mean"], "mean"),  # as XIOS writes it
        ("height: sum (through atmospheric column) area: sum time: mean", ["mean"], "mean"),
        ("area: mean", [], None),  # fixed fields: nothing over time
    ],
)
def test_the_time_part_of_cell_methods(text, methods, word):
    assert time_methods(text) == methods
    assert time_method(text) == word


def test_climatological_methods_are_refused():
    text = "area: mean time: maximum within days time: mean over days"
    assert time_methods(text) == ["maximum within days", "mean over days"]
    with pytest.raises(CellMethodsError, match="not supported"):
        time_method(text)


def _contract(compound: str, variable: str = "2t"):
    spec = VariableSpec.from_tables(CompoundName.parse(compound))
    return build_contract(spec, IDENTITY, InputSpec([Input(variable, units="K")]), GRID)


def _check(ds, contract):
    (result,) = run_checks(ds, contract, names=["time_method_matches"])
    return result


def test_xios_means_are_time_means(tas_contract, make_xios):
    assert _check(make_xios({"2t": "K"}), tas_contract).status is Status.PASS


def test_a_mean_is_not_a_maximum(make_xios):
    # AWI-ESM3's mx2t: a mean of 6-hourly maxima, not the maximum that tasmax is.
    result = _check(make_xios({"mx2t": "K"}), _contract(TASMAX, "mx2t"))
    assert result.status is Status.FAIL
    assert result.message == (
        "mx2t: cell_methods 'time: mean (interval: 6 h)' is time: mean "
        "(the table wants time: maximum, 'area: mean time: maximum')"
    )


def test_without_cell_methods_the_method_is_unknown(tas_contract, make_xios):
    ds = make_xios({"2t": "K"})
    ds["2t"].attrs = {"units": "K"}
    result = _check(ds, tas_contract)
    assert result.status is Status.FAIL
    assert "no cell_methods attribute, so how it was taken over time is unknown" in result.message
    ds["2t"].attrs["online_operation"] = "average"  # XIOS's other attribute will do
    assert _check(ds, tas_contract).status is Status.PASS


def test_fixed_fields_have_no_time_method(make_xios):
    contract = _contract("atmos.sftlf.ti-u-hxy-u.fx.glb", "lsm")  # 'area: mean'
    assert _check(make_xios({"lsm": "1"}), contract).status is Status.NA


def test_time_mean_makes_a_time_mean(tas_contract, make_xios):
    ds = make_xios({"tas": "K"}, n_time=60, daily=True).rename(time_counter="time")
    ds["tas"].attrs["cell_methods"] = "time: point"
    out = resolve_step("time_mean")(ds, tas_contract)
    assert out["tas"].attrs["cell_methods"] == "time: mean"
    assert "online_operation" not in out["tas"].attrs
    assert _check(out, tas_contract).status is Status.PASS


def test_time_mean_cant_make_a_maximum(make_xios):
    ds = make_xios({"tas": "K"}, n_time=60, daily=True).rename(time_counter="time")
    with pytest.raises(
        StepError, match="time_mean makes time means; the table wants time: maximum"
    ):
        resolve_step("time_mean")(ds, _contract(TASMAX, "tas"))


def test_time_mean_of_maxima_is_refused(tas_contract, make_xios):
    ds = make_xios({"tas": "K"}, n_time=60, daily=True).rename(time_counter="time")
    ds["tas"].attrs["cell_methods"] = "time: maximum"
    with pytest.raises(StepError, match="a mean of those isn't a plain time mean"):
        resolve_step("time_mean")(ds, tas_contract)


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_combination_keeps_the_terms_method(make_xios):
    out = run(_rsut(), inputs("rsut", make_xios))
    assert out["rsut"].attrs["cell_methods"] == "area: time: mean"  # the table's, now checked
    raw = inputs("rsut", make_xios)
    raw["tsr"].attrs["cell_methods"] = "time: point"
    with pytest.raises(RunError, match="tsr: cell_methods 'time: point' is time: point"):
        run(_rsut(), raw)  # an input assumption: both terms must be means


@pytest.mark.usefixtures("awiesm3_steps")
def test_diagnose_names_the_mismatch(xios_files):
    xios_files("atm_remapped_1m_2t_1m", {"2t": "K"})
    rule = RULES["tas"]
    tasmax = dataclasses.replace(
        rule, variable=VariableSpec.from_tables(CompoundName.parse(TASMAX))
    )
    config = RunConfig(IDENTITY, model=MODEL, input_dir=xios_files.directory, rules=RULES)
    run_stage = diagnose(tasmax, config)["run"]
    assert run_stage.status is Stage.FAILED
    assert [f.check for f in run_stage.findings] == ["time_method_matches"]
    assert "time_method_matches: provided by time_mean" in run_stage.notes

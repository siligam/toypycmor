"""Running: checks before and after every step; each kind of problem is named with its step."""

import pytest
from test_steps import inputs, pipeline

from toypycmor.pipeline import BoundStep, Pipeline
from toypycmor.run import RunError, run
from toypycmor.steps import StepError, resolve_step, step


def stopped(p, ds):
    with pytest.raises(RunError) as info:
        run(p, ds)
    return [str(f) for f in info.value.findings], info.value.record


def by_hand(contract, *steps, assumed=()):
    """A pipeline without validation, to reach problems only the run can see."""
    bound = tuple(BoundStep(s, params, i) for i, (s, params) in enumerate(steps, start=1))
    return Pipeline(contract, bound, frozenset(assumed), frozenset())


@pytest.mark.usefixtures("awiesm3_steps")
@pytest.mark.parametrize("name", ["tas", "rsut", "ta", "tas_from_daily"])
def test_the_cases_run(name, make_xios):
    p = pipeline(name)
    result = run(p, inputs(name, make_xios))
    assert result.report.ok
    assert [r.label for r in result.record] == [s.label for s in p.steps]
    assert result.dataset.cmor.check(p.contract, scope="output").ok


@pytest.mark.usefixtures("awiesm3_steps")
def test_the_record_says_what_each_step_did(make_xios):
    record = run(pipeline("tas"), inputs("tas", make_xios)).record
    assert record[0].label == "1 xios_time"
    assert record[0].now_passing == ("dimensions_correct",)
    assert record[1].now_passing == ("output_present",)
    assert str(record[2]).startswith("3 convert_units: +")


@pytest.mark.usefixtures("awiesm3_steps")
def test_celsius_input_stops_before_the_first_step(make_xios):
    ds = make_xios({"2t": "degC"})
    found, record = stopped(pipeline("tas"), ds)
    assert found == [
        "[input] input_units_match (2t): assumed of the input: "
        "'2t' says units='degC', but the rule expects 'K'"
    ]
    assert record == ()


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_forgotten_step_shows_up_as_an_assumption(make_xios, tas_contract):
    p = pipeline("tas")
    short = Pipeline(
        p.contract, p.steps[:-1], p.assumed | {"variable_attrs_correct"}, p.not_applicable
    )
    found, _ = stopped(short, inputs("tas", make_xios))
    assert found[0].startswith(
        "[input] variable_attrs_correct (tas): assumed of the input: no 'tas'"
    )


def test_a_step_that_breaks_an_undeclared_check(tas_contract, make_xios):
    @step(kind="metadata")
    def forget_lat_bounds(ds, contract):
        """Drops the latitude bounds, and doesn't say so."""
        return ds.drop_vars("lat_bnds")

    ds = make_xios({"tas": "K"}).rename(time_counter="time")
    p = by_hand(tas_contract, (resolve_step("set_spatial_bounds"), None), (forget_lat_bounds, None))
    found, record = stopped(p, ds)
    assert found == [
        "[2 forget_lat_bounds] spatial_bounds_present (lat, lon): true since step "
        "1 set_spatial_bounds; this step broke it: lat: no bounds variable named by its "
        "'bounds' attribute"
    ]
    assert [r.label for r in record] == ["1 set_spatial_bounds"]


def test_a_declared_invalidation_is_fine(tas_contract, make_cmorized):
    @step(invalidates={"spatial_bounds_present"}, kind="metadata")
    def regrid_like(ds, contract):
        """Stands in for a regrid: the old bounds no longer fit."""
        return ds.drop_vars("lat_bnds")

    p = by_hand(tas_contract, (regrid_like, None), (resolve_step("set_spatial_bounds"), None))
    result = run(p, make_cmorized(tas_contract))
    assert result.record[0].invalidated == ("spatial_bounds_present",)
    assert result.record[1].now_passing == ("spatial_bounds_present",)


def test_a_metadata_step_that_changes_data(tas_contract, make_xios):
    @step(kind="metadata")
    def sneaky(ds, contract):
        """Says metadata, changes values."""
        return ds.assign(tas=ds["tas"] * 1.0)

    found, _ = stopped(by_hand(tas_contract, (sneaky, None)), make_xios({"tas": "K"}))
    assert found == ["[1 sneaky] kind (tas): a metadata step changed the data values"]


def test_a_describe_step_that_changes_data(tas_contract, make_xios):
    @step(kind="describe")
    def sneaky(ds, contract):
        """Says describe, changes values."""
        return ds.assign(tas=ds["tas"] * 1.0)

    found, _ = stopped(by_hand(tas_contract, (sneaky, None)), make_xios({"tas": "K"}))
    assert found == ["[1 sneaky] kind (tas): a describe step changed the data values"]


def test_the_record_says_when_a_step_changed_nothing(tas_contract, make_xios):
    @step(kind="metadata")
    def idle(ds, contract):
        """Returns its input."""
        return ds

    @step(kind="metadata")
    def tidy(ds, contract):
        """Shallow copies of the dataset and its variable: new objects, nothing changed."""
        return ds.copy().assign(tas=ds["tas"].copy(deep=False))

    ds = make_xios({"tas": "K"}).rename(time_counter="time")
    p = by_hand(
        tas_contract, (idle, None), (tidy, None), (resolve_step("set_spatial_bounds"), None)
    )
    record = _record(p, ds)
    assert [r.changed_nothing for r in record] == [True, True, False]
    assert str(record[0]).startswith("1 idle: +- (changed nothing)")


def _record(p, ds):
    try:
        return run(p, ds).record
    except RunError as err:  # the end checks fail: only the record matters here
        return err.record


def test_a_step_that_doesnt_deliver(tas_contract, make_xios):
    @step(provides={"units_correct"}, kind="data")
    def no_op(ds, contract):
        """Claims to fix the units."""
        return ds

    found, _ = stopped(by_hand(tas_contract, (no_op, None)), make_xios({"tas": "degC"}))
    assert found == [
        "[1 no_op] units_correct (tas): provided by this step, but fails: "
        "units 'degC', expected 'K'"
    ]


def test_a_requirement_that_fails_on_the_real_data(tas_contract, make_xios):
    p = by_hand(tas_contract, (resolve_step("set_time_midpoint"), None))
    found, _ = stopped(p, make_xios({"tas": "K"}).rename(time_counter="time"))
    assert found == [
        "[1 set_time_midpoint] time_bounds_present (time): required: "
        "no bounds variable named by its 'bounds' attribute"
    ]


def test_a_step_error_is_named(tas_contract, make_xios):
    @step(kind="data")
    def refuses(ds, contract):
        """Always refuses."""
        raise StepError("can't do that here")

    found, _ = stopped(by_hand(tas_contract, (refuses, None)), make_xios({"tas": "K"}))
    assert found == ["[1 refuses] step (refuses): can't do that here"]


def test_the_end_needs_every_output_check(tas_contract, make_xios):
    found, _ = stopped(by_hand(tas_contract), make_xios({"tas": "K"}))
    assert all(f.startswith("[end] ") for f in found)
    assert any(f.startswith("[end] variable_attrs_correct (tas)") for f in found)
    assert any(f.startswith("[end] fill_value_set (tas)") for f in found)


@pytest.mark.usefixtures("awiesm3_steps")
def test_accessor(make_xios):
    p = pipeline("tas")
    assert make_xios({"2t": "K"}).cmor.run(p).report.ok

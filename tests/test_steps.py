"""Steps: each makes its checks true, the four cases come out compliant, inputs stay untouched."""

import copy
import dataclasses

import dask.array as da
import numpy as np
import pytest
import xarray as xr
from conftest import GRID, IDENTITY, MODEL, RULES, XIOS_PLEV_HPA, monthly_time
from test_check_cost import CountingSource

from toypycmor.checks import CHECKS, Status, run_checks
from toypycmor.contract import Input, InputSpec, ModelSetup, build_contract
from toypycmor.pipeline import Pipeline, validate, validate_rule
from toypycmor.run import RunError
from toypycmor.run import run as run_pipeline
from toypycmor.steps import StepError, resolve_step, step
from toypycmor.steps.builtin import BUILTIN, ScaleBy


def pipeline(name: str) -> Pipeline:
    rule = RULES[name]
    return validate_rule(rule, rule.contract(IDENTITY, MODEL))


def run(p: Pipeline, ds: xr.Dataset) -> xr.Dataset:
    """Run with every per-step check (``toypycmor.run``); return the dataset."""
    return run_pipeline(p, ds).dataset


def inputs(name: str, make_xios) -> xr.Dataset:
    if name == "tas":
        return make_xios({"2t": "K"})
    if name == "tas_from_daily":
        return make_xios({"2t": "K"}, n_time=366, daily=True)  # 2000 is a leap year
    if name == "rsut":
        return make_xios({"tisr": "J m-2", "tsr": "J m-2"})
    if name == "ta":
        return make_xios({"t": "K"}, levels=XIOS_PLEV_HPA)
    raise KeyError(name)


def snapshot(ds: xr.Dataset) -> tuple:
    return (
        ds.copy(deep=True),
        {n: (dict(v.attrs), dict(v.encoding)) for n, v in ds.variables.items()},
    )


CASES = ["tas", "rsut", "ta", "tas_from_daily"]


@pytest.mark.parametrize("name", CASES)
def test_the_cases_come_out_compliant_and_inputs_stay_untouched(name, make_xios):
    p = pipeline(name)
    raw = inputs(name, make_xios)
    before, meta = snapshot(raw)
    out = run(p, raw)
    report = run_checks(out, p.contract, scope="output")
    assert report.ok, str(report)
    assert not report.findings() and all(
        report[n].status is Status.NA for n in p.not_applicable if CHECKS[n].scope == "output"
    )
    xr.testing.assert_identical(raw, before)
    assert {n: (dict(v.attrs), dict(v.encoding)) for n, v in raw.variables.items()} == meta


@pytest.mark.parametrize("name", CASES)
def test_the_cases_stay_lazy(name, make_xios):
    """No step and no check reads the data; only the final compute does."""
    p = pipeline(name)
    raw = inputs(name, make_xios)
    sources = {}
    for var in list(raw.data_vars):
        sources[var] = CountingSource(raw[var].values)
        raw[var] = raw[var].copy(
            data=da.from_array(sources[var], chunks=(12, -1, -1, -1)[: raw[var].ndim])
        )
    out = run(p, raw)
    run_checks(out, p.contract)
    assert sum(s.reads for s in sources.values()) == 0
    out[p.contract.output_name].compute()
    assert all(s.reads > 0 for s in sources.values())


def test_values(make_xios):
    raw = inputs("rsut", make_xios)
    out = run(pipeline("rsut"), raw)
    expected = (raw["tisr"] - raw["tsr"]).values / 3600
    # float32 inputs around 100 J m-2: the difference loses ~1e-9 W m-2 to rounding.
    np.testing.assert_allclose(out["rsut"].values, expected, rtol=0, atol=1e-7)

    raw = inputs("ta", make_xios)
    p_ta = pipeline("ta")
    out = run(p_ta, raw)
    assert out.sizes["plev"] == 19 and out["plev"].attrs["units"] == "Pa"
    np.testing.assert_array_equal(
        out["plev"].values, p_ta.contract.variable.dimension_axes[1].requested
    )
    picked = [int(np.flatnonzero(pa / 100 == XIOS_PLEV_HPA)[0]) for pa in out["plev"].values]
    assert picked[:3] == [0, 2, 3]  # 975 hPa is not a plev19 level
    np.testing.assert_array_equal(out["ta"].values, raw["t"].values[:, picked])

    raw = inputs("tas_from_daily", make_xios)
    out = run(pipeline("tas_from_daily"), raw)
    assert out.sizes["time"] == 12
    february = raw["2t"].isel(time_counter=slice(31, 60)).mean("time_counter")
    np.testing.assert_allclose(out["tas"].isel(time=1).values, february.values, rtol=1e-6)
    assert str(out["time"].values[1])[:10] == "2000-02-15"


# --- single steps -------------------------------------------------------------------------


def _rsut(*, without: str = "", tsr_unchecked: bool = False) -> Pipeline:
    """The rsut list, optionally without one step or without the rule's units for ``tsr``."""
    rule = RULES["rsut"]
    contract = rule.contract(IDENTITY, MODEL)
    if tsr_unchecked:
        tisr, tsr = contract.inputs["tisr"], contract.inputs["tsr"]
        contract = dataclasses.replace(
            contract, inputs=InputSpec([tisr, Input(tsr.name, tsr.variable)])
        )
    return validate(contract, [c for c in rule.steps if c.name != without])


def test_a_forgotten_deaccumulation_stops_at_the_units(make_xios):
    with pytest.raises(RunError, match=r"convert_units.*can't convert 'J m-2' to 'W m-2'"):
        run(_rsut(without="deaccumulate"), inputs("rsut", make_xios))


def test_linear_combination_converts_terms_to_the_first_ones_units(make_xios):
    raw = make_xios({"tisr": "J m-2", "tsr": "kJ m-2"})
    out = run(_rsut(tsr_unchecked=True), raw)
    expected = (raw["tisr"] - 1000 * raw["tsr"]).values / 3600
    np.testing.assert_allclose(out["rsut"].values, expected, rtol=1e-6)


def test_linear_combination_refuses_terms_that_measure_different_things(make_xios):
    raw = make_xios({"tisr": "J m-2", "tsr": "K"})
    with pytest.raises(RunError, match=r"tsr: can't convert 'K' to 'J m-2'.*same thing"):
        run(_rsut(tsr_unchecked=True), raw)


def test_deaccumulate_period_from_the_run_or_the_step(make_xios):
    raw = inputs("rsut", make_xios)
    hourly = run(pipeline("rsut"), raw)["rsut"].values
    rule = RULES["rsut"]
    six_hourly = rule.contract(IDENTITY, ModelSetup(accumulation_period="6 h"))
    out = run(validate_rule(rule, six_hourly), raw)["rsut"].values
    np.testing.assert_allclose(out, hourly / 6, rtol=1e-6)
    # A step's own period wins over the run's (one rule written differently).
    steps = [
        dataclasses.replace(c, params={"period": "1 hour"}) if c.name == "deaccumulate" else c
        for c in rule.steps
    ]
    out = run(validate(six_hourly, steps), raw)["rsut"].values
    np.testing.assert_allclose(out, hourly, rtol=1e-6)


def test_convert_units_celsius(tas_contract, make_xios):
    ds = make_xios({"2t": "degC"})
    out = resolve_step("convert_units")(ds, tas_contract)
    assert out["2t"].attrs["units"] == "K"
    np.testing.assert_allclose(out["2t"].values, ds["2t"].values + 273.15, rtol=1e-6)
    assert out["2t"].encoding["coordinates"] == "time_centered"  # kept for later steps


def test_convert_units_only_respells(tas_contract, make_xios):
    ds = make_xios({"2t": "kelvin"})
    out = resolve_step("convert_units")(ds, tas_contract)
    assert out["2t"].attrs["units"] == "K"
    assert out["2t"].data is ds["2t"].data


def test_time_mean_refuses_an_incomplete_month(tas_contract, make_xios):
    ds = make_xios({"tas": "K"}, n_time=55, daily=True).rename(time_counter="time")
    with pytest.raises(
        StepError, match=r"1 of 2 periods incomplete \(first: 2000-02-01.* has 24 of 29"
    ):
        resolve_step("time_mean")(ds, tas_contract)


def test_time_mean_refuses_input_that_is_not_finer(tas_contract, make_xios):
    ds = make_xios({"tas": "K"}).rename(time_counter="time")
    with pytest.raises(StepError, match="not finer than 'mon'"):
        resolve_step("time_mean")(ds, tas_contract)


def test_time_mean_on_a_360_day_calendar(tas_contract):
    cftime = pytest.importorskip("cftime")
    days = [
        cftime.Datetime360Day(2000, 1, 1, 12) + __import__("datetime").timedelta(days=i)
        for i in range(60)
    ]
    ds = xr.Dataset({"tas": (("time",), np.arange(60.0), {"units": "K"})}, coords={"time": days})
    out = resolve_step("time_mean")(ds, tas_contract)
    np.testing.assert_allclose(out["tas"].values, [14.5, 44.5])
    out = resolve_step("set_time_bounds")(out, tas_contract)
    out = resolve_step("set_time_midpoint")(out, tas_contract)
    assert out["time"].values[1] == cftime.Datetime360Day(2000, 2, 16)
    assert run_checks(out, tas_contract, names=["time_midpoint_correct", "time_bounds_present"]).ok


def test_select_pressure_levels_names_missing_levels(ta_contract, make_xios):
    ds = make_xios({"ta": "K"}, levels=XIOS_PLEV_HPA[XIOS_PLEV_HPA != 925]).rename(
        time_counter="time", pressure_levels="plev"
    )
    with pytest.raises(StepError, match=r"1 of 19 plev19 levels missing \(92500 Pa\)"):
        resolve_step("select_pressure_levels")(ds, ta_contract)


def test_xios_time_names_the_xios_pressure_levels_plev(make_xios, ta_contract):
    """Regression: real AWI-ESM3 XIOS files call the level dimension pressure_levels (Levante,
    1850 piControl); the synthetic files used to call it plev, so the ta rule passed only here."""
    raw = make_xios({"t": "K"}, levels=XIOS_PLEV_HPA)
    out = resolve_step("awiesm3.steps:xios_time")(raw, ta_contract)
    assert "pressure_levels" not in out.dims and out.sizes["plev"] == len(XIOS_PLEV_HPA)
    assert out["plev"].attrs["units"] == "hPa"  # only renamed; select_pressure_levels converts
    with pytest.raises(StepError, match="both pressure_levels and plev"):
        resolve_step("awiesm3.steps:xios_time")(raw.assign_coords(plev=1.0), ta_contract)


def test_spatial_bounds_stay_within_the_poles(tas_contract):
    lat = np.linspace(-89.0, 89.0, 90)
    ds = xr.Dataset(coords={"lat": lat, "lon": np.arange(0.5, 360, 1.0, dtype="float32")})
    out = resolve_step("set_spatial_bounds")(ds, tas_contract)
    assert out["lat_bnds"].values.min() == -90 and out["lat_bnds"].values.max() == 90
    assert out["lon"].dtype == np.float64 and ds["lon"].dtype == np.float32


def test_float32_coordinates_give_round_bounds(tas_contract):
    """Regression: the AWI-ESM3 0.9 degree grid (float32 lon 0.45 .. 359.55, Levante esm-hist)
    gave lon bounds -2.98e-08 .. 359.99998."""
    lon = (0.45 + 0.9 * np.arange(400)).astype("float32")
    lat = np.linspace(-89.0, 89.0, 90).astype("float32")
    out = resolve_step("set_spatial_bounds")(
        xr.Dataset(coords={"lat": lat, "lon": lon}), tas_contract
    )
    assert out["lon_bnds"].values[0, 0] == 0.0 and out["lon_bnds"].values[-1, 1] == 360.0
    assert out["lon"].values[0] == 0.45  # the decimal, not 0.44999998807907104
    assert (out["lon_bnds"].values[1:, 0] == out["lon_bnds"].values[:-1, 1]).all()


# --- the registry ---------------------------------------------------------------------------


def test_builtin_steps_are_documented_and_named_after_their_function():
    for name, s in BUILTIN.items():
        assert s.name == name and s.description
        assert getattr(s.function, "__name__", None) == name


def test_step_declarations_are_checked_at_import():
    with pytest.raises(KeyError, match="no check named 'units_corect'"):
        step(provides={"units_corect"}, kind="data")(lambda ds, contract: ds)
    with pytest.raises(ValueError, match="both provide and invalidate"):
        step(provides={"units_correct"}, invalidates={"units_correct"}, kind="data")(
            lambda ds, contract: ds
        )
    with pytest.raises(ValueError, match="kind must be"):
        step(kind="maybe")(lambda ds, contract: ds)  # ty: ignore[invalid-argument-type]


def test_params_are_read_only():
    from toypycmor.steps.builtin import RenameToOutput

    with pytest.raises(AttributeError):
        RenameToOutput("2t").input = "t"  # ty: ignore[invalid-assignment]
    assert copy.copy(RenameToOutput("2t")) == RenameToOutput("2t")


def test_scale_by_takes_a_constant_with_units(tas_contract, make_xios):
    ds = make_xios({"2t": "m s-1"})
    step_ = resolve_step("scale_by")
    water = step_(ds, tas_contract, ScaleBy(multiply_by="1000 kg m-3"))
    assert water["2t"].attrs["units"] == "kg m-2 s-1"
    np.testing.assert_allclose(water["2t"].values, 1000 * ds["2t"].values, rtol=1e-6)
    geo = make_xios({"2t": "m2 s-2"})
    height = step_(geo, tas_contract, ScaleBy(divide_by="9.80665 m s-2"))
    assert height["2t"].attrs["units"] == "m"
    np.testing.assert_allclose(height["2t"].values, geo["2t"].values / 9.80665, rtol=1e-6)
    assert height["2t"].encoding["coordinates"] == "time_centered"  # kept for later steps


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({}, "give exactly one of multiply_by and divide_by"),
        ({"multiply_by": "2", "divide_by": "3"}, "give exactly one of multiply_by and divide_by"),
        ({"multiply_by": "0 kg m-3"}, "multiply_by: '0 kg m-3' must be a finite number"),
        ({"divide_by": "heavy"}, "divide_by: can't parse 'heavy'"),
    ],
)
def test_scale_by_checks_its_constant(tas_contract, params, message):
    found = ScaleBy(**params).problems(tas_contract)
    assert any(message in f for f in found), found


def test_time_mean_weights_each_month_by_its_days():
    # A yearly mean of monthly means: January counts 31 days, February 28 (29 in 2000). The
    # plain mean of the twelve values gave every month the same weight.
    contract = build_contract(
        "atmos.tas.tavg-h2m-hxy-u.yr.glb", IDENTITY, InputSpec([Input("2t", units="K")]), GRID
    )
    mid, _ = monthly_time(24, "2000-01")
    year = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    days = np.array([*year[:1], 29, *year[2:], *year])
    values = np.arange(24.0)
    values[13] = np.nan  # a missing February: left out, weights of the rest
    tas = xr.DataArray(values[:, None], dims=("time", "lat"), attrs={"units": "K"})
    ds = xr.Dataset({"tas": tas}, coords={"time": mid, "lat": [0.0]})
    out = resolve_step("time_mean")(ds, contract)
    first = np.average(values[:12], weights=days[:12])
    keep = np.arange(12, 24) != 13
    second = np.average(values[12:][keep], weights=days[12:][keep])
    np.testing.assert_allclose(out["tas"].values[:, 0], [first, second])
    assert first != values[:12].mean()

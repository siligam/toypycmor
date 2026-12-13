"""Steps: each makes its checks true, the four cases come out compliant, inputs stay untouched."""

import copy

import dask.array as da
import numpy as np
import pytest
import xarray as xr
from conftest import EXAMPLES, IDENTITY, XIOS_PLEV_HPA
from test_check_cost import CountingSource

from toypycmor.checks import CHECKS, Status, run_checks
from toypycmor.pipeline import Pipeline, validate_rule
from toypycmor.rules import load_rule
from toypycmor.steps import StepError, resolve_step, step
from toypycmor.steps.builtin import BUILTIN


def pipeline(name: str) -> Pipeline:
    rule = load_rule(EXAMPLES / "rules" / f"{name}.toml")
    return validate_rule(rule, rule.contract(IDENTITY))


def run(p: Pipeline, ds: xr.Dataset) -> xr.Dataset:
    """Run the steps; after each, what it provides must not fail (a preview of step 5)."""
    report = run_checks(ds, p.contract, names=sorted(p.assumed))
    assert report.ok, f"input:\n{report}"
    for s in p.steps:
        ds = s(ds, p.contract)
        report = run_checks(ds, p.contract, names=sorted(s.step.provides))
        assert report.ok, f"after {s.label}:\n{report}"
    return ds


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


@pytest.mark.usefixtures("awiesm3_steps")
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


@pytest.mark.usefixtures("awiesm3_steps")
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


@pytest.mark.usefixtures("awiesm3_steps")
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
        time_counter="time"
    )
    with pytest.raises(StepError, match=r"1 of 19 plev19 levels missing \(92500 Pa\)"):
        resolve_step("select_pressure_levels")(ds, ta_contract)


def test_spatial_bounds_stay_within_the_poles(tas_contract):
    lat = np.linspace(-89.0, 89.0, 90)
    ds = xr.Dataset(coords={"lat": lat, "lon": np.arange(0.5, 360, 1.0, dtype="float32")})
    out = resolve_step("set_spatial_bounds")(ds, tas_contract)
    assert out["lat_bnds"].values.min() == -90 and out["lat_bnds"].values.max() == 90
    assert out["lon"].dtype == np.float64 and ds["lon"].dtype == np.float32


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

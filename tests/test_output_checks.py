"""Output checks: compliant datasets pass, each kind of mistake fails by name."""

import numpy as np
import pytest

from toypycmor.checks import Status, run_checks


def statuses(report):
    return {r.name: r.status for r in report}


@pytest.mark.parametrize("which", ["tas_contract", "rsut_contract", "ta_contract"])
def test_compliant_datasets_pass(which, request, make_cmorized):
    contract = request.getfixturevalue(which)
    report = run_checks(make_cmorized(contract), contract, scope="output")
    assert report.ok, str(report)


def test_not_applicable_is_reported_as_na(tas_contract, ta_contract, make_cmorized):
    tas = statuses(run_checks(make_cmorized(tas_contract), tas_contract, scope="output"))
    ta = statuses(run_checks(make_cmorized(ta_contract), ta_contract, scope="output"))
    assert tas["vertical_levels_correct"] is Status.NA
    assert tas["scalar_coordinates_correct"] is Status.PASS
    assert ta["vertical_levels_correct"] is Status.PASS
    assert ta["scalar_coordinates_correct"] is Status.NA


def one(ds, contract, name):
    return run_checks(ds, contract, names=[name])[name]


# Each case: (check, change to a compliant tas dataset, text the message must contain).
def _units_degc(ds):
    ds["tas"].attrs["units"] = "degC"


def _units_kelvin(ds):
    ds["tas"].attrs["units"] = "kelvin"


def _no_cell_methods(ds):
    del ds["tas"].attrs["cell_methods"]


def _no_fill(ds):
    ds["tas"].encoding.pop("_FillValue")


def _fill_minus_999(ds):
    ds["tas"].encoding["_FillValue"] = -999.0


def _no_missing_value(ds):
    ds["tas"].encoding.pop("missing_value")


def _missing_value_differs(ds):
    ds["tas"].encoding["missing_value"] = 1e30


def _wrong_order(ds):
    ds["tas"] = ds["tas"].transpose("lat", "time", "lon")


def _lat_units(ds):
    ds["lat"].attrs["units"] = "degrees"


def _height_10m(ds):
    ds.coords["height"] = ds["height"].copy(data=10.0)


def _lat_out_of_range(ds):
    ds.coords["lat"] = ds["lat"].copy(data=ds["lat"].values * 2)


def _lon_reversed(ds):
    ds.coords["lon"] = ds["lon"].copy(data=ds["lon"].values[::-1].copy())


def _no_time_bounds(ds):
    del ds["time"].attrs["bounds"]


def _time_at_start(ds):
    ds.coords["time"] = ds["time"].copy(data=ds["time_bnds"].values[:, 0].copy())


def _lat_float32(ds):
    ds.coords["lat"] = ds["lat"].astype("float32")


def _bounds_three_columns(ds):
    ds["lat_bnds"] = (("lat", "vertex"), np.zeros((ds.sizes["lat"], 3)))


def _bounds_swapped(ds):
    ds["lat_bnds"] = ds["lat_bnds"].copy(data=ds["lat_bnds"].values[::-1].copy())


def _stale_coordinates(ds):
    ds["tas"].attrs["coordinates"] = "height2m"


CASES = [
    ("units_correct", _units_degc, "'degC', expected 'K'"),
    ("units_correct", _units_kelvin, "should be spelled 'K'"),
    ("variable_attrs_correct", _no_cell_methods, "cell_methods missing"),
    ("fill_value_set", _no_fill, "no _FillValue"),
    ("fill_value_set", _fill_minus_999, "_FillValue -999.0, expected 1e+20"),
    ("fill_value_set", _no_missing_value, "no missing_value (expected 1e+20)"),
    ("fill_value_set", _missing_value_differs, "missing_value 1e+30, expected 1e+20"),
    ("dimensions_correct", _wrong_order, "expected ('time', 'lat', 'lon')"),
    ("coordinate_attrs_correct", _lat_units, "lat: units='degrees'"),
    ("scalar_coordinates_correct", _height_10m, "value 10, expected 2"),
    ("coordinate_values_in_range", _lat_out_of_range, "lat: 4 values outside [-90, 90]"),
    ("coordinates_monotonic", _lon_reversed, "lon: not strictly increasing"),
    ("time_bounds_present", _no_time_bounds, "no bounds variable"),
    ("time_midpoint_correct", _time_at_start, "24 of 24 not at the midpoint"),
    ("spatial_bounds_present", _lat_float32, "lat: dtype float32"),
    ("bounds_shape_valid", _bounds_three_columns, "lat_bnds: shape (8, 3)"),
    ("bounds_values_consistent", _bounds_swapped, "lat: 8 values outside their bounds"),
    ("coordinates_attr_consistent", _stale_coordinates, "missing ['height2m']"),
]


@pytest.mark.parametrize(
    "name, change, message", CASES, ids=[f"{c[0]}-{c[1].__name__}" for c in CASES]
)
def test_each_mistake_fails_by_name(name, change, message, tas_contract, make_cmorized):
    ds = make_cmorized(tas_contract)
    assert one(ds, tas_contract, name).status is Status.PASS
    change(ds)
    result = one(ds, tas_contract, name)
    assert result.status is Status.FAIL
    assert message in result.message


def test_a_missing_month_fails_the_frequency_check(tas_contract, make_cmorized):
    ds = make_cmorized(tas_contract)
    gap = ds.isel(time=np.r_[0:5, 6 : ds.sizes["time"]])
    result = one(gap, tas_contract, "frequency_matches")
    assert result.status is Status.FAIL and "missing_steps" in result.message


def test_daily_data_under_a_monthly_rule(tas_contract, make_cmorized):
    ds = make_cmorized(tas_contract)
    days = np.arange("2000-01-01", "2000-01-25", dtype="datetime64[D]").astype("datetime64[ns]")
    ds = ds.assign_coords(time=("time", days, ds["time"].attrs))
    result = one(ds, tas_contract, "frequency_matches")
    assert result.status is Status.FAIL and "expected about 30.4375 (mon)" in result.message


def test_variable_attrs_need_the_output_name(tas_contract, make_cmorized):
    ds = make_cmorized(tas_contract).rename({"tas": "2t"})
    result = one(ds, tas_contract, "variable_attrs_correct")
    assert result.status is Status.FAIL and "no 'tas'" in result.message


class TestRoles:
    """Before the rename, checks find the output role through the contract."""

    def test_raw_xios_input(self, tas_contract, make_xios_tas):
        report = run_checks(make_xios_tas(), tas_contract, scope="output")
        s = statuses(report)
        assert s["output_present"] is Status.FAIL
        assert s["units_known"] is Status.PASS and report["units_known"].subject == "2t"
        assert s["units_correct"] is Status.PASS
        assert s["frequency_matches"] is Status.PASS
        assert report["frequency_matches"].subject == "time_counter"
        assert "('time_counter', 'lat', 'lon')" in report["dimensions_correct"].message
        assert "no bounds variable" in report["time_bounds_present"].message

    def test_multi_input_rule_has_no_output_before_combining(self, rsut_contract, make_cmorized):
        ds = make_cmorized(rsut_contract).rename({"rsut": "tisr"})
        ds["tsr"] = ds["tisr"]
        result = one(ds, rsut_contract, "units_known")
        assert result.status is Status.FAIL and result.message == "no output variable yet"


def test_time_checks_on_a_360_day_calendar(tas_contract, make_cmorized):
    cftime = pytest.importorskip("cftime")
    ds = make_cmorized(tas_contract)
    edges = [cftime.Datetime360Day(2000 + m // 12, m % 12 + 1, 1) for m in range(25)]
    bounds = np.array([edges[:-1], edges[1:]], dtype=object).T
    mid = np.array([s + (e - s) / 2 for s, e in bounds], dtype=object)
    ds = ds.assign_coords(time=("time", mid, ds["time"].attrs))
    ds["time_bnds"] = (("time", "bnds"), bounds)
    report = run_checks(
        ds,
        tas_contract,
        names=["time_midpoint_correct", "frequency_matches", "coordinates_monotonic"],
    )
    assert report.ok, str(report)
    ds = ds.assign_coords(time=("time", bounds[:, 0], ds["time"].attrs))
    assert run_checks(ds, tas_contract, names=["time_midpoint_correct"]).failed

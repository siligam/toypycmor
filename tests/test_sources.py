"""The input edge: files by pattern, lazy, merged exactly, gaps refused by name."""

import dataclasses

import numpy as np
import pytest
import xarray as xr

from toypycmor.checks import Status, run_checks
from toypycmor.memory import chunk_hints
from toypycmor.sources import (
    InputError,
    bounds_frequency,
    find_files,
    gaps_and_duplicates,
    input_frequency,
    open_input,
    open_inputs,
    period_chunks,
)

TAS_STEM = "atm_remapped_1m_2t"
RSUT_STEMS = ("atm_remapped_1m_tisr", "atm_remapped_1m_tsr")


def tas_contract_from_rule():
    from conftest import IDENTITY, MODEL, RULES

    return RULES["tas"].contract(IDENTITY, MODEL)


def rsut_contract_from_rule():
    from conftest import IDENTITY, MODEL, RULES

    return RULES["rsut"].contract(IDENTITY, MODEL)


def test_opens_lazily_and_keeps_only_the_variable(xios_files):
    xios_files(TAS_STEM, {"2t": "K"})
    xios_files("atm_remapped_1m_msl", {"msl": "Pa"})  # another variable, not matched
    ds = open_inputs(tas_contract_from_rule(), xios_files.directory)
    assert list(ds.data_vars) == ["2t"]
    assert ds["2t"].chunks is not None and ds["2t"].chunks[0] == (12, 12)  # one chunk per file
    assert ds.sizes["time_counter"] == 24
    assert ds["time_counter"].encoding["calendar"] == "gregorian"
    assert [p.rsplit("/", 1)[1] for p in ds.encoding["source_files"]["2t"]] == [
        f"{TAS_STEM}_2000-2000.nc",
        f"{TAS_STEM}_2001-2001.nc",
    ]


def daily_tas_contract_from_rule():
    from conftest import IDENTITY, MODEL, RULES

    rule = RULES["tas_from_daily"]
    return rule.contract(IDENTITY, MODEL)


def test_input_finer_than_the_output_is_chunked_by_output_period(xios_files):
    # Daily files for a monthly mean: one chunk per month, cut before anything is read, so a
    # monthly output chunk depends on one month of the file, not on the whole year.
    xios_files("atm_remapped_1d_2t", {"2t": "K"}, daily=True)
    ds = open_inputs(daily_tas_contract_from_rule(), xios_files.directory)
    assert ds["2t"].chunks is not None
    time = ds["2t"].chunks[0]
    assert time[:3] == (31, 29, 31) and len(time) == 24 and sum(time) == 731
    monthly = ds.resample(time_counter="MS").mean()
    found = chunk_hints(ds, monthly, "2t")
    assert found is not None and (found.inputs_per_chunk, found.fan_out) == (1, 1)
    assert found.warnings == ()
    assert period_chunks(ds["time_counter"].values[:60], "mon") == (31, 29)


def test_input_as_coarse_as_the_output_keeps_one_chunk_per_file(xios_files):
    xios_files("atm_remapped_1d_2t", {"2t": "K"}, daily=True)
    contract = daily_tas_contract_from_rule()
    spec = next(iter(contract.inputs.values()))
    for period in ("day", None):  # daily output, or no output frequency given
        ds = open_input(xios_files.directory, spec, period=period)
        assert ds["2t"].chunks is not None and ds["2t"].chunks[0] == (366, 365)


def test_years_select_and_must_exist(xios_files):
    xios_files(TAS_STEM, {"2t": "K"}, years=range(2000, 2003))
    ds = open_inputs(tas_contract_from_rule(), xios_files.directory, years=(2001, 2001))
    assert ds.sizes["time_counter"] == 12
    with pytest.raises(InputError, match=r"missing 2003-01\.\.2004-12"):
        open_inputs(tas_contract_from_rule(), xios_files.directory, years=(2001, 2004))


def test_files_outside_the_years_are_not_opened(xios_files):
    # The rule's pattern names the years (groups first and last): an unreadable file of another
    # year is never opened when the years exclude it, and is when no years are given.
    xios_files(TAS_STEM, {"2t": "K"}, years=range(2000, 2003))
    (xios_files.directory / f"{TAS_STEM}_1999-1999.nc").write_text("not netCDF")
    ds = open_inputs(tas_contract_from_rule(), xios_files.directory, years=(2001, 2002))
    assert [p.rsplit("_", 1)[1] for p in ds.encoding["source_files"]["2t"]] == [
        "2001-2001.nc",
        "2002-2002.nc",
    ]
    with pytest.raises(ValueError, match="did not find a match"):  # the 1999 file, opened
        open_inputs(tas_contract_from_rule(), xios_files.directory)


def test_no_file_for_the_years(xios_files):
    xios_files(TAS_STEM, {"2t": "K"}, years=range(2000, 2002))
    with pytest.raises(InputError, match=r"no file in .* holds 2005-2006 \(by the years"):
        open_inputs(tas_contract_from_rule(), xios_files.directory, years=(2005, 2006))


def test_files_named_a_year_late_are_refused(xios_files):
    # Files named by the restart date (the 2000 data in "..._2001-2001.nc"): the years in the
    # names pick the wrong files, and the gap check names the months they lack.
    xios_files(TAS_STEM, {"2t": "K"}, years=range(2000, 2003))
    for year in (2002, 2001, 2000):
        old = xios_files.directory / f"{TAS_STEM}_{year}-{year}.nc"
        old.rename(old.with_name(f"{TAS_STEM}_{year + 1}-{year + 1}.nc"))
    with pytest.raises(InputError, match=r"input '2t': missing 2002-01\.\.2002-12$"):
        open_inputs(tas_contract_from_rule(), xios_files.directory, years=(2001, 2002))


def test_the_year_groups_must_hold_years(tmp_path):
    from toypycmor.contract import Input

    (tmp_path / "x_ab-cd.nc").write_text("")
    spec = Input("2t", pattern=r"x_(?P<first>\w+)-(?P<last>\w+)\.nc$")
    with pytest.raises(InputError, match="must be years, got 'ab' and 'cd'"):
        find_files(tmp_path, spec, (2000, 2001))


def test_only_files_whose_names_match_are_looked_at(tmp_path, monkeypatch):
    # A model output directory holds tens of thousands of files; a stat() on each of them
    # took minutes on Levante's Lustre. Only names that match get one.
    from pathlib import Path

    from toypycmor.contract import Input

    for name in ("x_2000-2000.nc", "other_2000-2000.nc", "more_2000-2000.nc"):
        (tmp_path / name).write_text("")
    looked_at = []
    is_file = Path.is_file
    monkeypatch.setattr(Path, "is_file", lambda self: looked_at.append(self.name) or is_file(self))
    files = find_files(tmp_path, Input("2t", pattern=r"x_\d{4}-\d{4}\.nc$"))
    assert [f.name for f in files] == looked_at == ["x_2000-2000.nc"]


def test_missing_months_are_named_as_ranges(xios_files):
    xios_files(TAS_STEM, {"2t": "K"}, drop=("2000-03", "2000-04", "2000-05", "2001-11"))
    with pytest.raises(InputError, match=r"input '2t': missing 2000-03\.\.2000-05, 2001-11$"):
        open_inputs(tas_contract_from_rule(), xios_files.directory)


def test_a_missing_year_file(xios_files):
    xios_files(TAS_STEM, {"2t": "K"}, years=range(2000, 2003))
    (xios_files.directory / f"{TAS_STEM}_2001-2001.nc").unlink()
    with pytest.raises(InputError, match=r"missing 2001-01\.\.2001-12"):
        open_inputs(tas_contract_from_rule(), xios_files.directory)


def test_no_files_or_wrong_variable(xios_files):
    with pytest.raises(InputError, match=r"input '2t': no file in .* matches"):
        open_inputs(tas_contract_from_rule(), xios_files.directory)
    xios_files(TAS_STEM, {"t2m": "K"})
    with pytest.raises(InputError, match=r"no variable '2t' in .*\(has: t2m"):
        open_inputs(tas_contract_from_rule(), xios_files.directory)


def test_named_inputs_merge_exactly(xios_files):
    xios_files(RSUT_STEMS[0], {"tisr": "J m-2"})
    xios_files(RSUT_STEMS[1], {"tsr": "J m-2"})
    ds = open_inputs(rsut_contract_from_rule(), xios_files.directory)
    assert sorted(map(str, ds.data_vars)) == ["tisr", "tsr"]
    assert ds["tisr"].attrs["units"] == ds["tsr"].attrs["units"] == "J m-2"
    assert ds.attrs == {}


def test_inputs_that_dont_line_up_are_refused(xios_files):
    xios_files(RSUT_STEMS[0], {"tisr": "J m-2"}, years=range(2000, 2003))
    xios_files(RSUT_STEMS[1], {"tsr": "J m-2"}, years=range(2000, 2002))
    with pytest.raises(InputError, match="inputs tisr, tsr don't share their coordinates"):
        open_inputs(rsut_contract_from_rule(), xios_files.directory)
    # With years, both are cut to the same span and fit.
    ds = open_inputs(rsut_contract_from_rule(), xios_files.directory, years=(2000, 2001))
    assert ds.sizes["time_counter"] == 24


class TestGaps:
    def months(self, *dates):
        return np.array(dates, dtype="datetime64[ns]")

    def test_monthly(self):
        t = self.months("2000-01-16", "2000-02-15", "2000-05-16", "2000-06-16", "2000-08-16")
        assert gaps_and_duplicates(t, "mon") == (["2000-03..2000-04", "2000-07"], [])

    def test_over_whole_years(self):
        t = self.months("2000-02-15", "2000-03-16")
        missing, _ = gaps_and_duplicates(t, "mon", (2000, 2000))
        assert missing == ["2000-01", "2000-04..2000-12"]

    def test_duplicates(self):
        t = self.months("2000-01-16", "2000-01-20", "2000-02-15")
        assert gaps_and_duplicates(t, "mon") == ([], ["2000-01"])

    def test_daily_in_a_360_day_calendar(self):
        cftime = pytest.importorskip("cftime")
        days = [cftime.Datetime360Day(2000, 2, d, 12) for d in range(1, 31) if d != 30]
        days.append(cftime.Datetime360Day(2000, 3, 1, 12))
        missing, _ = gaps_and_duplicates(np.array(days), "day")
        assert missing == ["2000-02-30"]  # day 30 exists in this calendar

    def test_whole_years_of_days(self):
        t = xr.date_range("2001-01-01T12", periods=365, freq="D").values
        assert gaps_and_duplicates(t, "day", (2001, 2001)) == ([], [])
        missing, _ = gaps_and_duplicates(t[:-1], "day", (2001, 2001))
        assert missing == ["2001-12-31"]


UNITS = "awiesm3.units:XIOS"


def test_the_model_units_table_fills_missing_units(xios_files):
    xios_files(RSUT_STEMS[0], {"tisr": None})
    xios_files(RSUT_STEMS[1], {"tsr": "J m-2"})
    contract = rsut_contract_from_rule()
    strict = run_checks(open_inputs(contract, xios_files.directory), contract, scope="input")
    assert strict["input_units_match"].message == (
        "'tisr' has no units attribute; the rule expects 'J m-2' "
        "(if the model writes none, add it to the model's units table)"
    )
    ds = open_inputs(contract, xios_files.directory, units_table=UNITS)
    assert ds["tisr"].attrs["units"] == "J m-2"
    assert ds.encoding["units_assumed"] == {"tisr": UNITS}
    result = run_checks(ds, contract, scope="input")["input_units_match"]
    assert result.status is Status.PASS
    assert result.message == f"'tisr' had no units; 'J m-2' from {UNITS}"


def test_the_units_table_never_overwrites(xios_files):
    xios_files(TAS_STEM, {"2t": "degC"})
    ds = open_inputs(tas_contract_from_rule(), xios_files.directory, units_table=UNITS)
    assert ds["2t"].attrs["units"] == "degC" and ds.encoding["units_assumed"] == {}


@pytest.mark.parametrize(
    ("ref", "message"),
    [
        ("nowhere:XIOS", "can't import 'nowhere'"),
        ("awiesm3.units:NOPE", "'NOPE' is not a mapping"),
        ("awiesm3.steps:xios_time", "'xios_time' is not a mapping"),
    ],
)
def test_bad_units_tables(xios_files, ref, message):
    xios_files(TAS_STEM, {"2t": "K"})
    with pytest.raises(InputError, match=message):
        open_inputs(tas_contract_from_rule(), xios_files.directory, units_table=ref)


class TestInputFrequency:
    """The period of an input: the output's, or finer when the steps are clearly closer."""

    def test_the_output_period_when_the_steps_fit_it(self):
        months = xr.date_range("2000-01-16", periods=24, freq="MS").values
        assert input_frequency(months, "mon") == "mon"

    def test_gaps_never_make_it_coarser(self):
        # Every other month missing: 61 days apart, still monthly, so the gaps are found.
        months = xr.date_range("2000-01-16", periods=24, freq="MS").values[::2]
        assert input_frequency(months, "mon") == "mon"

    def test_finer_input(self):
        days = xr.date_range("2000-01-01T12", periods=60, freq="D").values
        assert input_frequency(days, "mon") == "day"
        six_hours = xr.date_range("2000-01-01", periods=40, freq="6h").values
        assert input_frequency(six_hours, "day") == "6hr"

    def test_one_step_is_the_output_period(self):
        assert input_frequency(np.array(["2000-01-16"], dtype="datetime64[ns]"), "mon") == "mon"

    def test_closer_than_an_hour_or_an_unknown_period(self):
        half_hours = xr.date_range("2000-01-01", periods=48, freq="30min").values
        assert input_frequency(half_hours, "day") is None
        assert input_frequency(half_hours, "dec") is None


def one_step_files(directory, stamps):
    for i, stamp in enumerate(stamps):
        t = np.array([stamp], dtype="datetime64[ns]")
        ds = xr.Dataset(
            {"2t": (("time_counter", "lat"), np.ones((1, 2), "f4"), {"units": "K"})},
            coords={"time_counter": t, "lat": [0.0, 1.0]},
        )
        ds.to_netcdf(directory / f"part_{i:03d}.nc")


GAPS = [
    # every other month missing: was read as quarterly and passed
    ([f"2000-{m:02d}-16" for m in range(1, 13, 2)], None, "missing 2000-02, 2000-04"),
    # January and June: was read as every two quarters and passed
    (["2000-01-16", "2000-06-16"], (2000, 2000), "missing 2000-02..2000-05, 2000-07..2000-12"),
    # one step for two years asked: wasn't checked at all
    (["2000-01-16"], (2000, 2001), "missing 2000-02..2001-12"),
]


@pytest.mark.parametrize(("stamps", "years", "message"), GAPS)
def test_monthly_gaps_that_used_to_pass(tmp_path, stamps, years, message):
    from toypycmor.contract import Input

    one_step_files(tmp_path, stamps)
    with pytest.raises(InputError, match=message):
        open_input(tmp_path, Input("2t", pattern=r"part_\d+\.nc$"), years=years, period="mon")


def test_a_missing_six_hourly_step(tmp_path):
    from toypycmor.contract import Input

    t = xr.date_range("2000-01-01", periods=40, freq="6h").values
    ds = xr.Dataset(
        {"2t": (("time_counter", "lat"), np.ones((39, 2), "f4"), {"units": "K"})},
        coords={"time_counter": np.delete(t, 10), "lat": [0.0, 1.0]},
    )
    ds.to_netcdf(tmp_path / "part_000.nc")
    with pytest.raises(InputError, match="missing 2000-01-03T12"):
        open_input(
            tmp_path, Input("2t", pattern=r"part_\d+\.nc$"), period="day", time_stamps="start"
        )


def months(*pairs):
    """Monthly time bounds from (start, end) month strings: ("2000-01", "2000-02")."""
    return np.array([[f"{a}-01", f"{b}-01"] for a, b in pairs], dtype="datetime64[ns]")


class TestBoundsFrequency:
    """With time bounds, the input's period comes from its cells."""

    def test_whole_calendar_periods(self):
        cells = months(("2000-01", "2000-02"), ("2000-02", "2000-03"))
        values = np.array(["2000-01-16", "2000-02-15"], dtype="datetime64[ns]")
        assert bounds_frequency(values, cells, "mon") == "mon"
        days = xr.date_range("2000-01-01", periods=3, freq="D").values
        day_cells = np.stack([days, days + np.timedelta64(1, "D")], axis=1)
        assert bounds_frequency(days + np.timedelta64(12, "h"), day_cells, "mon") == "day"

    def test_a_time_value_at_the_end_of_its_cell(self):
        cells = months(("2000-01", "2000-02"))
        assert bounds_frequency(cells[:, 1], cells, "mon") == "mon"

    def test_coarser_than_the_output_is_named(self):
        cells = np.array([["2000-01-01", "2001-01-01"]], dtype="datetime64[ns]")
        values = np.array(["2000-07-01"], dtype="datetime64[ns]")
        message = (
            r"2000-01-01\.\.2001-01-01 are not one whole mon, day, 6hr, 3hr or 1hr"
            r" \(the output is mon\)"
        )
        with pytest.raises(ValueError, match=message):
            bounds_frequency(values, cells, "mon")

    def test_one_cell_wider_than_the_others(self):
        cells = months(("2000-01", "2000-02"), ("2000-02", "2000-04"))
        values = np.array(["2000-01-16", "2000-03-01"], dtype="datetime64[ns]")
        with pytest.raises(ValueError, match=r"2000-02-01\.\.2000-04-01 are not one whole mon, as"):
            bounds_frequency(values, cells, "mon")

    def test_cells_off_the_calendar(self):
        cells = np.array([["2000-01-15", "2000-02-15"]], dtype="datetime64[ns]")
        values = np.array(["2000-01-30"], dtype="datetime64[ns]")
        with pytest.raises(ValueError, match="not one whole mon, day"):
            bounds_frequency(values, cells, "mon")

    def test_a_time_value_outside_its_cell(self):
        cells = months(("2000-01", "2000-02"))
        values = np.array(["2000-02-16"], dtype="datetime64[ns]")
        with pytest.raises(
            ValueError, match=r"time 2000-02-16 is outside its bounds 2000-01-01\.\.2000-02-01"
        ):
            bounds_frequency(values, cells, "mon")

    def test_a_360_day_calendar(self):
        import cftime

        def d(*ymd):
            return cftime.Datetime360Day(*ymd)

        cells = np.array([[d(2000, 2, 1), d(2000, 3, 1)]], dtype=object)
        assert bounds_frequency(np.array([d(2000, 2, 16)]), cells, "mon") == "mon"


def files_with_bounds(directory, stamps, cells, bounds_name="time_counter_bounds"):
    """One file per step, with ``time_counter`` naming ``bounds_name`` as its bounds."""
    for i, (stamp, cell) in enumerate(zip(stamps, cells, strict=True)):
        ds = xr.Dataset(
            {"2t": (("time_counter", "lat"), np.ones((1, 2), "f4"), {"units": "K"})},
            coords={"time_counter": np.array([stamp], dtype="datetime64[ns]"), "lat": [0.0, 1.0]},
        )
        if cell is not None:
            ds["time_counter_bounds"] = (("time_counter", "axis_nbounds"), cell[None, :])
        ds["time_counter"].attrs["bounds"] = bounds_name
        ds["time_counter"].encoding["units"] = "days since 2000-01-01"
        ds.to_netcdf(directory / f"part_{i:03d}.nc")


def open_parts(directory, **kw):
    from toypycmor.contract import Input

    return open_input(directory, Input("2t", pattern=r"part_\d+\.nc$"), period="mon", **kw)


def test_end_of_month_stamps_with_bounds_are_not_a_gap(tmp_path):
    # Without bounds these read as 2000-02 and 2000-03 and gave "missing 2000-01".
    cells = months(("2000-01", "2000-02"), ("2000-02", "2000-03"))
    files_with_bounds(tmp_path, cells[:, 1], cells)
    ds = open_parts(tmp_path)
    assert list(ds.data_vars) == ["2t"]  # the bounds were for the check only
    assert ds.encoding["input_frequency"] == "mon"
    assert ds.encoding["input_frequency_from"] == "time_counter_bounds"


def test_every_other_month_with_bounds(tmp_path):
    cells = months(("2000-01", "2000-02"), ("2000-03", "2000-04"), ("2000-05", "2000-06"))
    files_with_bounds(tmp_path, cells[:, 0] + np.timedelta64(15, "D"), cells)
    with pytest.raises(InputError, match=r"missing 2000-02, 2000-04$"):
        open_parts(tmp_path)


def test_yearly_input_for_a_monthly_output_is_named(tmp_path):
    cells = np.array([["2000-01-01", "2001-01-01"], ["2001-01-01", "2002-01-01"]], "datetime64[ns]")
    files_with_bounds(tmp_path, cells[:, 0] + np.timedelta64(182, "D"), cells)
    with pytest.raises(
        InputError, match=r"input '2t': time bounds 2000-01-01\.\.2001-01-01 are not one whole mon"
    ):
        open_parts(tmp_path)


def test_bounds_named_but_not_in_the_files(tmp_path):
    files_with_bounds(tmp_path, np.array(["2000-01-16"], "datetime64[ns]"), [None], "tb")
    with pytest.raises(InputError, match=r"time_counter names bounds 'tb', not in part_000\.nc"):
        open_parts(tmp_path)


def test_years_select_by_the_cell(tmp_path):
    # End-of-month stamps: December 2000's is 2001-01-01, still selected for 2000.
    pairs = [(f"2000-{m:02d}", f"2000-{m + 1:02d}") for m in range(1, 12)]
    cells = months(*pairs, ("2000-12", "2001-01"), ("2001-01", "2001-02"))
    files_with_bounds(tmp_path, cells[:, 1], cells)
    ds = open_parts(tmp_path, years=(2000, 2000))
    assert ds.sizes["time_counter"] == 12


# Input without time bounds: a stamp on a period boundary is the start of one period or the
# end of the one before, and only the run file can say which.
MONTH_STARTS = [f"{y}-{m:02d}-01" for y in (2000, 2001) for m in range(1, 13)]
MONTH_ENDS = [*MONTH_STARTS[1:], "2002-01-01"]


def _open_stamped(tmp_path, stamps, time_stamps, years=(2000, 2001)):
    from toypycmor.contract import Input

    one_step_files(tmp_path, stamps)
    spec = Input("2t", pattern=r"part_\d+\.nc$")
    return open_input(tmp_path, spec, years=years, period="mon", time_stamps=time_stamps)


def test_stamps_on_period_boundaries_need_the_run_file_to_say_which_end(tmp_path):
    with pytest.raises(
        InputError, match=r"time 2000-01-01 is on a mon boundary .* set input\.time_stamps"
    ):
        _open_stamped(tmp_path, MONTH_STARTS, None)


@pytest.mark.parametrize(("stamps", "time_stamps"), [(MONTH_STARTS, "start"), (MONTH_ENDS, "end")])
def test_start_and_end_stamps_are_moved_into_their_month(tmp_path, stamps, time_stamps):
    # The end stamp of December 2000 is 2001-01-01: it must count as 2000, for the years too.
    ds = _open_stamped(tmp_path, stamps, time_stamps, years=(2000, 2000))
    values = ds["time_counter"].values
    assert values.size == 12
    assert str(values[0]) == "2000-01-16T12:00:00.000000000"
    assert str(values[-1]) == "2000-12-16T12:00:00.000000000"
    assert ds.encoding["time_moved"] == 12


@pytest.mark.parametrize(
    ("stamps", "time_stamps", "message"),
    [
        (
            MONTH_STARTS,
            "middle",
            "time_stamps is 'middle', but time 2000-01-01 is on a mon boundary",
        ),
        (
            [f"2000-{m:02d}-16" for m in range(1, 13)],
            "end",
            "time_stamps is 'end', but time 2000-01-16 is not on a mon boundary",
        ),
    ],
)
def test_stamps_that_contradict_the_run_file_are_refused(tmp_path, stamps, time_stamps, message):
    with pytest.raises(InputError, match=message):
        _open_stamped(tmp_path, stamps, time_stamps, years=(2000, 2000))


def test_stamps_inside_their_period_need_nothing(tmp_path):
    ds = _open_stamped(tmp_path, [f"2000-{m:02d}-16" for m in range(1, 13)], None, (2000, 2000))
    assert "time_moved" not in ds.encoding


def test_instantaneous_output_keeps_its_stamps(tas_contract):
    from toypycmor.sources import stamps_for

    assert stamps_for(tas_contract, "end") == "end"
    variable = dataclasses.replace(tas_contract.variable, cell_methods="area: mean time: point")
    point = dataclasses.replace(tas_contract, variable=variable)
    assert stamps_for(point, None) == "instant"

"""End to end: XIOS files in, checked CMIP7 files out, for the four cases."""

import dataclasses

import cftime
import netCDF4
import numpy as np
import pytest
import xarray as xr
from conftest import IDENTITY, MODEL, RULES, XIOS_PLEV_HPA, XiosFiles, write_run

from toypycmor.cmorize import cmorize
from toypycmor.diagnose import diagnose
from toypycmor.pipeline import PipelineError
from toypycmor.rules import RunConfig, load_run
from toypycmor.run import RunError
from toypycmor.sources import InputError

FILES = {
    "tas": [("atm_remapped_1m_2t_1m", {"2t": "K"}, {})],
    "rsut": [
        ("atm_remapped_1m_tisr_1m", {"tisr": "J m-2"}, {}),
        ("atm_remapped_1m_tsr_1m", {"tsr": "J m-2"}, {"seed": 2}),
    ],
    "ta": [("atm_remapped_1m_pl_t_1m_pl", {"t": "K"}, {"levels": XIOS_PLEV_HPA})],
    "tas_from_daily": [("atm_remapped_1d_2t_1d", {"2t": "K"}, {"daily": True})],
}


def config(xios_files, tmp_path, years=None):
    return RunConfig(
        IDENTITY,
        model=MODEL,
        input_dir=xios_files.directory,
        years=years,
        output_root=tmp_path / "cmor",
    )


@pytest.mark.usefixtures("awiesm3_steps")
@pytest.mark.parametrize("name", list(FILES))
def test_from_files_to_cmip7(name, xios_files, tmp_path):
    for stem, variables, kw in FILES[name]:
        xios_files(stem, variables, **kw)
    rule = RULES[name]
    written = cmorize(rule, config(xios_files, tmp_path), version="v20261214")
    assert written.report.ok
    assert written.path.name.endswith("_200001-200112.nc")
    with xr.open_dataset(written.path) as ds:
        out = rule.contract(IDENTITY, MODEL).output_name
        assert ds[out].sizes["time"] == 24
        # XIOS writes "gregorian"; after 1582 that is proleptic_gregorian, which CMIP7 asks for.
        assert ds["time"].encoding["calendar"] == "proleptic_gregorian"
        assert "title" not in ds.attrs  # XIOS global attributes don't leak through
        assert not np.isnan(ds[out].values).any()


@pytest.mark.usefixtures("awiesm3_steps")
def test_years_from_the_run_file(xios_files, tmp_path):
    xios_files("atm_remapped_1m_2t_1m", {"2t": "K"}, years=range(2000, 2003))
    rule = RULES["tas"]
    written = cmorize(rule, config(xios_files, tmp_path, years=(2001, 2002)))
    assert written.path.name.endswith("_200101-200212.nc")


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_gap_stops_before_any_step(xios_files, tmp_path):
    xios_files("atm_remapped_1m_2t_1m", {"2t": "K"}, drop=("2000-07",))
    with pytest.raises(InputError, match="missing 2000-07"):
        cmorize(RULES["tas"], config(xios_files, tmp_path))
    assert not (tmp_path / "cmor").exists()


def test_a_draft_is_refused(xios_files, tmp_path):
    xios_files("atm_remapped_1m_2t_1m", {"2t": "K"})
    draft = dataclasses.replace(RULES["tas"], steps=())
    with pytest.raises(PipelineError, match="no steps yet"):
        cmorize(draft, config(xios_files, tmp_path))
    assert not (tmp_path / "cmor").exists()


@pytest.mark.usefixtures("awiesm3_steps")
def test_celsius_files_stop_at_the_input_checks(xios_files, tmp_path):
    xios_files("atm_remapped_1m_2t_1m", {"2t": "degC"})
    with pytest.raises(RunError, match=r"\[input\] input_units_match"):
        cmorize(RULES["tas"], config(xios_files, tmp_path))


def test_vocabulary_problems_stop_before_reading(tmp_path):
    rule = RULES["tas"]
    bad = RunConfig(
        dataclasses.replace(IDENTITY, experiment_id="picontrol"),
        input_dir=tmp_path / "does-not-exist",
        output_root=tmp_path / "cmor",
    )
    with pytest.raises(Exception, match="did you mean 'piControl'"):
        cmorize(rule, bad)


def test_run_file_paths(tmp_path):
    inputs = {"directory": "outdata", "years": [2000, 2009], "units": "awiesm3.units:XIOS"}
    path = write_run(tmp_path, input=inputs, output={"root": "cmor"})
    run = load_run(path)
    assert run.input_dir == tmp_path / "outdata" and run.output_root == tmp_path / "cmor"
    assert run.years == (2000, 2009) and run.time_units == "days since 1850-01-01"
    assert run.units_table == "awiesm3.units:XIOS"
    assert run.model.accumulation_period == "1 hour"  # from the example run file
    backwards = write_run(tmp_path, "a.yaml", input={**inputs, "years": [2009, 2000]})
    with pytest.raises(Exception, match="first year 2009 is after last year 2000"):
        load_run(backwards)
    metre = write_run(tmp_path, "b.yaml", input=inputs, model={"accumulation_period": "1 metre"})
    with pytest.raises(Exception, match="accumulation_period: '1 metre' is not a duration"):
        load_run(metre)
    module = write_run(tmp_path, "c.yaml", input={**inputs, "units": "awiesm3/units.py"})
    with pytest.raises(Exception, match="expected 'module:name' of a units table"):
        load_run(module)


@pytest.mark.usefixtures("awiesm3_steps")
def test_files_without_units_need_the_model_table(xios_files, tmp_path):
    xios_files("atm_remapped_1m_tisr_1m", {"tisr": None})
    xios_files("atm_remapped_1m_tsr_1m", {"tsr": None}, seed=2)
    rule = RULES["rsut"]
    with pytest.raises(RunError, match="has no units attribute"):
        cmorize(rule, config(xios_files, tmp_path))
    run = dataclasses.replace(config(xios_files, tmp_path), units_table="awiesm3.units:XIOS")
    assert cmorize(rule, run).report.ok


def _stamp_at_cell_end(paths):
    """Rewrite XIOS files as a model that stamps each mean at the end of its period would."""
    for path in paths:
        with xr.open_dataset(path, decode_times=False) as ds:
            ds = ds.load()
        ends = ds["time_counter_bounds"].values[:, 1]
        for name in ("time_counter", "time_centered"):
            ds[name] = ds[name].copy(data=ends)
        ds.to_netcdf(path)


@pytest.mark.usefixtures("awiesm3_steps")
def test_values_stamped_at_the_end_of_their_period_are_not_shifted(xios_files, tmp_path):
    # A January mean stamped 2000-02-01 with bounds 2000-01..2000-02 is January. The output's
    # bounds are set from the time value, so without moving it to the middle of its cell the
    # whole run came out one month late (200002-200201), with every check passing.
    centred = xios_files("atm_remapped_1m_2t_1m", {"2t": "K"})
    expected = cmorize(RULES["tas"], config(xios_files, tmp_path / "a"), version="v20261219")
    _stamp_at_cell_end(centred)
    written = cmorize(RULES["tas"], config(xios_files, tmp_path / "b"), version="v20261219")
    assert written.path.name.endswith("_200001-200112.nc")
    with xr.open_dataset(written.path) as got, xr.open_dataset(expected.path) as want:
        xr.testing.assert_identical(got["tas"], want["tas"])
        xr.testing.assert_identical(got["time_bnds"], want["time_bnds"])


@pytest.mark.usefixtures("awiesm3_steps")
def test_diagnose_says_how_many_time_values_moved(xios_files, tmp_path):
    xios_files("atm_remapped_1m_2t_1m", {"2t": "K"})
    centred = diagnose(RULES["tas"], config(xios_files, tmp_path)).inputs[0].time
    assert centred is not None and centred.moved == 0
    ends = XiosFiles(tmp_path / "ends")
    ends.directory.mkdir()
    _stamp_at_cell_end(ends("atm_remapped_1m_2t_1m", {"2t": "K"}))
    time = diagnose(RULES["tas"], config(ends, tmp_path)).inputs[0].time
    assert time is not None and time.moved == 24
    assert str(time).endswith("; 24 value(s) moved to the middle of their period")


def _stamp_at_cell_end_without_bounds(paths):
    """As ``_stamp_at_cell_end``, and the bounds removed: the files no longer say the period."""
    for path in paths:
        with xr.open_dataset(path, decode_times=False) as ds:
            ds = ds.load()
        ends = ds["time_counter_bounds"].values[:, 1]
        ds = ds.drop_vars("time_counter_bounds")
        for name in ("time_counter", "time_centered"):
            moved = ds[name].copy(data=ends)
            moved.attrs.pop("bounds", None)
            moved.encoding.pop("bounds", None)
            ds[name] = moved
        ds.to_netcdf(path)


@pytest.mark.usefixtures("awiesm3_steps")
def test_end_stamps_without_bounds_need_the_run_file_and_are_then_not_shifted(xios_files, tmp_path):
    centred = xios_files("atm_remapped_1m_2t_1m", {"2t": "K"})
    run = config(xios_files, tmp_path / "a", years=(2000, 2001))
    expected = cmorize(RULES["tas"], run, version="v20261219")
    _stamp_at_cell_end_without_bounds(centred)
    with pytest.raises(InputError, match=r"set input\.time_stamps"):
        cmorize(RULES["tas"], dataclasses.replace(run, output_root=tmp_path / "b"))
    ends = dataclasses.replace(run, output_root=tmp_path / "c", time_stamps="end")
    written = cmorize(RULES["tas"], ends, version="v20261219")
    assert written.path.name.endswith("_200001-200112.nc")
    with xr.open_dataset(written.path) as got, xr.open_dataset(expected.path) as want:
        xr.testing.assert_identical(got["tas"], want["tas"])
        xr.testing.assert_identical(got["time_bnds"], want["time_bnds"])


def _move_to_2261(paths):
    """Rewrite 2001-2002 XIOS files as 2261-2262: both non-leap pairs, so every month keeps its
    length, and the second year is past numpy datetime64's last date (2262-04-11)."""
    moved = []
    for path in paths:
        with xr.open_dataset(path, decode_times=False) as ds:
            ds = ds.load()
        for var in ds.variables.values():
            units = var.attrs.get("units", "")
            if units.startswith("seconds since 2001"):
                var.attrs["units"] = units.replace("since 2001", "since 2261")
        year = int(path.name[-7:-3]) + 260
        target = path.with_name(f"{path.name[:-12]}{year}-{year}.nc")
        ds.to_netcdf(target)
        path.unlink()
        moved.append(target)
    return moved


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_run_across_2262(xios_files, tmp_path):
    # 2261 fits numpy datetime64 and 2262 doesn't: xarray read one file as datetime64 and the
    # other as cftime, and they couldn't be combined ("mixed types"). Payman's evaluation.
    files = xios_files("atm_remapped_1m_2t_1m", {"2t": "K"}, years=range(2001, 2003))
    expected = cmorize(RULES["tas"], config(xios_files, tmp_path / "a"), version="v20261219")
    _move_to_2261(files)
    written = cmorize(RULES["tas"], config(xios_files, tmp_path / "b"), version="v20261219")
    assert written.path.name.endswith("_226101-226212.nc")
    with netCDF4.Dataset(written.path) as nc:
        assert nc["time"].calendar == "proleptic_gregorian"
    as_cftime = xr.coders.CFDatetimeCoder(use_cftime=True)
    with (
        xr.open_dataset(written.path, decode_times=as_cftime) as got,
        xr.open_dataset(expected.path) as want,
    ):
        np.testing.assert_array_equal(got["tas"].values, want["tas"].values)
        shift = got["time_bnds"].values[0, 0] - cftime.DatetimeProlepticGregorian(2261, 1, 1)
        assert shift.total_seconds() == 0

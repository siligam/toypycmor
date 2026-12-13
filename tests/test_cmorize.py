"""End to end: XIOS files in, checked CMIP7 files out, for the four cases."""

import dataclasses

import numpy as np
import pytest
import xarray as xr
from conftest import EXAMPLES, FRAGMENTS, IDENTITY, MODEL, XIOS_PLEV_HPA

from toypycmor.cmorize import cmorize
from toypycmor.rules import RunConfig, load_rule, load_run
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
    rule = load_rule(EXAMPLES / "rules" / f"{name}.toml", FRAGMENTS)
    written = cmorize(rule, config(xios_files, tmp_path), version="v20261214")
    assert written.report.ok
    assert written.path.name.endswith("_200001-200112.nc")
    with xr.open_dataset(written.path) as ds:
        out = rule.contract(IDENTITY, MODEL).output_name
        assert ds[out].sizes["time"] == 24
        assert ds["time"].encoding["calendar"] == "gregorian"  # the input's, kept
        assert "title" not in ds.attrs  # XIOS global attributes don't leak through
        assert not np.isnan(ds[out].values).any()


@pytest.mark.usefixtures("awiesm3_steps")
def test_years_from_the_run_file(xios_files, tmp_path):
    xios_files("atm_remapped_1m_2t_1m", {"2t": "K"}, years=range(2000, 2003))
    rule = load_rule(EXAMPLES / "rules" / "tas.toml", FRAGMENTS)
    written = cmorize(rule, config(xios_files, tmp_path, years=(2001, 2002)))
    assert written.path.name.endswith("_200101-200212.nc")


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_gap_stops_before_any_step(xios_files, tmp_path):
    xios_files("atm_remapped_1m_2t_1m", {"2t": "K"}, drop=("2000-07",))
    with pytest.raises(InputError, match="missing 2000-07"):
        cmorize(load_rule(EXAMPLES / "rules" / "tas.toml", FRAGMENTS), config(xios_files, tmp_path))
    assert not (tmp_path / "cmor").exists()


@pytest.mark.usefixtures("awiesm3_steps")
def test_celsius_files_stop_at_the_input_checks(xios_files, tmp_path):
    xios_files("atm_remapped_1m_2t_1m", {"2t": "degC"})
    with pytest.raises(RunError, match=r"\[input\] input_units_match"):
        cmorize(load_rule(EXAMPLES / "rules" / "tas.toml", FRAGMENTS), config(xios_files, tmp_path))


def test_vocabulary_problems_stop_before_reading(tmp_path):
    rule = load_rule(EXAMPLES / "rules" / "tas.toml", FRAGMENTS)
    bad = RunConfig(
        dataclasses.replace(IDENTITY, experiment_id="picontrol"),
        input_dir=tmp_path / "does-not-exist",
        output_root=tmp_path / "cmor",
    )
    with pytest.raises(Exception, match="did you mean 'piControl'"):
        cmorize(rule, bad)


def test_run_file_paths(tmp_path):
    path = tmp_path / "run.toml"
    path.write_text(
        (EXAMPLES / "run.toml")
        .read_text()
        .split("\n[input]")[0]
        .replace('"steps.toml"', f'"{EXAMPLES / "steps.toml"}"')
        + '\n[input]\ndirectory = "outdata"\nyears = [2000, 2009]\nunits = "awiesm3.units:XIOS"\n'
        + '\n[output]\nroot = "cmor"\n'
    )
    run = load_run(path)
    assert run.input_dir == tmp_path / "outdata" and run.output_root == tmp_path / "cmor"
    assert run.years == (2000, 2009) and run.time_units == "days since 1850-01-01"
    assert run.units_table == "awiesm3.units:XIOS"
    assert run.model.accumulation_period == "1 hour"  # from the example run file
    path.write_text(path.read_text().replace("[2000, 2009]", "[2009, 2000]"))
    with pytest.raises(Exception, match="first year 2009 is after last year 2000"):
        load_run(path)
    path.write_text(path.read_text().replace('"1 hour"', '"1 metre"'))
    with pytest.raises(Exception, match="accumulation_period: '1 metre' is not a duration"):
        load_run(path)
    path.write_text(path.read_text().replace('"1 metre"', '"1 hour"'))
    path.write_text(path.read_text().replace("awiesm3.units:XIOS", "awiesm3/units.py"))
    with pytest.raises(Exception, match="expected 'module:name' of a units table"):
        load_run(path)


@pytest.mark.usefixtures("awiesm3_steps")
def test_files_without_units_need_the_model_table(xios_files, tmp_path):
    xios_files("atm_remapped_1m_tisr_1m", {"tisr": None})
    xios_files("atm_remapped_1m_tsr_1m", {"tsr": None}, seed=2)
    rule = load_rule(EXAMPLES / "rules" / "rsut.toml", FRAGMENTS)
    with pytest.raises(RunError, match="has no units attribute"):
        cmorize(rule, config(xios_files, tmp_path))
    run = dataclasses.replace(config(xios_files, tmp_path), units_table="awiesm3.units:XIOS")
    assert cmorize(rule, run).report.ok

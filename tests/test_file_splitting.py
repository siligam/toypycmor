"""output.years_per_file: the periods, the run file key, several files per rule, and the CLI."""

import dataclasses

import dask
import pytest
import xarray as xr
from conftest import IDENTITY, MODEL, RULES, write_run

from toypycmor.cli import main
from toypycmor.cmorize import cmorize
from toypycmor.rules import RuleError, RunConfig, load_run, periods
from toypycmor.sources import InputError

# --- the period function ---------------------------------------------------------------


def test_periods_start_at_multiples_of_n():
    assert periods((1855, 1881), 10) == [(1855, 1859), (1860, 1869), (1870, 1879), (1880, 1881)]
    assert periods((1850, 2021), 10)[0] == (1850, 1859)
    assert periods((1850, 2021), 10)[-2:] == [(2010, 2019), (2020, 2021)]


def test_periods_aligned_start_and_exact_end():
    assert periods((2000, 2019), 10) == [(2000, 2009), (2010, 2019)]


def test_periods_single_year_and_n_one():
    assert periods((2000, 2000), 10) == [(2000, 2000)]
    assert periods((2000, 2002), 1) == [(2000, 2000), (2001, 2001), (2002, 2002)]


def test_periods_n_larger_than_the_run_is_one_period():
    assert periods((2003, 2007), 100) == [(2003, 2007)]


def test_periods_without_n_is_the_whole_run():
    assert periods((1850, 2021), None) == [(1850, 2021)]


def test_periods_refuse_zero_and_negative():
    for bad in (0, -5):
        with pytest.raises(ValueError, match="positive integer"):
            periods((2000, 2001), bad)


# --- the run file key ---------------------------------------------------------------------


def _load(tmp_path, per_file, years=(2000, 2004)):
    output = {"root": "cmor"}
    if per_file is not None:
        output["years_per_file"] = per_file
    inputs = {"directory": "outdata", "years": list(years)}
    return load_run(write_run(tmp_path, input=inputs, output=output))


def test_years_per_file_is_read(tmp_path):
    assert _load(tmp_path, 10).years_per_file == 10
    assert _load(tmp_path, None).years_per_file is None


@pytest.mark.parametrize("bad", [0, -3])
def test_years_per_file_must_be_positive(tmp_path, bad):
    with pytest.raises(RuleError) as info:
        _load(tmp_path, bad)
    assert info.value.problems == [f"output.years_per_file: expected a positive integer, got {bad}"]


@pytest.mark.parametrize("bad", ["ten", 2.5, True])
def test_years_per_file_must_be_an_integer(tmp_path, bad):
    with pytest.raises(RuleError) as info:
        _load(tmp_path, bad)
    assert len(info.value.problems) == 1
    assert info.value.problems[0].startswith("output.years_per_file: expected int")


# --- several files per rule -------------------------------------------------------------


def _config(xios_files, tmp_path, per_file, years=(2000, 2004)):
    return RunConfig(
        IDENTITY,
        model=MODEL,
        input_dir=xios_files.directory,
        years=years,
        output_root=tmp_path / "cmor",
        years_per_file=per_file,
    )


def _five_years(xios_files):
    xios_files("atm_remapped_1m_2t", {"2t": "K"}, years=range(2000, 2005))


def test_cmorize_writes_one_file_per_period(xios_files, tmp_path):
    _five_years(xios_files)
    files = cmorize(RULES["tas"], _config(xios_files, tmp_path, 2), version="v20261220")
    ends = [w.path.name.rsplit("_", 1)[1] for w in files]
    assert ends == ["200001-200112.nc", "200201-200312.nc", "200401-200412.nc"]
    for written, years in zip(files, [(2000, 2001), (2002, 2003), (2004, 2004)], strict=True):
        assert written.report.ok
        with xr.open_dataset(written.path) as ds:
            got = sorted(set(ds["time"].dt.year.values.tolist()))
            assert got == list(range(years[0], years[1] + 1))
            assert ds.sizes["time"] == 12 * len(got)


def test_without_years_per_file_one_file(xios_files, tmp_path):
    _five_years(xios_files)
    files = cmorize(RULES["tas"], _config(xios_files, tmp_path, None))
    assert [w.path.name.rsplit("_", 1)[1] for w in files] == ["200001-200412.nc"]


def test_unaligned_run_start(xios_files, tmp_path):
    _five_years(xios_files)
    config = _config(xios_files, tmp_path, 2, years=(2001, 2003))
    files = cmorize(RULES["tas"], config)
    assert [w.path.name.rsplit("_", 1)[1] for w in files] == [
        "200101-200112.nc",
        "200201-200312.nc",
    ]


def test_years_restrict_a_call_and_keep_the_alignment(xios_files, tmp_path):
    _five_years(xios_files)
    config = _config(xios_files, tmp_path, 2)
    files = cmorize(RULES["tas"], config, years=(2001, 2003))
    assert [w.path.name.rsplit("_", 1)[1] for w in files] == [
        "200101-200112.nc",
        "200201-200312.nc",
    ]
    (one,) = cmorize(RULES["tas"], config, years=(2002, 2003), overwrite=True)
    assert one.path.name.endswith("_200201-200312.nc")


@pytest.mark.parametrize("years", [(1999, 2001), (2003, 2005), (2003, 2001)])
def test_years_outside_the_run_are_refused(xios_files, tmp_path, years):
    _five_years(xios_files)
    with pytest.raises(RuleError, match="not inside the run's years 2000-2004"):
        cmorize(RULES["tas"], _config(xios_files, tmp_path, 2), years=years)
    assert not (tmp_path / "cmor").exists()


def test_splitting_needs_known_years(xios_files, tmp_path):
    _five_years(xios_files)
    config = _config(xios_files, tmp_path, 2, years=None)
    with pytest.raises(RuleError, match=r"output\.years_per_file needs the run's years"):
        cmorize(RULES["tas"], config)
    with pytest.raises(RuleError, match="--years needs the run's years"):
        cmorize(RULES["tas"], dataclasses.replace(config, years_per_file=None), years=(2000, 2001))


def test_a_failing_period_stops_the_rule_and_says_which(xios_files, tmp_path):
    xios_files("atm_remapped_1m_2t", {"2t": "K"}, years=range(2000, 2004), drop=("2002-05",))
    config = _config(xios_files, tmp_path, 2, years=(2000, 2003))
    with pytest.raises(InputError, match="missing 2002-05") as info:
        cmorize(RULES["tas"], config, version="v20261220")
    notes = "\n".join(info.value.__notes__)
    assert "period 2002-2003" in notes and "200001-200112.nc" in notes  # written before


# --- the command line ---------------------------------------------------------------------


def _run_file(tmp_path, xios_files, per_file=None, years=(2000, 2004)):
    output = {"root": "cmor"}
    if per_file is not None:
        output["years_per_file"] = per_file
    inputs = {"directory": str(xios_files.directory), "units": "awiesm3.units:XIOS"}
    if years is not None:
        inputs["years"] = list(years)
    return write_run(tmp_path, input=inputs, output=output)


def test_periods_output(xios_files, tmp_path, capsys):
    run_file = _run_file(tmp_path, xios_files, per_file=2)
    assert main(["periods", str(run_file), "tas", "rsut"]) == 0
    out = capsys.readouterr()
    assert out.out == (
        "tas\t2000\t2001\ntas\t2002\t2003\ntas\t2004\t2004\n"
        "rsut\t2000\t2001\nrsut\t2002\t2003\nrsut\t2004\t2004\n"
    )
    assert out.err == ""


def test_periods_without_years_per_file(xios_files, tmp_path, capsys):
    run_file = _run_file(tmp_path, xios_files)
    assert main(["periods", str(run_file), "tas", "rsut"]) == 0
    assert capsys.readouterr().out == "tas\t2000\t2004\nrsut\t2000\t2004\n"


def test_periods_fail_on_unknown_years_and_wrong_rules(xios_files, tmp_path, capsys):
    known = _run_file(tmp_path, xios_files, per_file=2)
    assert main(["periods", str(known), "tass"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "tass" in captured.err
    unknown = _run_file(tmp_path, xios_files, per_file=2, years=None)
    # the loader itself reports the missing years of a run file with an input section
    assert main(["periods", str(unknown), "tas"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "input.years" in captured.err


def test_cmorize_years_on_the_command_line(xios_files, tmp_path, capsys):
    _five_years(xios_files)
    run_file = _run_file(tmp_path, xios_files, per_file=2)
    argv = ["cmorize", str(run_file), "tas", "--version", "v20261220"]
    assert main([*argv, "--years", "2002", "2003"]) == 0
    lines = [x for x in capsys.readouterr().out.splitlines() if x.startswith("tas: ")]
    assert len(lines) == 1 and lines[0].endswith("_200201-200312.nc")
    assert main([*argv, "--years", "2003", "2009"]) == 1
    assert "not inside the run's years 2000-2004" in capsys.readouterr().err


def test_cmorize_prints_one_line_per_file(xios_files, tmp_path, capsys):
    _five_years(xios_files)
    run_file = _run_file(tmp_path, xios_files, per_file=2)
    assert main(["cmorize", str(run_file), "tas", "--version", "v20261220"]) == 0
    lines = [x for x in capsys.readouterr().out.splitlines() if x.startswith("tas: ")]
    assert len(lines) == 3


# --- threads ------------------------------------------------------------------------------


@pytest.fixture
def seen_workers(monkeypatch):
    """Run the CLI's cmorize with a stand-in that records Dask's num_workers."""
    seen = []

    def fake(rule, config, **kw):
        seen.append(dask.config.get("num_workers", None))
        return ()

    monkeypatch.setattr("toypycmor.cmorize.cmorize", fake)
    return seen


def test_threads_option_sets_num_workers(xios_files, tmp_path, seen_workers):
    run_file = _run_file(tmp_path, xios_files)
    with dask.config.set(num_workers=None):
        assert main(["cmorize", str(run_file), "tas", "--threads", "3"]) == 0
        assert seen_workers == [3]


def test_default_threads_is_8(xios_files, tmp_path, seen_workers):
    run_file = _run_file(tmp_path, xios_files)
    with dask.config.set(num_workers=None):
        assert main(["cmorize", str(run_file), "tas"]) == 0
    assert seen_workers == [8]


def test_dask_num_workers_from_the_environment_is_respected(xios_files, tmp_path, seen_workers):
    run_file = _run_file(tmp_path, xios_files)
    with dask.config.set(num_workers=5):  # what DASK_NUM_WORKERS=5 gives
        assert main(["cmorize", str(run_file), "tas"]) == 0
        assert seen_workers == [5]
        assert main(["cmorize", str(run_file), "tas", "--threads", "2"]) == 0
        assert seen_workers == [5, 2]

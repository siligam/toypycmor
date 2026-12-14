"""diagnose: every stage reported in one pass, nothing written; and the command line."""

import dataclasses
import sys

import pytest
from conftest import EXAMPLES, FRAGMENTS, IDENTITY, MODEL

from toypycmor.cli import main
from toypycmor.contract import ModelSetup
from toypycmor.diagnose import Status, diagnose
from toypycmor.rules import RunConfig, load_rule

RSUT = load_rule(EXAMPLES / "rules" / "rsut.toml", FRAGMENTS)
TISR, TSR = "atm_remapped_1m_tisr_1m", "atm_remapped_1m_tsr_1m"


def config(xios_files, **kw):
    return RunConfig(IDENTITY, model=MODEL, input_dir=xios_files.directory, **kw)


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_good_rule(xios_files, tmp_path):
    xios_files(TISR, {"tisr": None})
    xios_files(TSR, {"tsr": "J m-2"}, seed=2)
    found = diagnose(RSUT, config(xios_files, units_table="awiesm3.units:XIOS"))
    assert found.ok, str(found)
    assert [s.name for s in found.stages] == ["rule", "vocabulary", "inputs", "run"]
    assert "input_units_match: 'tisr' had no units; 'J m-2' from awiesm3.units:XIOS" in (
        found["inputs"].notes
    )
    assert len(found.record) == len(RSUT.steps)
    text = str(found)
    assert "units: J m-2 (from awiesm3.units:XIOS); the rule expects 'J m-2'" in text
    assert "time_counter: 2000-01-16 .. 2001-12-16, mon, gregorian" in text
    assert all(  # nothing written: the only files are the inputs
        p.parent == xios_files.directory for p in tmp_path.rglob("*.nc")
    )


@pytest.mark.usefixtures("awiesm3_steps")
def test_problems_in_every_stage_at_once(xios_files):
    xios_files(TISR, {"tisr": "J m-2"})
    xios_files(TSR, {"tsr": "J m-2"}, years=range(2000, 2003), seed=2)
    bad = dataclasses.replace(
        config(xios_files),
        identity=dataclasses.replace(IDENTITY, experiment_id="picontrol"),
        model=ModelSetup(),
    )
    found = diagnose(RSUT, bad)
    assert [s.status for s in found.stages] == [
        Status.FAILED,
        Status.FAILED,
        Status.FAILED,
        Status.SKIPPED,
    ]
    text = str(found)
    assert "period: no accumulation period: set [model] accumulation_period" in text
    assert "did you mean 'piControl'?" in text
    assert (
        "time_counter: tisr 24 values, 2000-01-16 .. 2001-12-16; "
        "tsr 36 values, 2000-01-16 .. 2002-12-16" in text
    )
    assert "skipped: the rule doesn't validate" in text


@pytest.mark.usefixtures("awiesm3_steps")
def test_each_input_is_reported_on_its_own(xios_files):
    xios_files(TISR, {"tisr": "J m-2"}, drop=("2000-07",))
    found = diagnose(RSUT, config(xios_files))
    assert [str(f) for f in found["inputs"].findings] == [
        "input (tisr): input 'tisr': missing 2000-07",
        f"input (tsr): input 'tsr': no file in {xios_files.directory} matches "
        r"'atm_remapped_1m_tsr_1m_\d{4}-\d{4}\.nc$'",
    ]
    assert found["run"].status is Status.SKIPPED


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_run_problem_names_the_step(xios_files):
    xios_files(TISR, {"tisr": "J m-2"})
    xios_files(TSR, {"tsr": "J m-2"}, seed=2)
    rule = dataclasses.replace(RSUT, steps=tuple(c for c in RSUT.steps if c.name != "deaccumulate"))
    found = diagnose(rule, config(xios_files))
    assert found["rule"].status is Status.OK and found["inputs"].status is Status.OK
    assert found["run"].status is Status.FAILED
    assert "can't convert 'J m-2' to 'W m-2'" in str(found["run"].findings[0])
    assert [r.label for r in found.record] == ["1 linear_combination", "2 xios_time"]


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_step_the_rule_wrote_that_changed_nothing(xios_files):
    xios_files("atm_remapped_1m_2t_1m", {"2t": "K"})
    tas = load_rule(EXAMPLES / "rules" / "tas.toml", FRAGMENTS)
    found = diagnose(tas, config(xios_files))
    assert found.ok, str(found)
    # 2t is already in K. set_time_midpoint changes nothing either, but it comes from the shared
    # fragment, which is meant to fit variables that don't need every step.
    assert found["run"].notes[0] == "3 convert_units changed nothing on this input; is it needed?"
    assert found["run"].notes[1].startswith("memory: ")


@pytest.mark.usefixtures("awiesm3_steps")
def test_the_memory_estimate_and_the_budget(xios_files):
    xios_files("atm_remapped_1m_2t_1m", {"2t": "K"})
    tas = load_rule(EXAMPLES / "rules" / "tas.toml", FRAGMENTS)
    found = diagnose(tas, config(xios_files, threads=2))
    assert found.memory is not None and found.memory.threads == 2
    assert found.memory.inputs_per_chunk == 1  # one file per year, one chunk per file
    assert str(found.memory) in found["run"].notes
    tight = diagnose(tas, config(xios_files, threads=2, memory_budget=1000))
    assert tight.ok  # a warning, not a failure: the estimate can be high for reductions
    assert tight["run"].notes[-1].startswith("warning: memory: ")
    assert tight["run"].notes[-1].endswith("over the memory budget of 0.98 kiB")


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_failed_run_suggests_a_move_that_works(xios_files):
    xios_files(TISR, {"tisr": "J m-2"})
    xios_files(TSR, {"tsr": "J m-2"}, seed=2)
    first, second, *rest = RSUT.steps
    swapped = [dataclasses.replace(c, position=i) for i, c in enumerate([second, first, *rest], 1)]
    found = diagnose(dataclasses.replace(RSUT, steps=tuple(swapped)), config(xios_files))
    assert found["rule"].status is Status.OK  # the declarations allow this order
    assert found["run"].status is Status.FAILED
    assert "[1 xios_time] dimensions_correct" in str(found["run"].findings[0])
    assert found["run"].notes == (
        "fix: moving step 2 linear_combination before step 1 xios_time makes the run pass",
    )


def _run_file(tmp_path, xios_files):
    path = tmp_path / "run.toml"
    path.write_text(
        (EXAMPLES / "run.toml")
        .read_text()
        .split("\n[input]")[0]
        .replace('"steps.toml"', f'"{EXAMPLES / "steps.toml"}"')
        + f'\n[input]\ndirectory = "{xios_files.directory}"\nunits = "awiesm3.units:XIOS"\n'
        + '\n[output]\nroot = "cmor"\n'
    )
    return path


def test_command_line(xios_files, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "path", list(sys.path))  # the command adds the run file's dir
    xios_files(TISR, {"tisr": "J m-2"})
    xios_files(TSR, {"tsr": "J m-2"}, seed=2)
    run_file = _run_file(tmp_path, xios_files)
    # The model modules sit next to the example run file, not this one.
    monkeypatch.syspath_prepend(str(EXAMPLES))
    rule = str(EXAMPLES / "rules" / "rsut.toml")
    assert main(["diagnose", str(run_file), rule]) == 0
    assert "run        ok" in capsys.readouterr().out
    assert main(["cmorize", str(run_file), rule, "--version", "v20261214"]) == 0
    written = capsys.readouterr().out.strip()
    assert written.startswith("rsut: ") and written.endswith("_200001-200112.nc")
    assert main(["cmorize", str(run_file), rule, "--version", "v20261214"]) == 1
    assert "rsut: FAILED" in capsys.readouterr().err  # exists already; --overwrite to replace
    assert main(["diagnose", str(run_file), str(EXAMPLES / "rules" / "tas.toml")]) == 1


def test_two_rules_for_one_output_are_refused_up_front(xios_files, tmp_path, capsys):
    run_file = _run_file(tmp_path, xios_files)
    rules = str(EXAMPLES / "rules")  # tas and tas_from_daily both write tas monthly
    assert main(["cmorize", str(run_file), rules]) == 1
    assert capsys.readouterr().err == (
        "rules tas, tas_from_daily all write atmos.tas.tavg-h2m-hxy-u.mon.glb; pick one\n"
    )
    assert not (tmp_path / "cmor").exists()

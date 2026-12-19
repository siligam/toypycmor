"""diagnose: every stage reported in one pass, nothing written; and the command line."""

import dataclasses
import json

import xarray as xr
from conftest import IDENTITY, MODEL, RULES, write_run

from toypycmor.cli import main
from toypycmor.contract import CompoundName, ModelSetup
from toypycmor.contract.variable import VariableSpec
from toypycmor.diagnose import InputSummary, Status, diagnose
from toypycmor.pipeline import NO_STEPS
from toypycmor.rules import RunConfig
from toypycmor.sources import TIME_STEPS

RSUT = RULES["rsut"]
TISR, TSR = "atm_remapped_1m_tisr", "atm_remapped_1m_tsr"


def config(xios_files, **kw):
    return RunConfig(IDENTITY, model=MODEL, input_dir=xios_files.directory, **kw)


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
    assert (
        "time_counter: 2000-01-16 .. 2001-12-16, mon (from time_counter_bounds), gregorian" in text
    )
    assert all(  # nothing written: the only files are the inputs
        p.parent == xios_files.directory for p in tmp_path.rglob("*.nc")
    )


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
    assert "period: no accumulation period: set model.accumulation_period" in text
    assert "did you mean 'piControl'?" in text
    assert (
        "time_counter: tisr 24 values, 2000-01-16 .. 2001-12-16; "
        "tsr 36 values, 2000-01-16 .. 2002-12-16" in text
    )
    assert "skipped: the rule doesn't validate" in text


def test_each_input_is_reported_on_its_own(xios_files):
    xios_files(TISR, {"tisr": "J m-2"}, drop=("2000-07",))
    found = diagnose(RSUT, config(xios_files))
    assert [str(f) for f in found["inputs"].findings] == [
        "input (tisr): input 'tisr': missing 2000-07",
        f"input (tsr): input 'tsr': no file in {xios_files.directory} matches "
        r"'atm_remapped_1m_tsr_(?P<first>\d{4})-(?P<last>\d{4})\.nc$'",
    ]
    assert found["run"].status is Status.SKIPPED


def test_a_run_problem_names_the_step(xios_files):
    xios_files(TISR, {"tisr": "J m-2"})
    xios_files(TSR, {"tsr": "J m-2"}, seed=2)
    rule = dataclasses.replace(RSUT, steps=tuple(c for c in RSUT.steps if c.name != "deaccumulate"))
    found = diagnose(rule, config(xios_files))
    assert found["rule"].status is Status.OK and found["inputs"].status is Status.OK
    assert found["run"].status is Status.FAILED
    assert "can't convert 'J m-2' to 'W m-2'" in str(found["run"].findings[0])
    assert [r.label for r in found.record] == ["1 linear_combination", "2 xios_time"]


def test_a_step_the_rule_wrote_that_changed_nothing(xios_files):
    xios_files("atm_remapped_1m_2t", {"2t": "K"})
    tas = RULES["tas"]
    found = diagnose(tas, config(xios_files))
    assert found.ok, str(found)
    # 2t is already in K. set_time_midpoint changes nothing either, but it comes from the shared
    # fragment, which is meant to fit variables that don't need every step.
    assert found["run"].notes[0] == "3 convert_units changed nothing on this input; is it needed?"
    assert found["run"].notes[1].startswith("chunks: ")


def test_the_chunk_hints(xios_files):
    xios_files("atm_remapped_1m_2t", {"2t": "K"})
    tas = RULES["tas"]
    found = diagnose(tas, config(xios_files))
    assert found.chunks is not None
    # Read as write stores it: two years of 8 x 16 are under 4 MiB, so one chunk, which needs
    # both files (one chunk each); no warning for that at this size.
    assert (found.chunks.output_chunks, found.chunks.inputs_per_chunk) == (1, 2)
    assert str(found.chunks) in found["run"].notes
    assert not any(n.startswith("warning: ") for n in found["run"].notes)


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
    inputs = {
        "directory": str(xios_files.directory),
        "years": [2000, 2001],
        "units": "awiesm3.units:XIOS",
    }
    return write_run(tmp_path, input=inputs, output={"root": "cmor"})


def test_command_line(xios_files, tmp_path, capsys):
    xios_files(TISR, {"tisr": "J m-2"})
    xios_files(TSR, {"tsr": "J m-2"}, seed=2)
    run_file = _run_file(tmp_path, xios_files)
    rule = "rsut"
    assert main(["diagnose", str(run_file), rule]) == 0
    assert "run        ok" in capsys.readouterr().out
    assert main(["cmorize", str(run_file), rule, "--version", "v20261214"]) == 0
    path, values = capsys.readouterr().out.strip().split("\n")
    assert path.startswith("rsut: ") and path.endswith("_200001-200112.nc")
    assert values.startswith("  values: ") and "W m-2, mean" in values  # random test data
    assert main(["cmorize", str(run_file), rule, "--version", "v20261214"]) == 1
    assert "rsut: FAILED" in capsys.readouterr().err  # exists already; --overwrite to replace
    assert main(["diagnose", str(run_file), "tas"]) == 1  # no tas files here
    assert main(["diagnose", str(run_file), "rsutt"]) == 1
    assert "no rule 'rsutt'; did you mean 'rsut'?" in capsys.readouterr().err


def test_the_report_as_data_says_what_the_text_says(xios_files):
    xios_files(TISR, {"tisr": "J m-2"})
    xios_files(TSR, {"tsr": "J m-2"}, years=range(2000, 2003), seed=2)
    bad = dataclasses.replace(
        config(xios_files),
        identity=dataclasses.replace(IDENTITY, experiment_id="picontrol"),
        model=ModelSetup(),
    )
    found = diagnose(RSUT, bad)
    data = json.loads(json.dumps(found.as_dict()))  # JSON-ready as it is
    assert data["ok"] is False
    assert [(s["name"], s["status"]) for s in data["stages"]] == [
        ("rule", "failed"),
        ("vocabulary", "failed"),
        ("inputs", "failed"),
        ("run", "skipped"),
    ]
    for stage, raw in zip(data["stages"], found.stages, strict=True):
        assert stage["findings"] == [dataclasses.asdict(f) for f in raw.findings]
        assert stage["notes"] == list(raw.notes)
    rule = data["stages"][0]["findings"]
    assert any("model.accumulation_period" in f["message"] for f in rule)
    assert [i["name"] for i in data["inputs"]] == ["tisr", "tsr"]
    assert data["steps_that_ran"] == [] and data["chunks"] is None


def test_the_chunk_hints_as_data(xios_files):
    xios_files("atm_remapped_1m_2t", {"2t": "K"})
    found = diagnose(RULES["tas"], config(xios_files))
    data = found.as_dict()
    assert found.chunks is not None
    assert data["chunks"]["inputs_per_chunk"] == found.chunks.inputs_per_chunk
    assert data["chunks"]["warnings"] == list(found.chunks.warnings)
    assert [r["label"] for r in data["steps_that_ran"]] == [r.label for r in found.record]


def test_inputs_as_data(xios_files):
    xios_files(TISR, {"tisr": None})
    xios_files(TSR, {"tsr": "J m-2"}, seed=2)
    found = diagnose(RSUT, config(xios_files, units_table="awiesm3.units:XIOS"))
    tisr, tsr = found.as_dict()["inputs"]
    assert tisr["variable"] == "tisr"
    assert tisr["sizes"] == {"time_counter": 24, "lat": 8, "lon": 16}
    assert tisr["dtype"] == "float32"
    assert (tisr["units"], tisr["units_from"], tisr["expected_units"]) == (
        "J m-2",
        "awiesm3.units:XIOS",
        "J m-2",
    )
    assert tsr["units_from"] is None
    assert tisr["time"] == {
        "name": "time_counter",
        "first": "2000-01-16",
        "last": "2001-12-16",
        "frequency": "mon",
        "frequency_from": "time_counter_bounds",
        "calendar": "gregorian",
        "moved": 0,
    }
    assert [len(i["files"]) for i in (tisr, tsr)] == [2, 2]


def test_inputs_without_time_bounds_or_files(xios_files):
    for path in xios_files(TISR, {"tisr": "J m-2"}):
        ds = xr.load_dataset(path, decode_times=False).drop_vars("time_counter_bounds")
        ds["time_counter"].attrs.pop("bounds")
        ds.to_netcdf(path)
    found = diagnose(RSUT, config(xios_files))  # and no tsr files at all
    tisr, tsr = found.inputs
    assert tisr.time is not None and tisr.time.frequency_from == TIME_STEPS
    assert str(tisr.time).endswith(", mon (from the time steps; no bounds), gregorian")
    assert tsr.error.startswith("not opened: input 'tsr': no file in")
    assert tsr.as_dict()["sizes"] == {} and tsr.time is None
    assert tsr.lines() == ["tsr", tsr.error]


def test_an_input_without_units_reads_as_before():
    summary = InputSummary("x", variable="x", sizes=(("time", 2),), dtype="float32")
    assert summary.lines() == ["x", "x(time=2) float32", "units: no units attribute"]
    assert summary.as_dict()["units"] is None


def test_a_draft_gets_the_input_checked_against_everything(xios_files):
    # A rule without steps: the run still shows what the input lacks, and for each check, the
    # step that provides it, from the built-ins and the steps the rule set uses (xios_time).
    xios_files("atm_remapped_1m_2t", {"2t": "K"})
    draft = dataclasses.replace(RULES["tas"], steps=())
    found = diagnose(draft, config(xios_files, rules=RULES))
    assert found["rule"].status is Status.FAILED
    assert [str(f) for f in found["rule"].findings] == [f"steps: {NO_STEPS}"]
    assert found["inputs"].status is Status.OK
    run = found["run"]
    assert run.status is Status.FAILED
    assert {f.check for f in run.findings} >= {"output_present", "time_bounds_present"}
    assert "time_bounds_present: provided by set_time_bounds" in run.notes
    assert "dimensions_correct: provided by awiesm3.steps:xios_time" in run.notes
    assert "output_present: provided by rename_to_output, linear_combination" in run.notes
    assert not found.ok


def test_a_check_no_step_provides_says_so(xios_files):
    xios_files("atm_remapped_1m_2t", {"2t": "K"})
    draft = dataclasses.replace(RULES["tas"], steps=())
    notes = diagnose(draft, config(xios_files))["run"].notes  # no rule set: built-ins only
    assert "dimensions_correct: no built-in step provides it; write a model step" in notes


def test_a_frequency_toypycmor_cant_write(xios_files):
    xios_files("atm_remapped_1m_2t", {"2t": "K"})
    name = CompoundName.parse("atmos.tas.tavg-h2m-hxy-u.6hr.glb")
    six_hourly = dataclasses.replace(RULES["tas"], variable=VariableSpec.from_tables(name))
    found = diagnose(six_hourly, config(xios_files))
    assert found["rule"].status is Status.FAILED
    assert [f.check for f in found["rule"].findings] == ["frequency"]
    assert found["run"].status is Status.SKIPPED


def test_command_line_json(xios_files, tmp_path, capsys):
    xios_files(TISR, {"tisr": "J m-2"})
    xios_files(TSR, {"tsr": "J m-2"}, seed=2)
    run_file = _run_file(tmp_path, xios_files)
    assert main(["diagnose", "--json", str(run_file), "rsut"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["format"] == "toypycmor.diagnose/2"
    assert report["ok"] is True
    assert [r["rule"] for r in report["rules"]] == ["rsut"]
    assert main(["diagnose", "--json", str(run_file), "rsut", "tas"]) == 1  # no tas files
    report = json.loads(capsys.readouterr().out)
    assert [r["ok"] for r in report["rules"]] == [True, False]
    assert main(["diagnose", "--json", str(run_file), "rsutt"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is False
    assert report["problems"] == ["no rule 'rsutt'; did you mean 'rsut'?"]
    assert capsys.readouterr().err == ""


def test_two_rules_for_one_output_are_refused_up_front(xios_files, tmp_path, capsys):
    run_file = _run_file(tmp_path, xios_files)
    # tas and tas_from_daily both write tas monthly
    assert main(["cmorize", str(run_file), "tas", "tas_from_daily"]) == 1
    assert capsys.readouterr().err == (
        "rules tas, tas_from_daily all write atmos.tas.tavg-h2m-hxy-u.mon.glb; name one of them\n"
    )
    assert not (tmp_path / "cmor").exists()


TAS = RULES["tas"]
TAS_STEM = "atm_remapped_1m_2t"
NO_YEAR_GROUPS = r"atm_remapped_1m_2t_\d{4}-\d{4}\.nc$"


def _without_year_groups(rule):
    spec = dataclasses.replace(rule.inputs["2t"], pattern=NO_YEAR_GROUPS)
    return dataclasses.replace(rule, inputs={"2t": spec})


def test_no_year_notes_when_the_files_hold_the_run(xios_files):
    xios_files(TAS_STEM, {"2t": "K"}, years=range(2000, 2003))
    found = diagnose(TAS, config(xios_files, years=(2000, 2002)))
    assert found.ok, str(found)
    assert not [n for n in found["inputs"].notes if n.startswith("input '2t'")]


def test_files_holding_more_years_than_the_run_are_noted(xios_files):
    # A short test run, or a typo in input.years: either way, say what was left out.
    xios_files(TAS_STEM, {"2t": "K"}, years=range(2000, 2003))
    found = diagnose(TAS, config(xios_files, years=(2000, 2001)))
    assert found.ok, str(found)
    assert "input '2t': the files hold 2000-2002; input.years takes 2000-2001" in (
        found["inputs"].notes
    )
    assert not [n for n in found["inputs"].notes if "doesn't name the years" in n]


def test_a_pattern_without_year_groups_is_noted(xios_files):
    xios_files(TAS_STEM, {"2t": "K"}, years=range(2000, 2003))
    rule = _without_year_groups(TAS)
    found = diagnose(rule, config(xios_files, years=(2000, 2001)))
    assert found.ok, str(found)
    assert found["inputs"].notes[:2] == (
        "input '2t': the files hold 2000-2002; input.years takes 2000-2001",
        "input '2t': the pattern doesn't name the years (groups first and last), so all 3 "
        "files are opened and the years picked afterwards",
    )
    # Splitting into periods makes every period open them all, even when the years match.
    found = diagnose(rule, config(xios_files, years=(2000, 2002), years_per_file=1))
    assert (
        found["inputs"]
        .notes[0]
        .endswith("picked afterwards; with output.years_per_file every period opens them all")
    )

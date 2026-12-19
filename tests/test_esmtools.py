"""The accumulation period of the run file against the run's own esm-tools configuration."""

import dataclasses
import os
from pathlib import Path

import pytest
from conftest import IDENTITY, MODEL, RULES, write_run

from toypycmor.cmorize import cmorize
from toypycmor.contract import ModelSetup
from toypycmor.diagnose import diagnose
from toypycmor.esmtools import (
    ConfigMismatchWarning,
    accumulation_mismatch,
    accumulation_seconds,
    run_years,
    warn_on_mismatch,
    years_mismatch,
)
from toypycmor.rules import RuleError, RunConfig, load_run

OIFS_LR = "oifs:\n  time_step: 3600\n  output_step_freq: 1\n"  # awiesm3-v3.5.0-cc, pi
RSUT = RULES["rsut"]


def config_file(tmp_path: Path, text: str = OIFS_LR) -> Path:
    path = tmp_path / "pi_finished_config.yaml"
    path.write_text(text)
    return path


def model(tmp_path: Path, period: str | None = "1 hour", text: str = OIFS_LR) -> ModelSetup:
    return ModelSetup(accumulation_period=period, finished_config=config_file(tmp_path, text))


def test_the_period_is_time_step_times_output_frequency(tmp_path):
    assert accumulation_seconds(config_file(tmp_path)) == 3600
    other = "oifs:\n  time_step: 900\n  output_step_freq: 24\nfesom:\n  time_step: 1800\n"
    assert accumulation_seconds(config_file(tmp_path, other)) == 21600


def test_an_edited_file_is_read_again_even_with_the_same_mtime(tmp_path):
    # Two quick writes can share a modification time (Levante's /tmp did); the answer must
    # still follow the content.
    path = config_file(tmp_path)
    stamp = path.stat().st_mtime_ns
    assert accumulation_seconds(path) == 3600
    config_file(tmp_path, "oifs:\n  time_step: 900\n  output_step_freq: 24\n")
    os.utime(path, ns=(stamp, stamp))
    assert accumulation_seconds(path) == 21600


def test_an_agreeing_run_file_says_nothing(tmp_path):
    assert accumulation_mismatch(model(tmp_path)) is None
    assert accumulation_mismatch(model(tmp_path, "3600 s")) is None
    assert accumulation_mismatch(model(tmp_path, "60 minutes")) is None


def test_no_configuration_named_means_no_check():
    assert accumulation_mismatch(ModelSetup(accumulation_period="6 hours")) is None
    assert accumulation_mismatch(MODEL) is None


def test_a_disagreeing_run_file_names_both_values(tmp_path):
    said = accumulation_mismatch(model(tmp_path, "6 hours"))
    assert said is not None
    assert "'6 hours' (21600 s)" in said and "pi_finished_config.yaml says 3600 s" in said
    assert "oifs.time_step * oifs.output_step_freq" in said
    assert "wrong period" in said


def test_a_missing_period_is_suggested_from_the_configuration(tmp_path):
    said = accumulation_mismatch(model(tmp_path, None))
    assert said is not None
    assert "accumulation_period is not set" in said and "3600 s" in said


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("fesom:\n  time_step: 1800\n", "has no section 'oifs'"),
        ("oifs:\n  time_step: 3600\n", "oifs.output_step_freq is None"),
        ("oifs:\n  time_step: 0\n  output_step_freq: 1\n", "oifs.time_step is 0"),
        ("oifs:\n  time_step: yes\n  output_step_freq: 1\n", "oifs.time_step is True"),
        ("just text", "has no section 'oifs'"),
        ("a: [unclosed", "can't read"),
    ],
)
def test_a_configuration_that_cannot_be_used_says_so(tmp_path, text, expected):
    said = accumulation_mismatch(model(tmp_path, text=text))
    assert said is not None
    assert said.startswith("accumulation period not checked: ") and expected in said


def test_a_missing_file_says_so(tmp_path):
    said = accumulation_mismatch(ModelSetup("1 hour", finished_config=tmp_path / "gone.yaml"))
    assert said is not None and "not checked" in said and "gone.yaml" in said


def test_the_warning_is_a_warning(tmp_path):
    with pytest.warns(ConfigMismatchWarning, match="wrong period"):
        warn_on_mismatch(model(tmp_path, "6 hours"))
    warn_on_mismatch(model(tmp_path))  # warnings are errors in this suite: silent when they agree


def test_the_run_file_names_the_configuration_relative_to_itself(tmp_path):
    (tmp_path / "config").mkdir()
    config_file(tmp_path / "config")
    model = {"accumulation_period": "1 hour", "finished_config": "config/pi_finished_config.yaml"}
    loaded = load_run(write_run(tmp_path, model=model))
    assert loaded.model.finished_config == tmp_path / "config" / "pi_finished_config.yaml"
    assert loaded.model.accumulation_period == "1 hour"


def test_a_configuration_file_that_does_not_exist_is_refused(tmp_path):
    path = write_run(tmp_path, model={"finished_config": "nowhere.yaml"})
    with pytest.raises(RuleError) as info:
        load_run(path)
    assert info.value.problems == [f"model.finished_config: no file {tmp_path / 'nowhere.yaml'}"]


@pytest.mark.usefixtures("awiesm3_steps")
def test_diagnose_notes_the_mismatch_and_still_runs(xios_files, tmp_path):
    xios_files("atm_remapped_1m_tisr_1m", {"tisr": "J m-2"})
    xios_files("atm_remapped_1m_tsr_1m", {"tsr": "J m-2"}, seed=2)
    wrong = dataclasses.replace(model(tmp_path, "6 hours"))
    found = diagnose(RSUT, RunConfig(IDENTITY, model=wrong, input_dir=xios_files.directory))
    assert any(
        n.startswith("warning: model.accumulation_period is '6 hours'") for n in found["rule"].notes
    )
    agreeing = diagnose(
        RSUT, RunConfig(IDENTITY, model=model(tmp_path), input_dir=xios_files.directory)
    )
    assert not any("accumulation_period" in n for n in agreeing["rule"].notes)
    assert agreeing.ok


@pytest.mark.usefixtures("awiesm3_steps")
def test_cmorize_warns_before_it_runs(xios_files, tmp_path):
    xios_files("atm_remapped_1m_tisr_1m", {"tisr": "J m-2"})
    xios_files("atm_remapped_1m_tsr_1m", {"tsr": "J m-2"}, seed=2)
    run = RunConfig(
        IDENTITY,
        model=model(tmp_path, "6 hours"),
        input_dir=xios_files.directory,
        output_root=tmp_path / "cmor",
    )
    with pytest.warns(ConfigMismatchWarning, match="wrong period"):
        cmorize(RSUT, run, version="v20261218")


# The real run's dates (awiesm3-v3.5.0-cc/pi, general section): the year 1850.
GENERAL = "general:\n  initial_date: '1850-01-01T00:00:00'\n  final_date: '1851-01-01T00:00:00'\n"


@pytest.mark.parametrize(
    "dates, years",
    [
        (("1850-01-01T00:00:00", "1851-01-01T00:00:00"), (1850, 1850)),
        (("1850-01-01", "1900-01-01"), (1850, 1899)),  # final_date: the day after the last
        (("1850-01-01", "1899-12-31"), (1850, 1899)),
        (("2000-07-01", "2002-03-01T00:00:00"), (2000, 2002)),
    ],
)
def test_the_run_years_come_from_the_general_dates(tmp_path, dates, years):
    text = f"general:\n  initial_date: '{dates[0]}'\n  final_date: '{dates[1]}'\n"
    assert run_years(config_file(tmp_path, text)) == years


@pytest.mark.parametrize(
    "text, message",
    [
        (OIFS_LR, "general.initial_date is None, expected a date"),
        ("general:\n  initial_date: soon\n  final_date: '1851-01-01'\n", "initial_date is 'soon'"),
        ("general:\n  initial_date: '1851-01-01'\n  final_date: '1851-01-01'\n", "not after"),
    ],
)
def test_run_years_that_cannot_be_read_say_why(tmp_path, text, message):
    with pytest.raises(ValueError, match=message):
        run_years(config_file(tmp_path, text))


def test_input_years_come_from_the_configuration_when_the_run_file_has_none(tmp_path):
    config_file(tmp_path, OIFS_LR + GENERAL)
    path = write_run(
        tmp_path,
        model={"accumulation_period": "1 hour", "finished_config": "pi_finished_config.yaml"},
        input={"directory": "outdata"},
    )
    assert load_run(path).years == (1850, 1850)


def test_a_run_file_without_years_or_configuration_is_refused(tmp_path):
    with pytest.raises(RuleError) as info:
        load_run(write_run(tmp_path, input={"directory": "outdata"}))
    assert info.value.problems == [
        "input.years: missing; give [first, last], or model.finished_config to use the run's dates"
    ]
    config_file(tmp_path, OIFS_LR)  # a configuration without dates
    path = write_run(
        tmp_path, model={"finished_config": "pi_finished_config.yaml"}, input={"directory": "x"}
    )
    with pytest.raises(RuleError, match=r"input\.years: not set, and model\.finished_config: "):
        load_run(path)


def test_years_outside_the_run_are_noticed(tmp_path):
    setup = model(tmp_path, text=OIFS_LR + GENERAL)
    assert years_mismatch(setup, (1850, 1850)) is None
    assert years_mismatch(setup, None) is None
    assert years_mismatch(setup, (1849, 1850)) == (
        "input.years [1849, 1850] reach outside the run: pi_finished_config.yaml says "
        "1850..1850 (general.initial_date .. final_date)"
    )
    with pytest.warns(ConfigMismatchWarning, match="reach outside the run"):
        warn_on_mismatch(setup, (1850, 1851))

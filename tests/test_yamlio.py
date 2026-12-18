"""The YAML reader follows YAML 1.2's core scalars and refuses repeated keys."""

import pytest
import yaml

from toypycmor.rules.yamlio import read_yaml


def read(tmp_path, text):
    path = tmp_path / "f.yaml"
    path.write_text(text)
    return read_yaml(path)


def test_only_true_and_false_are_booleans(tmp_path):
    data = read(tmp_path, "a: [true, false, True, no, yes, on, off, n, y]")
    assert data["a"] == [True, False, True, "no", "yes", "on", "off", "n", "y"]


def test_numbers_are_plain_numbers(tmp_path):
    data = read(tmp_path, "a: [12, -3, 1.5, .5, 1e3, 2.5E-2, 0]")
    assert data["a"] == [12, -3, 1.5, 0.5, 1000.0, 0.025, 0]
    assert [type(v) for v in data["a"]] == [int, int, float, float, float, float, int]


def test_look_alikes_stay_text(tmp_path):
    data = read(tmp_path, "a: [1:30, 010, 0x1F, 1_000, 2000-01-01, 1.2.3, '1', 10u, 2t]")
    assert data["a"] == ["1:30", "010", "0x1F", "1_000", "2000-01-01", "1.2.3", "1", "10u", "2t"]


def test_null_and_empty(tmp_path):
    assert read(tmp_path, "a: ~\nb: null\nc:\n") == {"a": None, "b": None, "c": None}


def test_step_names_with_a_colon(tmp_path):
    data = read(tmp_path, "s:\n  - awiesm3.steps:xios_time\n  - awiesm3.steps:xios_time: {a: 1}\n")
    assert data["s"] == ["awiesm3.steps:xios_time", {"awiesm3.steps:xios_time": {"a": 1}}]


def test_a_repeated_key_is_an_error_naming_the_line(tmp_path):
    with pytest.raises(yaml.YAMLError, match=r"duplicate key 'a'(.|\n)*line 3"):
        read(tmp_path, "a: 1\nb: 2\na: 3\n")


def test_a_repeated_key_in_a_nested_mapping(tmp_path):
    with pytest.raises(yaml.YAMLError, match="duplicate key 'x'"):
        read(tmp_path, "m:\n  x: 1\n  x: 2\n")


def test_a_percent_sign_must_be_quoted(tmp_path):
    with pytest.raises(yaml.YAMLError):
        read(tmp_path, "units: %\n")
    assert read(tmp_path, "units: '%'\n") == {"units": "%"}

"""The shared reader: YAML values into frozen dataclasses, every problem with its path."""

from dataclasses import dataclass
from typing import Any

from toypycmor import schema


@dataclass(frozen=True)
class Inner:
    units: str
    factor: float = 1.0


@dataclass(frozen=True)
class Outer:
    name: str
    inner: Inner | None = None
    years: tuple[int, ...] | None = None
    raw: Any = None


def read(value):
    problems: list[str] = []
    return schema.parse(Outer, value, "top", problems), problems


def test_a_good_mapping_becomes_the_dataclass():
    got, problems = read({"name": "a", "inner": {"units": "K", "factor": 2}, "years": [1, 2]})
    assert problems == []
    assert got == Outer("a", Inner("K", 2.0), (1, 2))  # a whole number is fine for a float


def test_every_problem_is_reported_with_its_path():
    got, problems = read({"inner": {"unit": "K"}, "years": [2000, True], "nme": 1})
    assert got is None
    assert problems == [
        "top.name: missing",
        "top.inner.units: missing",
        "top.inner.unit: unknown key; did you mean 'units'?",
        "top.years[2]: expected int, got bool True",
        "top.nme: unknown key; did you mean 'name'?",
    ]


def test_an_unknown_key_without_a_close_match_lists_the_known_ones():
    _, problems = read({"name": "a", "zzz": 1})
    assert problems == ["top.zzz: unknown key (known: inner, name, raw, years)"]


def test_a_number_where_text_belongs_gets_a_hint():
    _, problems = read({"name": 1})
    assert problems == [
        "top.name: expected str, got int 1 "
        "(YAML read it as a number or boolean; put it in quotes to keep it text)"
    ]


def test_any_is_taken_as_it_is():
    got, _ = read({"name": "a", "raw": {"steps": [1, "x"]}})
    assert got.raw == {"steps": [1, "x"]}


def test_fields_keeps_what_read_cleanly():
    """So a caller can go on checking the rest (a rule's steps when its grid is wrong)."""
    problems: list[str] = []
    found = schema.fields(Outer, {"name": "a", "inner": {"units": 3}, "raw": 5}, "", problems)
    assert found == {"name": "a", "raw": 5}
    assert problems[0].startswith("inner.units: expected str")


def test_not_a_mapping():
    problems: list[str] = []
    assert schema.fields(Outer, [1], "", problems) is None
    assert problems == ["(top level): expected a mapping, got list [1]"]

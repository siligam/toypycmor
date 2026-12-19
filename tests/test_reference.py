"""docs/reference.md is generated from the registries and must match them."""

from pathlib import Path

from toypycmor.checks import CHECKS
from toypycmor.reference import render
from toypycmor.steps.builtin import BUILTIN

REFERENCE = Path(__file__).parents[1] / "docs" / "reference.md"


def test_reference_is_up_to_date():
    assert REFERENCE.read_text() == render(), (
        "docs/reference.md is out of date: uv run python -m toypycmor.reference > docs/reference.md"
    )


def test_every_check_and_step_has_a_section_and_a_description():
    text = render()
    for name in [*CHECKS, *BUILTIN]:
        assert f"\n### {name}\n" in text
    assert all(c.description for c in CHECKS.values())
    assert all(s.description for s in BUILTIN.values())


def test_check_sections_name_the_steps_that_provide_and_invalidate_them():
    text = render()
    section = text.split("\n### units_correct\n", 1)[1].split("\n### ", 1)[0]
    assert "- provided by: `convert_units`" in section
    assert "- invalidated by: `deaccumulate`, `scale_by`" in section

"""The reference of checks and built-in steps, generated from the registries.

``docs/reference.md`` is this module's output, and ``tests/test_reference.py`` fails when the two
differ. After adding or changing a check or a step, write it again::

    uv run python -m toypycmor.reference > docs/reference.md
"""

import dataclasses
import re
from collections.abc import Iterable
from pathlib import Path

from toypycmor.checks import CHECKS, Check
from toypycmor.checks.registry import Scope
from toypycmor.steps import Step
from toypycmor.steps.builtin import BUILTIN

_PACKAGE = Path(__file__).parent
_SCOPES: dict[Scope, str] = {
    "input": "expectations about the raw data, checked before any step",
    "output": "what the written file must satisfy, checked after every step",
    "file": "only on the written file, checked when it is reopened",
}
_KINDS = {
    "metadata": "leaves the data variable's values alone",
    "data": "may change the values, and stays lazy",
    "describe": "leaves the values alone and describes the final result; belongs at the end",
}


def _source(function: object) -> str:
    code = getattr(function, "__code__", None)
    if code is None:
        return "?"
    return f"src/toypycmor/{Path(code.co_filename).relative_to(_PACKAGE).as_posix()}"


def _names(names: Iterable[str]) -> str:
    listed = sorted(names)
    return ", ".join(f"`{n}`" for n in listed) if listed else "-"


def _applies(check: Check) -> str:
    name = getattr(check.applies, "__name__", "")
    if name == "_always":
        return "always"
    helper = f" (`{name}`)" if name and name != "<lambda>" else ""
    return f"only when the contract needs it{helper}; otherwise the result is `na`"


def _type(annotation: object) -> str:
    """``tuple[Term, ...]``, not ``tuple[toypycmor.steps.builtin.Term, ...]`` or ``tuple``."""
    if isinstance(annotation, type) and not getattr(annotation, "__args__", None):
        return annotation.__name__
    return re.sub(r"\b(?:\w+\.)+(\w+)", r"\1", str(annotation))


def _parameters(step: Step) -> list[str]:
    params = step.params
    if params is None or not dataclasses.is_dataclass(params):  # @step makes sure it is one
        return ["- parameters: none"]
    lines = [f"- parameters (`{params.__name__}`):"]
    doc = " ".join((params.__doc__ or "").split())
    if doc and not doc.startswith(f"{params.__name__}("):  # dataclass writes one if none given
        lines[0] += f" {doc}"
    for field in dataclasses.fields(params):
        kind = _type(field.type)
        if field.default is not dataclasses.MISSING:
            default = f", default `{field.default!r}`"
        elif field.default_factory is not dataclasses.MISSING:
            default = ", has a default"
        else:
            default = ", required"
        lines.append(f"  - `{field.name}`: `{kind}`{default}")
    return lines


def _check_section(check: Check, steps: list[Step]) -> list[str]:
    def by(attribute: str) -> str:
        return _names(s.name for s in steps if check.name in getattr(s, attribute))

    return [
        f"### {check.name}",
        "",
        check.description,
        "",
        f"- scope: {check.scope}",
        f"- applies: {_applies(check)}",
        f"- provided by: {by('provides')}",
        f"- invalidated by: {by('invalidates')}",
        f"- required by: {by('requires')}",
        f"- source: `{_source(check.function)}`",
        "",
    ]


def _step_section(step: Step) -> list[str]:
    return [
        f"### {step.name}",
        "",
        step.description,
        "",
        f"- kind: {step.kind}",
        f"- requires: {_names(step.requires)}",
        f"- provides: {_names(step.provides)}",
        f"- invalidates: {_names(step.invalidates)}",
        *_parameters(step),
        f"- source: `{_source(step.function)}`",
        "",
    ]


def render() -> str:
    """docs/reference.md as it should be."""
    checks = sorted(CHECKS.values(), key=lambda c: c.name)
    steps = sorted(BUILTIN.values(), key=lambda s: s.name)
    lines = [
        "# Reference: checks and built-in steps",
        "",
        "Generated from the registries: don't edit by hand. After changing a check or a step, run",
        "`uv run python -m toypycmor.reference > docs/reference.md`; `tests/test_reference.py`",
        "fails until you do. Model steps (`module:function` in a rule) live with the model, for",
        "AWI-ESM3 in `examples/awiesm3/awiesm3/steps.py`. How checks and steps work: DESIGN.md.",
        "",
        "## Overview",
        "",
        "| Check | Scope | Passes when |",
        "|-------|-------|-------------|",
        *(f"| `{c.name}` | {c.scope} | {c.description} |" for c in checks),
        "",
        "| Step | Kind | What it does |",
        "|------|------|--------------|",
        *(f"| `{s.name}` | {s.kind} | {s.description} |" for s in steps),
        "",
        "Scopes: " + "; ".join(f"`{k}` {v}" for k, v in _SCOPES.items()) + ".",
        "",
        "Kinds: " + "; ".join(f"`{k}` {v}" for k, v in _KINDS.items()) + ".",
        "",
        "## Checks",
        "",
    ]
    for check in checks:
        lines += _check_section(check, steps)
    lines += ["## Steps", ""]
    for step in steps:
        lines += _step_section(step)
    return "\n".join(lines).rstrip("\n") + "\n"


if __name__ == "__main__":
    print(render(), end="")

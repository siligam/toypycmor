"""The reference of run file and rule set keys, checks and built-in steps, generated from the code.

The keys come from the dataclasses the loader reads the files into (``rules/load.py``), with the
docstring under each field; checks and steps come from their registries. ``docs/reference.md`` is
this module's output, and ``tests/test_reference.py`` fails when the two differ. After changing a
key, a check or a step, write it again::

    uv run python -m toypycmor.reference > docs/reference.md
"""

import ast
import dataclasses
import inspect
import re
import types
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Union, get_args, get_origin, get_type_hints

from toypycmor.checks import CHECKS, Check
from toypycmor.checks.registry import Scope
from toypycmor.contract import OutputIdentity, Processing

# The file sections are private to the loader; this is the one other place that reads them.
from toypycmor.rules.load import (
    _GridSection,
    _InputEntry,
    _InputSection,
    _ModelSection,
    _OutputSection,
    _RuleEntry,
    _RuleSetFile,
    _RunFile,
)
from toypycmor.steps import Step
from toypycmor.steps.builtin import BUILTIN

_PACKAGE = Path(__file__).parent
_SCOPES: dict[Scope, str] = {
    "input": "expectations about the raw data, checked before any step",
    "output": "what the written file must satisfy, checked after every step",
    "file": "only on the written file, checked when it is reopened",
}
_RUN_FILE: list[tuple[str, Any]] = [  # dataclasses
    ("(top level)", _RunFile),
    ("identity", OutputIdentity),
    ("model", _ModelSection),
    ("input", _InputSection),
    ("output", _OutputSection),
]
_RULE_SET: list[tuple[str, Any]] = [
    ("(top level)", _RuleSetFile),
    ("grid", _GridSection),
    ("rules.<name>", _RuleEntry),
    ("rules.<name>.inputs.<input>", _InputEntry),
    ("rules.<name>.processing", Processing),
]
# Fields the loader reads itself (typed Any) have their own spelling; it is named here.
_SHAPES = {
    "grid": "mapping",
    "fragments": "mapping",
    "rules": "mapping",
    "inputs": "mapping or list",
    "steps": "list",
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


def field_docs(cls: type) -> dict[str, str]:
    """The docstring under each field of a dataclass, as one line of Markdown."""
    tree = ast.parse(inspect.cleandoc("\n" + inspect.getsource(cls)))
    body = tree.body[0].body if isinstance(tree.body[0], ast.ClassDef) else []
    docs = {}
    for field, after in zip(body, [*body[1:], None], strict=True):
        if (
            isinstance(field, ast.AnnAssign)
            and isinstance(field.target, ast.Name)
            and isinstance(after, ast.Expr)
            and isinstance(after.value, ast.Constant)
            and isinstance(after.value.value, str)
        ):
            text = " ".join(after.value.value.split())
            docs[field.target.id] = re.sub(r"``([^`]+)``", r"`\1`", text)
    return docs


def _key_type(name: str, annotation: object) -> str:
    if annotation is Any:
        return _SHAPES[name]  # a KeyError here: name the shape of the new field in _SHAPES
    if get_origin(annotation) in (Union, types.UnionType):
        (annotation,) = [a for a in get_args(annotation) if a is not type(None)]
    if get_origin(annotation) is tuple:
        return f"list of {_type(get_args(annotation)[0])}"
    if dataclasses.is_dataclass(annotation):
        return "mapping"
    return _type(annotation)


def _default(field: dataclasses.Field) -> str:
    if field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING:
        return "**required**"
    if field.default is None:
        return "-"
    if field.default == "":
        return "empty"
    return f"`{field.default}`"


def _key_section(where: str, cls: Any) -> list[str]:
    hints = get_type_hints(cls)
    docs = field_docs(cls)
    return [
        f"### `{where}`" if where != "(top level)" else "### Top level",
        "",
        "| Key | Type | Default | What it is |",
        "|-----|------|---------|------------|",
        *(
            f"| `{f.name}` | {_key_type(f.name, hints[f.name])} | {_default(f)} | "
            f"{docs.get(f.name, '')} |"
            for f in dataclasses.fields(cls)
        ),
        "",
    ]


def key_sections() -> list[tuple[str, Any]]:
    """Every section of the run file and the rule set, for the test that each key has a text."""
    return [*_RUN_FILE, *_RULE_SET]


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
        "# Reference: run files, rule sets, checks and built-in steps",
        "",
        "Generated from the code: don't edit by hand. After changing a key, a check or a step, run",
        "`uv run python -m toypycmor.reference > docs/reference.md`; `tests/test_reference.py`",
        "fails until you do. Model steps (`module:function` in a rule) live with the model, for",
        "AWI-ESM3 in `examples/awiesm3/awiesm3/steps.py`. How it all works: DESIGN.md; a walk",
        "through the examples: docs/tutorial.md.",
        "",
        "## Run file",
        "",
        "What changes with every run. Paths are relative to the run file. Unknown keys are errors,",
        "and every problem in a file is reported at once, with the path of its key.",
        "",
    ]
    for where, cls in _RUN_FILE:
        lines += _key_section(where, cls)
    lines += [
        "## Rule set",
        "",
        "What stays the same for a model setup: a file named by the run file's `rule_set`, or the",
        "same keys written in the run file. Step parameters are listed with each step under Steps.",
        "",
    ]
    for where, cls in _RULE_SET:
        lines += _key_section(where, cls)
    lines += [
        "## Checks",
        "",
        "Scopes: " + "; ".join(f"`{k}` {v}" for k, v in _SCOPES.items()) + ".",
        "",
        "| Check | Scope | Passes when |",
        "|-------|-------|-------------|",
        *(f"| `{c.name}` | {c.scope} | {c.description} |" for c in checks),
        "",
    ]
    for check in checks:
        lines += _check_section(check, steps)
    lines += [
        "## Steps",
        "",
        "Kinds: " + "; ".join(f"`{k}` {v}" for k, v in _KINDS.items()) + ".",
        "",
        "| Step | Kind | What it does |",
        "|------|------|--------------|",
        *(f"| `{s.name}` | {s.kind} | {s.description} |" for s in steps),
        "",
    ]
    for step in steps:
        lines += _step_section(step)
    return "\n".join(lines).rstrip("\n") + "\n"


if __name__ == "__main__":
    print(render(), end="")

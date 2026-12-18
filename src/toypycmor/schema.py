"""Read YAML values into frozen dataclasses, field by field, collecting every problem.

Used for the run file and rule set sections and for step parameters, so both report mistakes
the same way: the path of the field, "did you mean" for an unknown key, and a hint when YAML
read a value as a number or boolean that was meant as text.

Supported field types: ``str``, ``int``, ``float`` (whole numbers accepted), ``bool``,
``X | None``, ``tuple[X, ...]``, nested dataclasses, and ``Any`` (taken as it is, for parts the
caller reads itself). A schema may define a classmethod ``parse(value, where, problems)`` to
read itself in its own spelling (``linear_combination: {tisr: 1, tsr: -1}``).
"""

import dataclasses
import difflib
import types
from collections.abc import Mapping
from typing import Any, Union, get_args, get_origin, get_type_hints


def path(where: str, key: object) -> str:
    """``where.key``, or whichever of the two is given."""
    key = str(key)
    return f"{where}.{key}" if where and key else where or key


def problem(problems: list[str], where: str, message: str) -> None:
    problems.append(f"{where or '(top level)'}: {message}")


def _type_name(tp: Any) -> str:
    return getattr(tp, "__name__", None) or str(tp)


def _convert(tp: Any, value: Any, where: str, problems: list[str]) -> Any:
    if tp is Any:
        return value
    origin = get_origin(tp)
    if origin in (Union, types.UnionType):
        options = [a for a in get_args(tp) if a is not type(None)]
        if len(options) != 1:
            raise TypeError(f"unsupported field type {tp}")
        return _convert(options[0], value, where, problems)
    if dataclasses.is_dataclass(tp):
        return parse(tp, value, where, problems)
    if origin is tuple:
        args = get_args(tp)
        if len(args) != 2 or args[1] is not Ellipsis:
            raise TypeError(f"unsupported field type {tp}; use tuple[X, ...]")
        if not isinstance(value, (list, tuple)):
            problem(problems, where, f"expected a list, got {type(value).__name__} {value!r}")
            return None
        before = len(problems)
        items = tuple(
            _convert(args[0], v, f"{where}[{i}]", problems) for i, v in enumerate(value, start=1)
        )
        return None if len(problems) > before else items
    if tp is float and isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    if tp in (str, int, float, bool):
        if isinstance(value, tp) and not (tp in (int, float) and isinstance(value, bool)):
            return value
        hint = ""
        if tp is str and isinstance(value, (bool, int, float)):
            hint = " (YAML read it as a number or boolean; put it in quotes to keep it text)"
        got = f"{type(value).__name__} {value!r}"
        problem(problems, where, f"expected {_type_name(tp)}, got {got}{hint}")
        return None
    raise TypeError(f"unsupported field type {tp}")


def fields(schema: Any, value: Any, where: str, problems: list[str]) -> dict[str, Any] | None:
    """The fields of ``schema`` read from the mapping ``value``: those that read cleanly.

    Problems go to ``problems``, all of them, with their paths: missing fields, wrong types,
    unknown keys. ``None`` only if ``value`` isn't a mapping. Use this where the caller goes
    on reading the parts it can (a rule with one bad field still has its steps checked).
    """
    if not isinstance(value, Mapping):
        problem(problems, where, f"expected a mapping, got {type(value).__name__} {value!r}")
        return None
    hints = get_type_hints(schema)
    known = {f.name: f for f in dataclasses.fields(schema)}
    found: dict[str, Any] = {}
    for name, field in known.items():
        if name in value:
            before = len(problems)
            converted = _convert(hints[name], value[name], path(where, name), problems)
            if len(problems) == before:
                found[name] = converted
        elif field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING:
            problem(problems, path(where, name), "missing")
    for key in value:
        if key not in known:
            close = difflib.get_close_matches(str(key), sorted(known), n=1)
            if close:
                hint = f"; did you mean {close[0]!r}?"
            else:
                hint = f" (known: {', '.join(sorted(known))})" if known else " (takes none)"
            problem(problems, path(where, key), f"unknown key{hint}")
    return found


def parse(schema: Any, value: Any, where: str, problems: list[str]) -> Any:
    """``schema`` built from the mapping ``value``, or ``None`` if anything was wrong."""
    custom = getattr(schema, "parse", None)
    if custom is not None:
        return custom(value, where, problems)
    before = len(problems)
    found = fields(schema, value, where, problems)
    if found is None or len(problems) > before:
        return None
    return schema(**found)

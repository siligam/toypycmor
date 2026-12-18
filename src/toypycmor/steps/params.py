"""Step parameters: a frozen dataclass per step, filled from the rule's YAML.

Supported field types: ``str``, ``int``, ``float`` (whole numbers accepted), ``bool``,
``X | None``, nested dataclasses and ``tuple[X, ...]`` of any of these. Unknown keys are
errors. A schema may define a classmethod ``parse(value, where, problems)`` to read the
parameters in its own spelling, and ``problems(self, contract) -> list[str]`` for checks that
need the contract (an input name that must exist in the rule).
"""

import dataclasses
import difflib
import types
from collections.abc import Mapping
from typing import Any, Union, get_args, get_origin, get_type_hints


def _type_name(tp: Any) -> str:
    return getattr(tp, "__name__", None) or str(tp)


def _convert(tp: Any, value: Any, where: str, problems: list[str]) -> Any:
    origin = get_origin(tp)
    if origin in (Union, types.UnionType):
        options = [a for a in get_args(tp) if a is not type(None)]
        if len(options) != 1:
            raise TypeError(f"unsupported parameter type {tp}")
        return _convert(options[0], value, where, problems)
    if dataclasses.is_dataclass(tp):
        return parse_params(tp, value, where, problems)
    if origin is tuple:
        args = get_args(tp)
        if len(args) != 2 or args[1] is not Ellipsis:
            raise TypeError(f"unsupported parameter type {tp}; use tuple[X, ...]")
        if not isinstance(value, (list, tuple)):
            problems.append(f"{where}: expected an array, got {type(value).__name__} {value!r}")
            return None
        return tuple(
            _convert(args[0], v, f"{where}[{i}]", problems) for i, v in enumerate(value, start=1)
        )
    if tp is float and isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    if tp in (str, int, float, bool):
        if isinstance(value, tp) and not (tp is int and isinstance(value, bool)):
            return value
        problems.append(f"{where}: expected {_type_name(tp)}, got {type(value).__name__} {value!r}")
        return None
    raise TypeError(f"unsupported parameter type {tp}")


def parse_params(schema: Any, value: Any, where: str, problems: list[str]) -> Any:
    """Build ``schema`` from a YAML mapping, appending problems (with field paths) to ``problems``.

    Returns ``None`` if anything was wrong.
    """
    custom = getattr(schema, "parse", None)
    if custom is not None:  # a schema with its own spelling, e.g. linear_combination: {a: 1, b: -1}
        return custom(value, where, problems)
    if not isinstance(value, Mapping):
        problems.append(f"{where}: expected a mapping, got {type(value).__name__}")
        return None
    hints = get_type_hints(schema)
    fields = {f.name: f for f in dataclasses.fields(schema)}
    before = len(problems)
    kwargs = {}
    for name, field in fields.items():
        path = f"{where}.{name}" if where else name
        if name in value:
            kwargs[name] = _convert(hints[name], value[name], path, problems)
        elif field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING:
            problems.append(f"{path}: missing")
    for key in value:
        if key not in fields:
            close = difflib.get_close_matches(key, sorted(fields), n=1)
            hint = f"; did you mean {close[0]!r}?" if close else ""
            known = f" (parameters: {', '.join(sorted(fields))})" if fields else ""
            path = f"{where}.{key}" if where else key
            problems.append(f"{path}: unknown parameter{hint or known}")
    if len(problems) > before:
        return None
    return schema(**kwargs)

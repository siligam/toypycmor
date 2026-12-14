"""Steps: plain functions that declare what they need and what they change, by check name.

::

    @step(requires={"units_known"}, provides={"units_correct"}, kind="data")
    def convert_units(ds, contract): ...

- ``requires``: checks that must hold before the step runs.
- ``provides``: checks that hold after it (it makes them true, or keeps them true).
- ``invalidates``: checks it breaks on purpose (a time mean drops the time bounds). They must be
  provided again by a later step.
- ``kind``: ``metadata`` steps leave the data variable's values alone; ``data`` steps may change
  them and must stay lazy; ``describe`` steps leave the values alone too and describe the final
  result (bounds, coordinates, attributes from the table), so they belong at the end of the list.
- ``params``: a frozen dataclass for the step's parameters from the rule, or ``None``.

A step with parameters is called ``f(ds, contract, params)``, without ``f(ds, contract)``.
Built-in steps are listed in ``toypycmor.steps.builtin``; model steps live in any importable
module and are named ``module:function`` in the rule.
"""

import difflib
import importlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, is_dataclass
from typing import Any, Literal

import xarray as xr

from toypycmor.checks import get_check
from toypycmor.contract import Contract

Kind = Literal["metadata", "data", "describe"]


class StepError(RuntimeError):
    """A step can't do its job on this data. The message says why."""


@dataclass(frozen=True)
class Step:
    name: str
    function: Callable[..., xr.Dataset]
    requires: frozenset[str]
    provides: frozenset[str]
    invalidates: frozenset[str]
    kind: Kind
    params: type | None
    description: str

    def __call__(self, ds: xr.Dataset, contract: Contract, params: Any = None) -> xr.Dataset:
        if self.params is None:
            return self.function(ds, contract)
        return self.function(ds, contract, params)


def step(
    *,
    requires: Iterable[str] = (),
    provides: Iterable[str] = (),
    invalidates: Iterable[str] = (),
    kind: Kind,
    params: type | None = None,
    name: str | None = None,
) -> Callable[[Callable[..., xr.Dataset]], Step]:
    """Make a function a step. Check names are verified here, when the module is imported."""

    def make(function: Callable[..., xr.Dataset]) -> Step:
        sets = {
            "requires": frozenset(requires),
            "provides": frozenset(provides),
            "invalidates": frozenset(invalidates),
        }
        for names in sets.values():
            for check_name in names:
                get_check(check_name)  # raises UnknownCheckError with the known names
        both = sets["provides"] & sets["invalidates"]
        if both:
            raise ValueError(f"a step can't both provide and invalidate {sorted(both)}")
        if kind not in ("metadata", "data", "describe"):
            raise ValueError(f"kind must be 'metadata', 'data' or 'describe', not {kind!r}")
        if params is not None and not is_dataclass(params):
            raise TypeError("params must be a dataclass")
        doc = (function.__doc__ or "").strip().splitlines()
        return Step(
            name=name or getattr(function, "__name__", repr(function)),
            function=function,
            kind=kind,
            params=params,
            description=doc[0] if doc else "",
            **sets,
        )

    return make


def resolve_step(name: str) -> Step:
    """A built-in step by name, or a model step as ``module:function``.

    Raises ``LookupError`` with a message for the rule's author.
    """
    if ":" in name:
        module_name, _, attr = name.partition(":")
        try:
            module = importlib.import_module(module_name)
        except ImportError as err:
            raise LookupError(f"can't import module {module_name!r}: {err}") from err
        found = getattr(module, attr, None)
        if found is None:
            raise LookupError(f"module {module_name!r} has no {attr!r}")
        if not isinstance(found, Step):
            raise LookupError(f"{name!r} is not a step (decorate it with @step)")
        return found
    from toypycmor.steps.builtin import BUILTIN

    if name in BUILTIN:
        return BUILTIN[name]
    close = difflib.get_close_matches(name, sorted(BUILTIN), n=1)
    hint = (
        f"did you mean {close[0]!r}?" if close else f"built-in steps: {', '.join(sorted(BUILTIN))}"
    )
    raise LookupError(f"no step {name!r}; {hint}")

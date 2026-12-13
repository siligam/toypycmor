"""One global registry of checks.

A check is a plain function ``(ds, contract) -> CheckResult``. Every registered check runs
against every contract; a check that doesn't apply returns ``na``. That keeps the set of check
names fixed, so steps can name them in ``requires``/``provides``/``invalidates``.

Scope ``input`` checks are expectations about the raw data (run before any step); scope
``output`` checks are what the written file must satisfy; ``file`` checks only make sense on a
written file (global attributes) and run when it is reopened.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Literal

import xarray as xr

from toypycmor.checks.result import CheckReport, CheckResult
from toypycmor.contract import Contract

Scope = Literal["input", "output", "file"]
CheckFunction = Callable[[xr.Dataset, Contract], CheckResult]
Applies = Callable[[Contract], bool]


def _always(contract: Contract) -> bool:
    return True


@dataclass(frozen=True)
class Check:
    name: str
    scope: Scope
    function: CheckFunction
    description: str
    applies: Applies = _always
    """False when the contract alone says the check can only be ``na`` (no vertical levels on
    tas). Pipeline validation doesn't ask steps to provide such checks."""

    def __call__(self, ds: xr.Dataset, contract: Contract) -> CheckResult:
        result = self.function(ds, contract)
        if result.name != self.name:
            raise RuntimeError(f"check {self.name!r} returned a result named {result.name!r}")
        return result


CHECKS: dict[str, Check] = {}


def check(
    name: str, scope: Scope = "output", applies: Applies = _always
) -> Callable[[CheckFunction], CheckFunction]:
    """Register a check under ``name``. Its docstring's first line is its description."""

    def register(function: CheckFunction) -> CheckFunction:
        if name in CHECKS:
            raise ValueError(f"check {name!r} is already registered")
        description = (function.__doc__ or "").strip().splitlines()[0:1]
        CHECKS[name] = Check(name, scope, function, description[0] if description else "", applies)
        return function

    return register


class UnknownCheckError(KeyError):
    pass


def get_check(name: str) -> Check:
    try:
        return CHECKS[name]
    except KeyError:
        raise UnknownCheckError(f"no check named {name!r}; known: {sorted(CHECKS)}") from None


def run_checks(
    ds: xr.Dataset,
    contract: Contract,
    *,
    scope: Scope | None = None,
    names: Iterable[str] | None = None,
) -> CheckReport:
    """Run the named checks (default: all, or all of one scope), sorted by name."""
    if names is None:
        selected = [c for c in CHECKS.values() if scope is None or c.scope == scope]
    else:
        selected = [get_check(n) for n in names]
    return CheckReport(c(ds, contract) for c in sorted(selected, key=lambda c: c.name))

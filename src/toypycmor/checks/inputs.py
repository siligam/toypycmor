"""Input checks: expectations about the raw data. They only check, never change anything.

At validation time (before any data is read) these count as true; at run time they run first,
and a failure stops the run before any step.
"""

import xarray as xr

from toypycmor.checks.registry import check
from toypycmor.checks.result import CheckResult, Status
from toypycmor.contract import Contract
from toypycmor.units import UnitsError, same_units


@check("inputs_present", scope="input")
def inputs_present(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """Every named input's variable is in the raw data."""
    names = [i.variable for i in contract.inputs.values()]
    missing = [n for n in names if n not in ds.data_vars]
    subject = ", ".join(names)
    if missing:
        found = sorted(str(v) for v in ds.data_vars)
        return CheckResult(
            "inputs_present", Status.FAIL, subject, f"missing {missing}; data variables: {found}"
        )
    return CheckResult("inputs_present", Status.PASS, subject)


@check(
    "input_units_match",
    scope="input",
    applies=lambda contract: any(i.units for i in contract.inputs.values()),
)
def input_units_match(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """Inputs with expected units carry those units, or none at all (then the rule's are used).

    Units that mean the same pass (``kelvin`` for ``K``). Different units fail: a value the
    rule expects must never be stamped over what the file says.
    """
    checked, problems, notes = [], [], []
    for item in contract.inputs.values():
        if item.units is None or item.variable not in ds.data_vars:
            continue  # nothing expected, or inputs_present reports it
        checked.append(item.variable)
        have = ds[item.variable].attrs.get("units")
        if have is None:
            notes.append(f"{item.variable!r} has no units; the rule's {item.units!r} will be used")
            continue
        try:
            same = same_units(str(have), item.units)
        except UnitsError as err:
            problems.append(f"{item.variable!r}: {err}")
            continue
        if not same:
            problems.append(
                f"{item.variable!r} says units={have!r}, but the rule expects {item.units!r}"
            )
    if not checked:
        return CheckResult("input_units_match", Status.NA, message="no input with expected units")
    subject = ", ".join(checked)
    if problems:
        return CheckResult("input_units_match", Status.FAIL, subject, "; ".join(problems))
    return CheckResult("input_units_match", Status.PASS, subject, "; ".join(notes))

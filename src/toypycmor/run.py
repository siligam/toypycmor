"""Run a validated pipeline on real data, checking before and after every step.

1. Everything the pipeline assumes of the input is checked first.
2. Before each step, its ``requires`` are checked on the real data.
3. After each step, every output check runs again (they are cheap by construction). Input checks
   describe the raw input and are checked once, at the start: after a rename "``2t`` is
   missing" is expected, not a regression.
   - what the step provides must not fail;
   - a check that passed before and fails now must be one the step declared it invalidates;
     anything else is a regression, named with the step that caused it;
   - a ``metadata`` or ``describe`` step must leave the data alone: the input and output variables
     keep the same Dask graph (or numpy buffer). Nothing is computed to find out.
   - a step that left the dataset exactly as it was (same variables, same data objects, same
     attributes and encodings) is recorded as ``changed_nothing``; ``diagnose`` reports it.
4. At the end, every output check must pass or be ``na``.

The first step with a problem stops the run; ``RunError`` lists its findings.
"""

import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import numpy as np
import xarray as xr

from toypycmor.checks import CHECKS, CheckReport, Finding, Status, run_checks
from toypycmor.checks.roles import output_variable
from toypycmor.contract import Contract
from toypycmor.pipeline import BoundStep, Pipeline
from toypycmor.steps import StepError


class RunError(RuntimeError):
    """The run stopped. ``findings`` say where and why; ``record`` holds the steps that ran."""

    def __init__(self, findings: Iterable[Finding], record: tuple[StepRecord, ...]) -> None:
        self.findings = list(findings)
        self.record = record
        super().__init__("run stopped:\n" + "\n".join(f"  {f}" for f in self.findings))


@dataclass(frozen=True)
class StepRecord:
    label: str
    now_passing: tuple[str, ...]
    invalidated: tuple[str, ...]
    seconds: float
    changed_nothing: bool = False

    def __str__(self) -> str:
        parts = [f"{self.label}: +{', '.join(self.now_passing) or '-'}"]
        if self.invalidated:
            parts.append(f"(invalidated {', '.join(self.invalidated)})")
        if self.changed_nothing:
            parts.append("(changed nothing)")
        return " ".join(parts) + f"  [{self.seconds * 1000:.0f} ms]"


@dataclass(frozen=True)
class RunResult:
    dataset: xr.Dataset
    report: CheckReport
    record: tuple[StepRecord, ...]

    def __str__(self) -> str:
        return "\n".join(str(r) for r in self.record)


def _identity(ds: xr.Dataset, name: str) -> Any:
    """What identifies a variable's values without reading them, or None if unknowable."""
    return _variable_identity(ds[name].variable)


def _variable_identity(var: xr.Variable) -> Any:
    if var.chunks is not None:
        return ("dask", var.data.name)
    data = var._data
    if isinstance(data, np.ndarray):
        return ("numpy", data.__array_interface__["data"][0], data.shape, str(data.dtype))
    return None  # lazily loaded backend array: comparing would read the file


def _same_data(a: xr.Variable, b: xr.Variable) -> bool:
    if a._data is b._data:
        return True
    identity = _variable_identity(a)
    return identity is not None and identity == _variable_identity(b)


def _changed_nothing(before: xr.Dataset, after: xr.Dataset) -> bool:
    """True if ``after`` is ``before`` in every way that can be seen without reading data."""
    if after is before:
        return True
    if set(after.variables) != set(before.variables) or after.attrs != before.attrs:
        return False
    for name, var in before.variables.items():
        new = after.variables[name]
        if new.dims != var.dims or new.attrs != var.attrs or new.encoding != var.encoding:
            return False
        if name in before.xindexes:  # indexes live in memory; assign() rewraps them
            if name not in after.xindexes or not before.xindexes[name].equals(after.xindexes[name]):
                return False
        elif not _same_data(var, new):
            return False
    return True


def _watched(ds: xr.Dataset, contract: Contract) -> set[str]:
    names = {i.variable for i in contract.inputs.values()} | {contract.output_name}
    role = output_variable(ds, contract)
    if role is not None:
        names.add(role)
    return {n for n in names if n in ds.data_vars}


def _failures(report: CheckReport, names: Iterable[str], step: str, why: str) -> list[Finding]:
    return [
        Finding(r.name, r.subject, f"{why}: {r.message}" if r.message else why, step)
        for r in (report[n] for n in sorted(names))
        if r.status is Status.FAIL
    ]


def _run_step(s: BoundStep, ds: xr.Dataset, contract: Contract) -> tuple[xr.Dataset, list[Finding]]:
    before = {n: _identity(ds, n) for n in _watched(ds, contract)}
    try:
        out = s(ds, contract)
    except StepError as err:
        return ds, [Finding("step", s.step.name, str(err), s.label)]
    findings = []
    if s.step.kind in ("metadata", "describe"):
        for name, identity in before.items():
            if identity is None or name not in out.data_vars:
                continue
            if _identity(out, name) != identity:
                findings.append(
                    Finding("kind", name, f"a {s.step.kind} step changed the data values", s.label)
                )
    return out, findings


def run(pipeline: Pipeline, ds: xr.Dataset) -> RunResult:
    contract = pipeline.contract
    record: list[StepRecord] = []

    findings = _failures(
        run_checks(ds, contract, names=sorted(pipeline.assumed)),
        pipeline.assumed,
        "input",
        "assumed of the input",
    )
    if findings:
        raise RunError(findings, ())
    report = run_checks(ds, contract, scope="output")
    since = {name: "the input" for name in report.passed}  # where each passing check came true

    for s in pipeline.steps:
        needed = {n for n in s.step.requires if CHECKS[n].scope == "output"}
        findings = _failures(report, needed, s.label, "required")
        if findings:
            raise RunError(findings, tuple(record))
        start = time.perf_counter()
        before = ds
        ds, findings = _run_step(s, ds, contract)
        seconds = time.perf_counter() - start
        unchanged = not findings and _changed_nothing(before, ds)
        if findings:
            raise RunError(findings, tuple(record))
        after = run_checks(ds, contract, scope="output")
        findings = _failures(after, s.step.provides, s.label, "provided by this step, but fails")
        lost = report.passed - after.passed - s.step.invalidates
        for name in sorted(lost):
            why = f"true since {since[name]}; this step broke it"
            findings += _failures(after, [name], s.label, why)
        if findings:
            raise RunError(findings, tuple(record))
        record.append(
            StepRecord(
                s.label,
                tuple(sorted(after.passed - report.passed)),
                tuple(sorted(s.step.invalidates & (report.passed - after.passed))),
                seconds,
                unchanged,
            )
        )
        for name in after.passed - report.passed:
            since[name] = f"step {s.label}"
        report = after

    findings = [Finding(r.name, r.subject, r.message, "end") for r in report if r.failed]
    if findings:
        raise RunError(findings, tuple(record))
    return RunResult(ds, report, tuple(record))

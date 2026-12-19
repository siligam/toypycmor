"""Validate a rule's step list against its contract, before any data is read.

The checks a list must end with are the contract's applicable checks: every registered check
except those the contract alone rules out (no vertical levels on tas). For each of them:

- a step provides it, or
- no step does, and then it is *assumed of the input*: the raw data must already satisfy it
  (raw XIOS latitudes are already in range). The run checks assumptions before the first step.

Input checks are assumptions too, checked first.

Walking the list in order, a step's ``requires`` must hold at that point: assumed, provided
earlier and not invalidated since, or not applicable. A check a step invalidates must be
provided again later. Everything wrong is reported at once, each with its step.

A list that validates can still be in a risky order. ``Pipeline.advice`` says so, without
refusing the list: a ``describe`` step (bounds, coordinates, attributes from the table) describes
the final result, so a step that comes after one can undo what it set. The list is never
reordered; what runs is what the user wrote.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from toypycmor import cv, schema
from toypycmor.checks import CHECKS, Finding
from toypycmor.contract import Contract
from toypycmor.rules.model import Rule, StepCall
from toypycmor.steps.registry import Step, resolve_step


@dataclass(frozen=True)
class BoundStep:
    """A step from the list with its parsed parameters."""

    step: Step
    params: Any
    position: int
    fragment: str | None = None

    @property
    def label(self) -> str:
        suffix = f" ({self.fragment})" if self.fragment else ""
        return f"{self.position} {self.step.name}{suffix}"

    def __call__(self, ds: Any, contract: Contract) -> Any:
        return self.step(ds, contract, self.params)


@dataclass(frozen=True)
class Pipeline:
    contract: Contract
    steps: tuple[BoundStep, ...]
    assumed: frozenset[str]
    """Checks the input must already satisfy: input checks and output checks no step provides."""
    not_applicable: frozenset[str]
    advice: tuple[Finding, ...] = ()
    """Order problems that don't stop the list: steps after the describing steps."""

    def __str__(self) -> str:
        lines = [f"pipeline for {self.contract.compound_name}:"]
        for s in self.steps:
            lines.append(f"  {s.label}: provides {', '.join(sorted(s.step.provides)) or '-'}")
            if s.step.invalidates:
                lines.append(f"      invalidates {', '.join(sorted(s.step.invalidates))}")
        lines.append(f"  assumed of the input: {', '.join(sorted(self.assumed))}")
        if self.not_applicable:
            lines.append(f"  not applicable: {', '.join(sorted(self.not_applicable))}")
        lines += [f"  advice: {f}" for f in self.advice]
        return "\n".join(lines)


class PipelineError(ValueError):
    """The step list can't work. ``findings`` names each problem and its step."""

    def __init__(self, what: str, findings: Iterable[Finding]) -> None:
        self.findings = list(findings)
        super().__init__(what + ":\n" + "\n".join(f"  {f}" for f in self.findings))


def _bind(call: StepCall, contract: Contract, findings: list[Finding]) -> BoundStep | None:
    where = f"{call.position} {call.name}" + (f" ({call.fragment})" if call.fragment else "")
    try:
        found = resolve_step(call.name)
    except LookupError as err:
        findings.append(Finding("step", call.name, str(err), where))
        return None
    problems: list[str] = []
    if found.params is None:
        problems += [f"{key}: {found.name} takes no parameters" for key in call.params]
        params = None
    else:
        params = schema.parse(found.params, call.params, "", problems)
        check_params = getattr(params, "problems", None)
        if params is not None and check_params is not None:
            problems += check_params(contract)
    for problem in problems:
        findings.append(Finding("parameters", found.name, problem, where))
    return None if problems else BoundStep(found, params, call.position, call.fragment)


NO_STEPS = "no steps yet (a draft): diagnose lists what the input still lacks"


def validate(contract: Contract, calls: Sequence[StepCall], *, draft: bool = False) -> Pipeline:
    """Check ``calls`` against ``contract``; return the bound pipeline or raise
    ``PipelineError`` listing every problem. ``draft`` accepts an empty list: every output
    check is then assumed of the input (what ``diagnose`` shows for a rule without steps)."""
    findings: list[Finding] = []
    bound = [_bind(call, contract, findings) for call in calls]
    if not calls and not draft:
        findings.append(Finding("steps", "", NO_STEPS))
    frequency = contract.variable.frequency
    if frequency not in cv.FILE_NAME_FREQUENCIES:
        writable = ", ".join(cv.FILE_NAME_FREQUENCIES)
        message = f"toypycmor writes {writable} only; this compound name asks for {frequency!r}"
        findings.append(Finding("frequency", str(contract.compound_name), message))
    if findings:
        raise PipelineError(f"steps for {contract.compound_name}", findings)
    steps = [b for b in bound if b is not None]

    not_applicable = frozenset(n for n, c in CHECKS.items() if not c.applies(contract))
    target = {n for n, c in CHECKS.items() if c.scope == "output"} - not_applicable
    provided_by = {n: [s for s in steps if n in s.step.provides] for n in CHECKS}
    inputs = {n for n, c in CHECKS.items() if c.scope == "input"}
    assumed = frozenset(inputs | {n for n in target if not provided_by[n]})

    holds = set(assumed) | not_applicable
    broken: dict[str, BoundStep] = {}  # check -> step that invalidated it last
    for s in steps:
        for need in sorted(s.step.requires - holds):
            findings.append(
                Finding(need, s.step.name, _why_missing(need, s, steps, broken), s.label)
            )
        holds -= s.step.invalidates
        for name in s.step.invalidates:
            broken[name] = s
        holds |= s.step.provides
        for name in s.step.provides:
            broken.pop(name, None)
    for name, s in sorted(broken.items()):
        if name in target:
            findings.append(
                Finding(name, s.step.name, "invalidated here and not provided again", s.label)
            )
    if findings:
        raise PipelineError(f"steps for {contract.compound_name}", findings)
    return Pipeline(contract, tuple(steps), assumed, not_applicable, _order_advice(steps))


def _order_advice(steps: list[BoundStep]) -> tuple[Finding, ...]:
    """A step that isn't a ``describe`` step, after one: it can undo what that step set."""
    advice = []
    described: list[BoundStep] = []
    for s in steps:
        if s.step.kind == "describe":
            described.append(s)
            continue
        if not described:
            continue
        first = described[0]
        message = (
            f"runs after the describing step {first.label}; describing steps belong at the end, "
            f"after every step that changes the data or its structure: move it before {first.label}"
        )
        advice.append(Finding("order", s.step.name, message, s.label))
    return tuple(advice)


def _why_missing(
    need: str, at: BoundStep, steps: list[BoundStep], broken: dict[str, BoundStep]
) -> str:
    if need in broken:
        by = broken[need]
        return f"required, but step {by.label} invalidated it and nothing provides it again before"
    later = [s.label for s in steps if s.position > at.position and need in s.step.provides]
    if later:
        return f"required, but only provided later, by step {later[0]}; move that step earlier"
    return "required, but no earlier step provides it"


def validate_rule(rule: Rule, contract: Contract) -> Pipeline:
    """``validate`` with the rule's file and name in the error."""
    try:
        return validate(contract, rule.steps)
    except PipelineError as err:
        where = f"rule {rule.name!r}" + (f" ({rule.source})" if rule.source else "")
        raise PipelineError(where, err.findings) from None

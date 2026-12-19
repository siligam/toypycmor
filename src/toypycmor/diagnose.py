"""Diagnose a rule against real input: everything ``cmorize`` would find, without writing.

``cmorize`` stops at the first stage that fails. ``diagnose`` goes through every stage it can and
reports each one, so a new rule can be fixed in one pass instead of one error at a time:

1. **rule**: the step list validates (steps exist, parameters, requires/provides/invalidates).
   A rule without steps is a draft: it fails here, but the run still checks the input against
   every output check, which lists what the steps must do.
2. **vocabulary**: the identity, grid label and compound name against the CMIP7 vocabularies.
3. **inputs**: each named input on its own (files, variable, units, years, gaps), then the merge.
   It also says what each input looks like, which is what to compare with the rule.
4. **run**: the steps on the lazy data, with every per-step check; where it stops and why.
   Steps the rule wrote itself that changed nothing are named (shared fragments are left out:
   their steps are meant to do nothing for some variables). If the run stops, each later step
   is tried once in front of the failing one; a move that makes the run pass is suggested. The
   rule itself is never changed. A check the input was assumed to meet and doesn't gets the
   steps that provide it (built-ins and the steps the rule set uses). After a good run, chunk
   hints for the write's memory (``toypycmor.memory``), from the lazy graph: which input chunks
   each output chunk needs, and warnings for the patterns that run out of memory (all input at
   once, fan-out, a computed output, very large chunks).

A failed rule or input stage skips the run (there is nothing to run); a vocabulary problem
doesn't. Nothing is written, so the checks on the written file are not part of the report.
"""

import dataclasses
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

import numpy as np
import xarray as xr

from toypycmor import cv
from toypycmor.checks import CHECKS, Finding, run_checks
from toypycmor.contract import Contract, Input
from toypycmor.esmtools import mismatches
from toypycmor.memory import ChunkHints, chunk_hints
from toypycmor.pipeline import NO_STEPS, Pipeline, PipelineError, validate
from toypycmor.rules import Rule, RunConfig, StepCall
from toypycmor.run import RunError, StepRecord, run
from toypycmor.sources import (
    TIME_STEPS,
    InputError,
    _time_dim,
    input_frequency,
    load_units_table,
    merge_inputs,
    open_input,
    stamps_for,
)
from toypycmor.steps.builtin import BUILTIN
from toypycmor.steps.registry import Step, resolve_step
from toypycmor.write import as_written


class Status(StrEnum):
    OK = "ok"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class Stage:
    name: str
    status: Status
    findings: tuple[Finding, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class TimeSummary:
    """The input's time axis: its name, first and last value, frequency and calendar."""

    name: str
    first: str
    last: str
    frequency: str
    """``mon``, ``day``, ..., or ``irregular``."""
    frequency_from: str | None = None
    """The bounds variable the frequency was read from, ``time steps`` without bounds."""
    calendar: str | None = None
    moved: int = 0
    """Time values moved to the middle of their period: by their bounds, or by
    ``input.time_stamps`` when the files have none."""

    def __str__(self) -> str:
        source = ""
        if self.frequency_from == TIME_STEPS:
            source = " (from the time steps; no bounds)"
        elif self.frequency_from:
            source = f" (from {self.frequency_from})"
        calendar = f", {self.calendar}" if self.calendar else ""
        line = f"{self.name}: {self.first} .. {self.last}, {self.frequency}{source}{calendar}"
        if self.moved:
            line += f"; {self.moved} value(s) moved to the middle of their period"
        return line


@dataclass(frozen=True)
class InputSummary:
    """What one named input looks like on disk. ``error`` is set when it didn't open."""

    name: str
    files: tuple[str, ...] = ()
    variable: str = ""
    """The variable's name in the files."""
    sizes: tuple[tuple[str, int], ...] = ()
    """Dimension names and lengths, in the variable's order."""
    dtype: str = ""
    units: str | None = None
    """The units the input has, after a units table filled them in; ``None``: no units."""
    units_from: str | None = None
    """The units table that gave ``units``, when the files had none."""
    expected_units: str | None = None
    """The units the rule expects."""
    time: TimeSummary | None = None
    error: str = ""

    def lines(self) -> list[str]:
        out = [self.name]
        if self.files:
            names = [Path(f).name for f in self.files]
            span = names[0] if len(names) == 1 else f"{names[0]} .. {names[-1]}"
            out.append(f"{len(names)} file(s): {span}")
        if self.variable:
            dims = ", ".join(f"{d}={n}" for d, n in self.sizes)
            out.append(f"{self.variable}({dims}) {self.dtype}")
            units = self.units if self.units is not None else "no units attribute"
            units += f" (from {self.units_from})" if self.units_from else ""
            units += f"; the rule expects {self.expected_units!r}" if self.expected_units else ""
            out.append(f"units: {units}")
        if self.time is not None:
            out.append(str(self.time))
        if self.error:
            out.append(self.error)
        return out

    def as_dict(self) -> dict[str, Any]:
        """JSON-ready: ``sizes`` as a mapping of dimension to length."""
        data = dataclasses.asdict(self)
        data["sizes"] = dict(self.sizes)
        return data


@dataclass(frozen=True)
class Diagnosis:
    rule: str
    compound_name: str
    stages: tuple[Stage, ...]
    inputs: tuple[InputSummary, ...] = ()
    record: tuple[StepRecord, ...] = field(default=())
    chunks: ChunkHints | None = None

    @property
    def ok(self) -> bool:
        return all(s.status is Status.OK for s in self.stages)

    def __getitem__(self, name: str) -> Stage:
        return next(s for s in self.stages if s.name == name)

    def as_dict(self) -> dict[str, Any]:
        """The same report as plain data (``toypycmor diagnose --json``): JSON-ready."""
        chunks = None
        if self.chunks is not None:
            chunks = {**dataclasses.asdict(self.chunks), "warnings": list(self.chunks.warnings)}
        return {
            "rule": self.rule,
            "compound_name": self.compound_name,
            "ok": self.ok,
            "stages": [dataclasses.asdict(s) for s in self.stages],
            "inputs": [i.as_dict() for i in self.inputs],
            "steps_that_ran": [dataclasses.asdict(r) for r in self.record],
            "chunks": chunks,
            "not_checked": ["the written file (diagnose writes nothing)"],
        }

    def __str__(self) -> str:
        lines = [f"rule {self.rule} -> {self.compound_name}"]
        for stage in self.stages:
            lines.append(f"  {stage.name:<11}{stage.status}")
            lines += [f"    {f}" for f in stage.findings]
            lines += [f"    note: {n}" for n in stage.notes]
            if stage.name == "inputs":
                for summary in self.inputs:
                    first, *rest = summary.lines()
                    lines.append(f"    {first}")
                    lines += [f"      {x}" for x in rest]
            if stage.name == "run" and self.record:
                lines.append("    steps that ran:")
                lines += [f"      {r}" for r in self.record]
        lines.append("  not checked: the written file (diagnose writes nothing)")
        return "\n".join(lines)


def _summary(spec: Input, ds: xr.Dataset, output: str) -> InputSummary:
    da = ds[spec.variable]
    units = da.attrs.get("units")
    time = None
    name = _time_dim(ds)
    if name is not None:
        values = ds[name].values
        first, last = values[0], values[-1]
        if np.issubdtype(values.dtype, np.datetime64):
            first, last = (np.datetime_as_string(v, unit="D") for v in (first, last))
        frequency = ds.encoding.get("input_frequency")
        time = TimeSummary(
            name,
            str(first),
            str(last),
            frequency or input_frequency(values, output) or "irregular",
            ds.encoding.get("input_frequency_from") if frequency else None,
            ds[name].encoding.get("calendar") or None,
            ds.encoding.get("time_moved", 0),
        )
    return InputSummary(
        spec.name,
        tuple(ds.encoding["source_files"]),
        variable=spec.variable,
        sizes=tuple((str(d), int(n)) for d, n in da.sizes.items()),
        dtype=str(da.dtype),
        units=None if units is None else str(units),
        units_from=ds.encoding.get("units_assumed", {}).get(spec.variable),
        expected_units=spec.units,
        time=time,
    )


def _rule_stage(rule: Rule, contract: Contract) -> tuple[Stage, Pipeline | None]:
    """A rule without steps is a draft: it fails here, but its run still shows the to-do list."""
    draft = not rule.steps
    try:
        pipeline = validate(contract, rule.steps, draft=draft)
    except PipelineError as err:
        return Stage("rule", Status.FAILED, tuple(err.findings)), None
    if draft:
        return Stage("rule", Status.FAILED, (Finding("steps", "", NO_STEPS),)), pipeline
    notes = []
    if pipeline.assumed:
        notes.append("assumed of the input: " + ", ".join(sorted(pipeline.assumed)))
    notes += [f"advice: {f}" for f in pipeline.advice]
    return Stage("rule", Status.OK, notes=tuple(notes)), pipeline


def _vocabulary_stage(contract: Contract) -> Stage:
    problems = cv.check_contract(contract)
    findings = tuple(Finding("vocabulary", contract.output_name, p) for p in problems)
    return Stage("vocabulary", Status.FAILED if findings else Status.OK, findings)


def _inputs_stage(
    contract: Contract, config: RunConfig
) -> tuple[Stage, tuple[InputSummary, ...], xr.Dataset | None]:
    assert config.input_dir is not None
    try:
        units = load_units_table(config.units_table) if config.units_table else {}
    except InputError as err:
        return (
            Stage("inputs", Status.FAILED, (Finding("input", "units table", str(err)),)),
            (),
            None,
        )
    findings, summaries, parts = [], [], []
    year_notes: list[str] = []
    for spec in contract.inputs.values():
        try:
            ds = open_input(
                config.input_dir,
                spec,
                years=config.years,
                units=units,
                units_source=config.units_table or "",
                period=contract.variable.frequency,
                time_stamps=stamps_for(contract, config.time_stamps),
            )
        except InputError as err:
            findings.append(Finding("input", spec.name, str(err)))
            summaries.append(InputSummary(spec.name, error=f"not opened: {err}"))
            continue
        summaries.append(_summary(spec, ds, contract.variable.frequency))
        year_notes += _year_notes(spec.name, ds, config)
        parts.append(ds)
    merged = None
    if not findings:
        try:
            merged = merge_inputs(contract, parts)
        except InputError as err:
            findings.append(Finding("input", ", ".join(contract.inputs), str(err)))
    notes: tuple[str, ...] = tuple(year_notes)
    if merged is not None:
        report = run_checks(merged, contract, scope="input")
        notes += tuple(f"{r.name}: {r.message}" for r in report if r.passed and r.message)
    status = Status.FAILED if findings else Status.OK
    return Stage("inputs", status, tuple(findings), notes), tuple(summaries), merged


def _year_notes(name: str, ds: xr.Dataset, config: RunConfig) -> list[str]:
    """Years in the files that the run leaves out, and files opened only to be left out.

    Notes, not findings: a run may mean to take part of the files (a short test), and a model's
    file names may not carry the years.
    """
    facts = ds.encoding.get("file_years")
    if config.years is None or not facts or facts["held"] is None:
        return []
    first, last = config.years
    held_first, held_last = facts["held"]
    notes = []
    if held_first < first or held_last > last:
        notes.append(
            f"input {name!r}: the files hold {held_first}-{held_last}; "
            f"input.years takes {first}-{last}"
        )
    if not facts["named"] and (notes or config.years_per_file is not None):
        text = (
            f"input {name!r}: the pattern doesn't name the years (groups first and last), so "
            f"all {facts['matched']} files are opened and the years picked afterwards"
        )
        if config.years_per_file is not None:
            text += "; with output.years_per_file every period opens them all"
        notes.append(text)
    return notes


def diagnose(rule: Rule, config: RunConfig) -> Diagnosis:
    """Report every stage of ``cmorize(rule, config)`` that can run; write nothing."""
    if config.input_dir is None:
        raise ValueError("the run file needs input.directory")
    contract = rule.contract(config.identity, config.model)
    stages = []
    rule_stage, pipeline = _rule_stage(rule, contract)
    warnings = tuple(f"warning: {m}" for m in mismatches(config.model, config.years))
    if warnings:
        rule_stage = dataclasses.replace(rule_stage, notes=(*rule_stage.notes, *warnings))
    stages += [rule_stage, _vocabulary_stage(contract)]
    inputs_stage, summaries, ds = _inputs_stage(contract, config)
    stages.append(inputs_stage)
    record: tuple[StepRecord, ...] = ()
    chunks = None
    if pipeline is None or ds is None:
        why = "the rule doesn't validate" if pipeline is None else "the inputs didn't open"
        stages.append(Stage("run", Status.SKIPPED, notes=(f"skipped: {why}",)))
    elif not pipeline.steps:  # a draft: the input against everything; no moves to try
        try:
            run(pipeline, ds)
        except RunError as err:
            hints = _providers_of(err.findings, config)
            stages.append(Stage("run", Status.FAILED, tuple(err.findings), hints))
        else:
            stages.append(Stage("run", Status.OK, notes=("the input needs no steps",)))
    else:
        try:
            result = run(pipeline, ds)
        except RunError as err:
            record = err.record
            notes = (
                _unneeded(pipeline, record)
                + _moves_that_work(rule, contract, pipeline, ds, err)
                + _providers_of(err.findings, config)
            )
            stages.append(Stage("run", Status.FAILED, tuple(err.findings), notes))
        else:
            record = result.record
            written = as_written(result.dataset, contract)  # the chunks write will use
            chunks = chunk_hints(ds, written, contract.output_name)
            notes = _unneeded(pipeline, record)
            if chunks is not None:
                notes += (str(chunks), *(f"warning: {w}" for w in chunks.warnings))
            stages.append(Stage("run", Status.OK, notes=notes))
    return Diagnosis(
        rule.name, str(contract.compound_name), tuple(stages), summaries, record, chunks
    )


def _unneeded(pipeline: Pipeline, record: tuple[StepRecord, ...]) -> tuple[str, ...]:
    """Steps the rule wrote itself (not from a fragment) that left the data as it was."""
    own = {s.label for s in pipeline.steps if s.fragment is None}
    return tuple(
        f"{r.label} changed nothing on this input; is it needed?"
        for r in record
        if r.changed_nothing and r.label in own
    )


def _moves_that_work(
    rule: Rule, contract: Contract, pipeline: Pipeline, ds: xr.Dataset, err: RunError
) -> tuple[str, ...]:
    """Try each later step once in front of the step where the run stopped."""
    labels = [s.label for s in pipeline.steps]
    stopped = next((f.step for f in err.findings if f.step in labels), None)
    if stopped is None:
        return ()
    at = labels.index(stopped)
    calls = list(rule.steps)
    works = []
    for later in range(at + 1, len(calls)):
        moved = [*calls[:at], calls[later], *calls[at:later], *calls[later + 1 :]]
        renumbered = [dataclasses.replace(c, position=i) for i, c in enumerate(moved, start=1)]
        try:
            run(validate(contract, renumbered), ds)
        except PipelineError, RunError:
            continue
        works.append(f"fix: moving step {labels[later]} before step {stopped} makes the run pass")
    return tuple(works)


def _known_steps(config: RunConfig) -> dict[str, Step]:
    """The built-in steps and every step the rule set names, by the name a rule writes."""
    calls: list[StepCall] = [c for r in config.rules.values() for c in r.steps]
    if config.fragments is not None:
        calls += [c for steps in config.fragments.lists.values() for c in steps]
    known = dict(BUILTIN)
    for name in sorted({c.name for c in calls} - known.keys()):
        known[name] = resolve_step(name)  # validation resolved it already
    return known


def _providers_of(findings: list[Finding], config: RunConfig) -> tuple[str, ...]:
    """For each check the input was assumed to meet and doesn't, the steps that provide it."""
    known = _known_steps(config)
    hints = []
    for check in dict.fromkeys(f.check for f in findings if f.step == "input"):
        if CHECKS[check].scope == "input":
            continue  # about the input files and the rule's inputs; no step provides it
        steps = [name for name, s in known.items() if check in s.provides]
        if steps:
            hints.append(f"{check}: provided by {', '.join(steps)}")
        else:
            hints.append(f"{check}: no built-in step provides it; write a model step")
    return tuple(hints)

"""Load run files and rule sets (YAML), checking every field.

Unknown keys are errors (a typo in an optional field would otherwise be silently ignored), and
all problems of a file are reported at once, each naming its field::

    rule set rules.yaml:
      rules.rsut.inputs.tisr.unit: unknown key; did you mean 'units'?
      rules.rsut.steps[2]: expected a step name or one 'name: parameters' entry, got 3 keys

A **run file** is what changes with every run: who made the data, how the model wrote it and
where the files are. It names its rule set, or holds the rule set itself::

    identity:
      activity_id: CMIP
      institution_id: AWI
      source_id: AWI-ESM3-5-2-cc-LR
      experiment_id: piControl
      variant_label: r1i1p1f1
      mip_era: CMIP7                  # optional
      nominal_resolution: 100 km      # optional here, required to write
      license_id: CC-BY-4.0           # optional here, required to write
      parent:                         # when the experiment has a parent (piControl does)
        variant_label: r1i1p1f1
        time_units: days since 1850-01-01
        branch_time_in_parent: 1826   # in the parent's time_units
        branch_time_in_child: 0       # in output.time_units
        source_id: AWI-ESM3-5-2-cc-LR # optional: default this run's
    model:                            # optional: how the model wrote its output
      accumulation_period: 1 hour     # for deaccumulate; the time step times the output frequency
      finished_config: ../config/pi_finished_config.yaml   # optional: the run's years and period
    input:                            # optional here, required to run
      directory: outdata/oifs         # relative to the run file
      years: [2000, 2009]             # first and last year; or from model.finished_config
      units: awiesm3.units:XIOS       # optional: model units table for files without units
      time_stamps: end                # only for files without time bounds: start, middle, end
    output:                           # optional here, required to run
      root: cmorized                  # relative to the run file
      time_units: days since 1850-01-01   # optional
      years_per_file: 10              # optional: one file per 10 years, from multiples of 10
    rule_set: rules.yaml              # relative to the run file; or write the rule set inline
    select: [tas, rsut]               # optional: the rules to run when none are named

A **rule set** is what stays the same for a model setup: a default grid, a template for the
input file names, shared step lists ("fragments") and the rules::

    grid: {label: g271, description: "OpenIFS TCO95 ..."}     # a rule may override it
    # {variable}: the input's name; the groups first and last: the years a file holds
    input_pattern: 'atm_remapped_1m_{variable}_(?P<first>\\d{4})-(?P<last>\\d{4})\\.nc$'
    fragments:
      finish: [set_time_bounds, set_time_midpoint]            # used with {use: finish}
    rules:
      rsut:
        compound_name: atmos.rsut.tavg-u-hxy-u.mon.glb
        inputs: {tisr: J m-2, tsr: J m-2}   # name: units; or name: {units, pattern, variable}
        steps:
          - linear_combination: {tisr: 1, tsr: -1}   # name: parameters
          - awiesm3.steps:xios_time                  # a step without parameters: just its name
          - deaccumulate
          - convert_units
          - use: finish                              # a fragment, as it is
"""

import difflib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml

from toypycmor import schema
from toypycmor.contract import (
    GRID_TYPES,
    CompoundName,
    CompoundNameError,
    Grid,
    Input,
    InputSpec,
    ModelSetup,
    OutputIdentity,
    Processing,
    TableError,
    VariableSpec,
)
from toypycmor.esmtools import run_years
from toypycmor.rules.model import Fragments, Rule, RuleSet, RunConfig, StepCall
from toypycmor.rules.yamlio import read_yaml
from toypycmor.schema import path as _path
from toypycmor.schema import problem as _problem
from toypycmor.sources import TIME_STAMPS
from toypycmor.units import UnitsError, duration_seconds

_STEP_NAME = re.compile(r"[A-Za-z_]\w*|[A-Za-z_][\w.]*:[A-Za-z_]\w*")
_RULE_SET_KEYS = ("grid", "input_pattern", "fragments", "rules")


class RuleError(ValueError):
    """A rule or run file with problems. ``problems`` lists them, each naming its field."""

    def __init__(self, what: str, problems: list[str]) -> None:
        self.what = what
        self.problems = list(problems)
        super().__init__(what + ":\n" + "\n".join(f"  {p}" for p in self.problems))


# --- the shape of the files ---------------------------------------------------------------
# Sections that are plain fields are read by ``toypycmor.schema``; ``Any`` marks the parts read
# here (inputs, steps, fragments, rules), whose spelling is their own.


@dataclass(frozen=True)
class _RuleSetFile:
    grid: Any = None
    """The default grid of every rule (keys under ``grid``); a rule may set its own on top.
    Needed unless every rule has its own."""
    input_pattern: str | None = None
    """Regular expression for input file names; ``{variable}`` stands for the input's variable
    name. An input may give its own ``pattern``. The named groups ``first`` and ``last``
    (``(?P<first>\\d{4})-(?P<last>\\d{4})``) give the years a file holds, so files outside the
    years being run are not opened."""
    fragments: Any = None
    """Named step lists, name to list of steps; a rule includes one with ``use: name``."""
    rules: Any = None
    """The rules, rule name to rule (keys under ``rules.<name>``)."""


@dataclass(frozen=True)
class _ModelSection:
    accumulation_period: str | None = None
    """How long the model accumulates radiation and precipitation before each output: the time
    step times the output frequency (``1 hour``). ``deaccumulate`` divides by it."""
    finished_config: str | None = None
    """The run's esm-tools ``finished_config.yaml``, relative to the run file. Its
    ``general.initial_date`` .. ``final_date`` give ``input.years`` when those are not set;
    ``diagnose`` and ``cmorize`` warn when the years or the period disagree with it."""


@dataclass(frozen=True)
class _InputSection:
    directory: str
    """Folder of the model's output files, relative to the run file."""
    years: tuple[int, ...] | None = None
    """First and last year to read, ``[2000, 2009]``. Without them, the years of
    ``model.finished_config``; with neither, the run file is refused, so a missing first or last
    year can't go unnoticed. Years the files don't have are an error."""
    units: str | None = None
    """The model's units table as ``module:name`` (``awiesm3.units:XIOS``): units for variables
    whose files have none. Never replaces units a file has."""
    time_stamps: str | None = None
    """Where in its period each time value sits, ``start``, ``middle`` or ``end``, for files
    without time bounds. Needed only when a value falls on a period boundary (2000-02-01 for
    monthly data), which could be either end; files with bounds don't need it."""


@dataclass(frozen=True)
class _OutputSection:
    root: str
    """Folder the CMIP7 directory tree is written under, relative to the run file."""
    time_units: str | None = None
    """Units of the output time axis. Default ``days since 1850-01-01``."""
    years_per_file: int | None = None
    """Years in each output file, a positive integer. Files start at multiples of it (10: 1850-1859,
    1860-1869, ...; the first and last may be shorter). Default: one file for the run's years.
    Needs known years (``input.years`` or ``model.finished_config``)."""


@dataclass(frozen=True)
class _RunFile:
    identity: OutputIdentity
    """Who and what made the output, the same for every rule of the run (keys under
    ``identity``)."""
    model: _ModelSection | None = None
    """How the model wrote its output (keys under ``model``)."""
    input: _InputSection | None = None
    """Where the input files are (keys under ``input``). Needed by ``diagnose`` and ``cmorize``."""
    output: _OutputSection | None = None
    """Where the CMIP7 files go (keys under ``output``). Needed by ``cmorize``."""
    rule_set: str | None = None
    """The rule set file, relative to the run file. Or leave it out and write the rule set's keys
    (``grid``, ``input_pattern``, ``fragments``, ``rules``) in the run file; not both."""
    select: tuple[str, ...] | None = None
    """The rules to run when the command line names none. Default: all of them."""
    grid: Any = None  # the rule set's keys, when it is written inline
    """As in the rule set, when it is written in the run file."""
    input_pattern: str | None = None
    """As in the rule set, when it is written in the run file."""
    fragments: Any = None
    """As in the rule set, when it is written in the run file."""
    rules: Any = None
    """As in the rule set, when it is written in the run file."""


@dataclass(frozen=True)
class _RuleEntry:
    compound_name: str
    """The CMIP7 compound name, ``atmos.tas.tavg-h2m-hxy-u.mon.glb``. Its table entry gives the
    units, attributes and dimensions of the output."""
    inputs: Any
    """The named inputs: name to the units the rule expects (``{tisr: J m-2}``), name to an input
    entry (keys under ``rules.<name>.inputs.<input>``), or a list of names."""
    steps: Any = None
    """The steps, in order. Each is a built-in step's name, a model step as ``module:function``,
    ``{name: parameters}`` for a step with parameters, or ``{use: fragment}``. Leave it out (or
    ``[]``) while drafting: ``diagnose`` then lists what the input lacks; ``cmorize`` refuses."""
    grid: Any = None
    """Grid keys for this rule, on top of the rule set's ``grid``."""
    processing: Processing | None = None
    """Processing choices (keys under ``rules.<name>.processing``)."""


@dataclass(frozen=True)
class _GridSection:
    label: str
    """The CMIP7 grid label, ``g271``; checked against the vocabularies."""
    type: str = "regular"
    """``regular`` (latitude and longitude dimensions) or ``unstructured`` (one cell index
    ``i`` with latitude, longitude and cell vertices on it); checked against the type the
    vocabularies register for the label."""
    description: str = ""
    """Free text, written to the file's ``grid`` attribute."""


@dataclass(frozen=True)
class _InputEntry:
    units: str | None = None
    """The units the rule expects the raw data in; a file in other units is refused."""
    pattern: str | None = None
    """Regular expression for this input's file names, instead of the rule set's
    ``input_pattern``."""
    variable: str | None = None
    """The variable's name in the files, when it differs from the input's name."""


def _read(path: Path, what: str) -> dict[str, Any]:
    try:
        data = read_yaml(path)
    except yaml.YAMLError as err:
        raise RuleError(what, [f"not valid YAML: {str(err).replace(chr(10), ' ')}"]) from err
    except OSError as err:
        raise RuleError(what, [f"can't read: {err.strerror}"]) from err
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise RuleError(what, [f"expected a mapping at the top, got {type(data).__name__}"])
    return data


# --- rules ------------------------------------------------------------------------------------


def _inputs(value: Any, where: str, problems: list[str], template: str | None) -> InputSpec | None:
    """``{tisr: J m-2, tsr: {units: J m-2, pattern: ...}}``, or just a list of names."""
    if isinstance(value, list):
        if not all(isinstance(v, str) for v in value):
            problems.append(f"{where}: a list of inputs holds names (text)")
            return None
        value = dict.fromkeys(value)
    if not isinstance(value, Mapping):
        _problem(problems, where, f"expected a mapping, got {type(value).__name__} {value!r}")
        return None
    before = len(problems)
    items = []
    for name, spec in value.items():
        here = _path(where, name)
        if not isinstance(name, str):
            _problem(problems, here, f"input names are text; quote {name!r}")
            continue
        entry = _InputEntry()
        if isinstance(spec, str):
            entry = _InputEntry(units=spec)
        elif isinstance(spec, Mapping):
            entry = schema.parse(_InputEntry, spec, here, problems) or entry
        elif spec is not None:
            hint = " (put it in quotes to keep it text)" if isinstance(spec, (int, float)) else ""
            _problem(
                problems,
                here,
                "expected units (text) or a mapping of units, pattern, variable; "
                f"got {spec!r}{hint}",
            )
            continue
        pattern = entry.pattern
        if pattern is None and template is not None:
            pattern = template.replace("{variable}", re.escape(entry.variable or name))
        if pattern is not None:
            try:
                groups = re.compile(pattern).groupindex.keys() & {"first", "last"}
            except re.error as err:
                _problem(problems, here, f"pattern is not a valid regular expression: {err}")
            else:
                if len(groups) == 1:
                    message = "pattern names only one of the groups first and last; name both"
                    _problem(problems, here, message)
        items.append(Input(name, entry.variable or "", entry.units, pattern))
    if not items and len(problems) == before:
        _problem(problems, where, "a rule needs at least one input")
    return InputSpec(items) if items else None


def _grid(default: Mapping | None, own: Any, where: str, problems: list[str]) -> Grid | None:
    """The rule's grid: the rule set's, with the rule's own keys on top."""
    if own is not None and not isinstance(own, Mapping):
        _problem(problems, where, f"expected a mapping, got {type(own).__name__} {own!r}")
        return None
    merged = {**(default or {}), **(own or {})}
    if not merged:
        _problem(
            problems, where, "missing (set it on the rule, or once at the top of the rule set)"
        )
        return None
    section = schema.parse(_GridSection, merged, where, problems)
    if section is None:
        return None
    if section.type not in GRID_TYPES:
        _problem(
            problems, _path(where, "type"), f"{section.type!r}; known: {', '.join(GRID_TYPES)}"
        )
        return None
    return Grid(label=section.label, type=section.type, description=section.description)


def _variable(text: str | None, where: str, problems: list[str]) -> VariableSpec | None:
    if text is None:
        return None
    try:
        return VariableSpec.from_tables(CompoundName.parse(text))
    except (CompoundNameError, TableError) as err:
        _problem(problems, where, str(err))
        return None


def _rule(
    name: str,
    value: Any,
    where: str,
    problems: list[str],
    fragments: Fragments,
    default_grid: Mapping | None,
    template: str | None,
    source: Path,
) -> Rule | None:
    found = schema.fields(_RuleEntry, value, where, problems)
    if found is None:
        return None
    variable = _variable(found.get("compound_name"), _path(where, "compound_name"), problems)
    inputs = None
    if "inputs" in found:
        inputs = _inputs(found["inputs"], _path(where, "inputs"), problems, template)
    grid = _grid(default_grid, found.get("grid"), _path(where, "grid"), problems)
    steps: tuple[StepCall, ...] = ()
    if "steps" in found:
        steps = _steps(found["steps"], _path(where, "steps"), fragments, problems)
    if variable is None or inputs is None or grid is None:
        return None
    processing = found.get("processing") or Processing()
    return Rule(name, variable, inputs, grid, processing, steps, source=source)


# --- steps and fragments ------------------------------------------------------------------


def _step_name(name: Any, where: str, problems: list[str]) -> bool:
    if isinstance(name, str) and _STEP_NAME.fullmatch(name):
        return True
    problems.append(
        f"{where}: {name!r} is not a step name "
        "(a built-in like 'convert_units', or 'module:function')"
    )
    return False


def _step_call(
    entry: Any, where: str, problems: list[str], position: int, fragment: str | None = None
) -> StepCall | None:
    """``name`` or ``{name: parameters}``; a step without parameters is just its name."""
    if isinstance(entry, str):
        if not _step_name(entry, where, problems):
            return None
        return StepCall(entry, {}, position, fragment)
    if not isinstance(entry, dict) or len(entry) != 1:
        got = f"{len(entry)} keys" if isinstance(entry, dict) else type(entry).__name__
        problems.append(f"{where}: expected a step name or one 'name: parameters' entry, got {got}")
        return None
    (name, params), *_ = entry.items()
    if not _step_name(name, where, problems):
        return None
    if params is None:
        params = {}
    if not isinstance(params, dict):
        problems.append(f"{where}.{name}: expected a mapping of parameters, got {params!r}")
        return None
    return StepCall(name, params, position, fragment)


def _steps(
    value: Any, where: str, fragments: Fragments, problems: list[str], *, in_fragment: bool = False
) -> tuple[StepCall, ...]:
    if not isinstance(value, list):
        problems.append(f"{where}: expected a list of steps, got {type(value).__name__}")
        return ()
    if not value and in_fragment:
        problems.append(f"{where}: empty; needs at least one step")
    calls: list[StepCall] = []
    for index, entry in enumerate(value, start=1):
        here = f"{where}[{index}]"
        if isinstance(entry, dict) and "use" in entry:
            if in_fragment:
                problems.append(f"{here}: a fragment can't use another fragment")
            else:
                calls += _use(entry, here, fragments, problems, len(calls))
            continue
        call = _step_call(entry, here, problems, len(calls) + 1)
        if call is not None:
            calls.append(call)
    return tuple(calls)


def _use(
    entry: dict, where: str, fragments: Fragments, problems: list[str], before: int
) -> list[StepCall]:
    """The steps of fragment ``entry["use"]``, numbered on from ``before``."""
    name = entry["use"]
    others = sorted(str(k) for k in entry if k != "use")
    if others:
        problems.append(
            f"{where}: 'use' takes no other keys, got {', '.join(others)} "
            "(a fragment is used as it is; write the steps out to change them)"
        )
        return []
    if not isinstance(name, str):
        problems.append(f"{where}.use: expected a fragment name, got {name!r}")
        return []
    if name not in fragments.lists:
        hint = difflib.get_close_matches(name, list(fragments.lists), n=1)
        known = (
            f"did you mean {hint[0]!r}?"
            if hint
            else f"known: {', '.join(fragments.lists)}"
            if fragments.lists
            else "the rule set defines no fragments"
        )
        problems.append(f"{where}.use: no fragment {name!r}; {known}")
        return []
    return [
        StepCall(c.name, c.params, before + i, name)
        for i, c in enumerate(fragments.lists[name], start=1)
    ]


def _fragments(value: Any, source: Path, problems: list[str]) -> Fragments:
    """``fragments: {finish: [set_time_bounds, ...]}``: steps only, no ``use`` inside."""
    lists: dict[str, tuple[StepCall, ...]] = {}
    if value is not None and not isinstance(value, Mapping):
        _problem(problems, "fragments", f"expected a mapping, got {type(value).__name__} {value!r}")
    elif value is not None:
        for name, steps in value.items():
            where = _path("fragments", name)
            lists[str(name)] = _steps(steps, where, Fragments({}), problems, in_fragment=True)
    return Fragments(MappingProxyType(lists), source=source)


# --- rule sets and run files --------------------------------------------------------------


def _rule_set(found: dict[str, Any], source: Path, problems: list[str]) -> RuleSet:
    """The ``grid``, ``input_pattern``, ``fragments`` and ``rules`` of a file, read."""
    template = found.get("input_pattern")
    if template is not None and "{variable}" not in template:
        _problem(problems, "input_pattern", "must contain {variable}, where each input's name goes")
        template = None
    default_grid = found.get("grid")
    if default_grid is not None and not isinstance(default_grid, Mapping):
        got = f"{type(default_grid).__name__} {default_grid!r}"
        _problem(problems, "grid", f"expected a mapping, got {got}")
        default_grid = None
    fragments = _fragments(found.get("fragments"), source, problems)
    rules: dict[str, Rule] = {}
    value = found.get("rules")
    if value is not None and not isinstance(value, Mapping):
        _problem(problems, "rules", f"expected a mapping, got {type(value).__name__} {value!r}")
    elif value is not None:
        for key, entry in value.items():
            where = _path("rules", key)
            if not isinstance(key, str):
                _problem(problems, where, f"rule names are text; quote {key!r}")
                continue
            rule = _rule(key, entry, where, problems, fragments, default_grid, template, source)
            if rule is not None:
                rules[key] = rule
    return RuleSet(MappingProxyType(rules), fragments, source)


def load_rule_set(path: str | Path) -> RuleSet:
    """Load a rule set file. Raises ``RuleError`` listing every problem."""
    path = Path(path)
    what = f"rule set {path}"
    problems: list[str] = []
    found = schema.fields(_RuleSetFile, _read(path, what), "", problems) or {}
    rule_set = _rule_set(found, path, problems)
    if problems:
        raise RuleError(what, problems)
    return rule_set


def load_rule(path: str | Path, name: str) -> Rule:
    """One rule of a rule set file (or of a run file that holds its rules)."""
    path = Path(path)
    rules = load_run(path).rules if _is_run_file(path) else load_rule_set(path).rules
    if name not in rules:
        raise RuleError(f"rule set {path}", [_unknown_rules([name], list(rules))[0]])
    return rules[name]


def _is_run_file(path: Path) -> bool:
    try:
        return "identity" in read_yaml(path)
    except OSError, yaml.YAMLError, TypeError:
        return False


def _model(section: _ModelSection | None, base: Path, problems: list[str]) -> ModelSetup:
    if section is None:
        return ModelSetup()
    if section.accumulation_period is not None:
        try:
            duration_seconds(section.accumulation_period)
        except UnitsError as err:
            _problem(problems, "model.accumulation_period", str(err))
    config = None
    if section.finished_config is not None:
        config = base / section.finished_config
        if not config.is_file():
            _problem(problems, "model.finished_config", f"no file {config}")
    return ModelSetup(accumulation_period=section.accumulation_period, finished_config=config)


def _years(years: tuple[int, ...] | None, problems: list[str]) -> tuple[int, int] | None:
    if years is None:
        return None
    if len(years) != 2:
        _problem(
            problems, "input.years", f"expected [first, last] as two integers, got {list(years)}"
        )
        return None
    if years[0] > years[1]:
        _problem(problems, "input.years", f"first year {years[0]} is after last year {years[1]}")
        return None
    return years[0], years[1]


def _run_years(model: ModelSetup | None, problems: list[str]) -> tuple[int, int] | None:
    """``input.years`` from the esm-tools configuration, or a problem saying they are missing."""
    if model is None or model.finished_config is None:
        message = "missing; give [first, last], or model.finished_config to use the run's dates"
        _problem(problems, "input.years", message)
        return None
    try:
        return run_years(model.finished_config)
    except ValueError as err:
        _problem(problems, "input.years", f"not set, and model.finished_config: {err}")
        return None


def load_run(path: str | Path) -> RunConfig:
    """Load a run file: what all rules of a run share, and the rules themselves."""
    path = Path(path)
    problems: list[str] = []
    data = _read(path, f"run file {path}")
    found = schema.fields(_RunFile, data, "", problems) or {}
    identity = found.get("identity")
    model = _model(found.get("model"), path.parent, problems)
    rule_set = _run_rule_set(data, found, path, problems)
    select = found.get("select")
    if select is not None and rule_set is not None:
        problems += [f"select: {m}" for m in _unknown_rules(list(select), list(rule_set.rules))]
    inputs: _InputSection | None = found.get("input")
    years, units_table = None, None
    if inputs is not None:
        years = _years(inputs.years, problems)
        if inputs.years is None:
            years = _run_years(model, problems)
        units_table = inputs.units
        if inputs.time_stamps is not None and inputs.time_stamps not in TIME_STAMPS:
            message = f"expected one of {', '.join(TIME_STAMPS)}, got {inputs.time_stamps!r}"
            _problem(problems, "input.time_stamps", message)
        if units_table is not None and not re.fullmatch(r"[\w.]+:\w+", units_table):
            message = f"expected 'module:name' of a units table, got {units_table!r}"
            _problem(problems, "input.units", message)
    output: _OutputSection | None = found.get("output")
    if output is not None and output.years_per_file is not None and output.years_per_file < 1:
        message = f"expected a positive integer, got {output.years_per_file}"
        _problem(problems, "output.years_per_file", message)
    if problems:
        raise RuleError(f"run file {path}", problems)
    assert identity is not None
    years_per_file = output.years_per_file if output else None
    return RunConfig(
        identity,
        model=model,
        rules=rule_set.rules if rule_set else MappingProxyType({}),
        fragments=rule_set.fragments if rule_set else None,
        select=select,
        input_dir=path.parent / inputs.directory if inputs else None,
        years=years,
        units_table=units_table,
        time_stamps=inputs.time_stamps if inputs else None,
        output_root=path.parent / output.root if output else None,
        years_per_file=years_per_file,
        time_units=(output.time_units if output else None) or RunConfig.time_units,
        source=path,
    )


def _run_rule_set(
    data: dict[str, Any], found: dict[str, Any], path: Path, problems: list[str]
) -> RuleSet | None:
    """The run file's rule set: in the file named by ``rule_set``, or written inline."""
    named = found.get("rule_set")
    inline = [k for k in _RULE_SET_KEYS if k in data]
    if named is not None and inline:
        _problem(
            problems,
            "rule_set",
            f"give either a rule set file or the rule set inline, not both ({', '.join(inline)})",
        )
        return None
    if named is not None:
        rule_set_path = path.parent / named
        if not rule_set_path.is_file():
            _problem(problems, "rule_set", f"no file {rule_set_path}")
            return None
        try:
            return load_rule_set(rule_set_path)
        except RuleError as err:
            problems.extend(str(err).splitlines())
            return None
    return _rule_set(found, path, problems) if inline else None


def _unknown_rules(names: list[str], known: list[str]) -> list[str]:
    out = []
    for name in names:
        if name in known:
            continue
        close = difflib.get_close_matches(name, known, n=1)
        hint = f"did you mean {close[0]!r}?" if close else f"known: {', '.join(known)}"
        out.append(f"no rule {name!r}; {hint}")
    return out


def pick_rules(config: RunConfig, names: list[str] | None = None) -> list[Rule]:
    """The rules to run: those named, else the run file's ``select``, else all of them."""
    chosen = list(names) if names else list(config.select or config.rules)
    problems = _unknown_rules(chosen, list(config.rules))
    if problems:
        raise RuleError(f"run file {config.source}", problems)
    return [config.rules[n] for n in chosen]

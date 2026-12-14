"""Load rule and run files (TOML), checking every field.

Unknown keys are errors (a typo in an optional field would otherwise be silently ignored), and
all problems of a file are reported at once, each naming its field::

    rule 'rsut' (examples/awiesm3/rsut.toml):
      inputs.tisr.unit: unknown key; did you mean 'units'?
      steps[2]: no 'step' key

A rule file::

    [rule]
    name = "tas"
    compound_name = "atmos.tas.tavg-h2m-hxy-u.mon.glb"

    [inputs.2t]                 # one table per named input
    units = "K"                 # optional: what the raw data must be in
    pattern = '...'             # optional: file name pattern
    variable = "2t"             # optional: name in the raw data, defaults to the input name

    [grid]
    label = "g271"
    description = "..."         # optional
    type = "regular"            # optional, the only type for now

    [processing]                # optional
    frequency_tolerance = 0.15

    [[steps]]
    step = "convert_units"      # plus the step's own parameters
    [[steps]]
    use = "finish"              # a named fragment from the run's fragments file, as it is

A run file::

    [identity]
    activity_id = "CMIP"
    institution_id = "AWI"
    source_id = "AWI-ESM3-5-2-cc-LR"
    experiment_id = "piControl"
    variant_label = "r1i1p1f1"
    mip_era = "CMIP7"           # optional
    nominal_resolution = "100 km"  # optional here, required to write
    license_id = "CC-BY-4.0"    # optional here, required to write

    [rules]                     # optional
    fragments = "steps.toml"    # named step lists for use = "..." (see load_fragments)

    [model]                     # optional: how the model wrote its output
    accumulation_period = "1 hour"  # for deaccumulate; set by time step and output frequency

    [input]                     # optional here, required to run
    directory = "outdata/oifs"  # relative to the run file
    years = [2000, 2009]        # optional: first and last year
    units = "awiesm3.units:XIOS"  # optional: model units table for files without units

    [output]                    # optional here, required to run
    root = "cmorized"           # relative to the run file
    time_units = "days since 1850-01-01"  # optional

    [compute]                   # optional: for diagnose's memory estimate
    memory_budget = "8 GB"      # warn when the estimate is above it (per worker, with workers)
    threads = 4                 # threads to assume (per worker); Dask's default when unset
    workers = 8                 # distributed workers to assume; unset: one process
"""

import difflib
import re
import tomllib
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from dask.utils import parse_bytes

from toypycmor.contract import (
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
from toypycmor.rules.model import Fragments, Rule, RunConfig, StepCall
from toypycmor.units import UnitsError, duration_seconds

_STEP_NAME = re.compile(r"[A-Za-z_]\w*|[A-Za-z_][\w.]*:[A-Za-z_]\w*")


class RuleError(ValueError):
    """A rule or run file with problems. ``problems`` lists them, each naming its field."""

    def __init__(self, what: str, problems: list[str]) -> None:
        self.what = what
        self.problems = list(problems)
        super().__init__(what + ":\n" + "\n".join(f"  {p}" for p in self.problems))


class _Table:
    """Reads one TOML table, recording problems instead of raising."""

    def __init__(self, data: Any, where: str, problems: list[str]) -> None:
        self.where = where
        self.problems = problems
        self.used: set[str] = set()
        if isinstance(data, dict):
            self.data: dict[str, Any] = data
        else:
            self.data = {}
            self._problem("", f"expected a table, got {type(data).__name__}")

    def _path(self, key: str) -> str:
        return f"{self.where}.{key}" if self.where and key else self.where or key

    def _problem(self, key: str, message: str) -> None:
        self.problems.append(f"{self._path(key) or '(top level)'}: {message}")

    def get(self, key: str, kind: type | tuple[type, ...], *, required: bool) -> Any:
        self.used.add(key)
        if key not in self.data:
            if required:
                self._problem(key, "missing")
            return None
        value = self.data[key]
        kinds = kind if isinstance(kind, tuple) else (kind,)
        # TOML integers are fine where a float is expected; booleans are not numbers here.
        if float in kinds and isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        if not isinstance(value, kinds) or (isinstance(value, bool) and bool not in kinds):
            names = " or ".join(k.__name__ for k in kinds)
            self._problem(key, f"expected {names}, got {type(value).__name__} {value!r}")
            return None
        return value

    def table(self, key: str, *, required: bool) -> _Table | None:
        value = self.get(key, dict, required=required)
        return None if value is None else _Table(value, self._path(key), self.problems)

    def finish(self, extra_allowed: Iterable[str] = ()) -> None:
        allowed = self.used | set(extra_allowed)
        for key in self.data:
            if key not in allowed:
                close = difflib.get_close_matches(key, sorted(allowed), n=1)
                hint = f"; did you mean {close[0]!r}?" if close else ""
                self._problem(key, f"unknown key{hint}")


def _read_toml(path: Path, what: str) -> dict[str, Any]:
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except tomllib.TOMLDecodeError as err:
        raise RuleError(what, [f"not valid TOML: {err}"]) from err
    except OSError as err:
        raise RuleError(what, [f"can't read: {err.strerror}"]) from err


def _inputs(table: _Table | None) -> InputSpec | None:
    if table is None:
        return None
    items = []
    for name in table.data:
        sub = table.table(name, required=True)
        if sub is None:
            continue
        variable = sub.get("variable", str, required=False)
        units = sub.get("units", str, required=False)
        pattern = sub.get("pattern", str, required=False)
        if pattern is not None:
            try:
                re.compile(pattern)
            except re.error as err:
                sub._problem("pattern", f"not a valid regular expression: {err}")
        sub.finish()
        items.append(Input(name, variable or "", units, pattern))
    if not items:
        table._problem("", "a rule needs at least one input")
        return None
    return InputSpec(items)


def _grid(table: _Table | None) -> Grid | None:
    if table is None:
        return None
    label = table.get("label", str, required=True)
    kind = table.get("type", str, required=False) or "regular"
    description = table.get("description", str, required=False) or ""
    table.finish()
    if kind != "regular":
        table._problem("type", f"{kind!r} is not supported yet; only 'regular'")
        return None
    return Grid(label=label, description=description) if label else None


def _processing(table: _Table | None) -> Processing:
    if table is None:
        return Processing()
    tolerance = table.get("frequency_tolerance", float, required=False)
    dtype = table.get("output_dtype", str, required=False)
    table.finish()
    defaults = Processing()
    return Processing(
        frequency_tolerance=defaults.frequency_tolerance if tolerance is None else tolerance,
        output_dtype=dtype,
    )


def _step_call(
    entry: Any, where: str, problems: list[str], position: int, fragment: str | None = None
) -> StepCall | None:
    if not isinstance(entry, dict):
        problems.append(f"{where}: expected a table, got {type(entry).__name__}")
        return None
    name = entry.get("step")
    if name is None:
        problems.append(f"{where}: no 'step' key")
        return None
    if not isinstance(name, str) or not _STEP_NAME.fullmatch(name):
        problems.append(
            f"{where}.step: {name!r} is not a step name "
            "(a built-in like 'convert_units', or 'module:function')"
        )
        return None
    params = {k: v for k, v in entry.items() if k != "step"}
    return StepCall(name, params, position, fragment)


def _steps(top: _Table, fragments: Fragments | None) -> tuple[StepCall, ...]:
    value = top.get("steps", list, required=True)
    if value is None:
        return ()
    if not value:
        top._problem("steps", "empty; a rule needs at least one step")
    calls: list[StepCall] = []
    for index, entry in enumerate(value, start=1):
        where = f"steps[{index}]"
        if isinstance(entry, dict) and "use" in entry:
            calls += _use(entry, where, fragments, top.problems, len(calls))
            continue
        call = _step_call(entry, where, top.problems, len(calls) + 1)
        if call is not None:
            calls.append(call)
    return tuple(calls)


def _use(
    entry: dict, where: str, fragments: Fragments | None, problems: list[str], before: int
) -> list[StepCall]:
    """The steps of fragment ``entry["use"]``, numbered on from ``before``."""
    name = entry["use"]
    others = sorted(k for k in entry if k != "use")
    if others:
        problems.append(
            f"{where}: 'use' takes no other keys, got {', '.join(others)} "
            "(a fragment is used as it is; write the steps out to change them)"
        )
        return []
    if not isinstance(name, str):
        problems.append(f"{where}.use: expected a fragment name, got {name!r}")
        return []
    if fragments is None:
        problems.append(
            f"{where}.use: fragment {name!r}, but no fragments file is given "
            "(run file: [rules] fragments)"
        )
        return []
    if name not in fragments.lists:
        hint = difflib.get_close_matches(name, list(fragments.lists), n=1)
        known = f"did you mean {hint[0]!r}?" if hint else f"known: {', '.join(fragments.lists)}"
        problems.append(f"{where}.use: no fragment {name!r} in {fragments.source}; {known}")
        return []
    return [
        StepCall(c.name, c.params, before + i, name)
        for i, c in enumerate(fragments.lists[name], start=1)
    ]


def load_fragments(path: str | Path) -> Fragments:
    """Load a fragments file: named step lists that rules include with ``use = "name"``.

    Each top-level key is a fragment, written like a rule's steps::

        [[finish]]
        step = "set_time_bounds"
        [[finish]]
        step = "set_time_midpoint"

    Fragments hold steps only: no ``use`` inside a fragment.
    """
    path = Path(path)
    data = _read_toml(path, f"fragments file {path}")
    problems: list[str] = []
    lists: dict[str, tuple[StepCall, ...]] = {}
    for name, value in data.items():
        if not isinstance(value, list) or not value:
            problems.append(f"{name}: expected a list of steps ([[{name}]] tables)")
            continue
        calls = []
        for index, entry in enumerate(value, start=1):
            where = f"{name}[{index}]"
            if isinstance(entry, dict) and "use" in entry:
                problems.append(f"{where}: a fragment can't use another fragment")
                continue
            call = _step_call(entry, where, problems, index)
            if call is not None:
                calls.append(call)
        lists[name] = tuple(calls)
    if problems:
        raise RuleError(f"fragments file {path}", problems)
    return Fragments(lists, source=path)


def _variable(rule: _Table) -> VariableSpec | None:
    text = rule.get("compound_name", str, required=True)
    if text is None:
        return None
    try:
        return VariableSpec.from_tables(CompoundName.parse(text))
    except (CompoundNameError, TableError) as err:
        rule._problem("compound_name", str(err))
        return None


def load_rule(path: str | Path, fragments: Fragments | None = None) -> Rule:
    """Load one rule file. Raises ``RuleError`` listing every problem.

    ``fragments`` resolves ``use = "name"`` entries in the step list; the rule then holds the
    full list, each step marked with the fragment it came from.
    """
    path = Path(path)
    data = _read_toml(path, f"rule file {path}")
    problems: list[str] = []
    top = _Table(data, "", problems)
    rule_table = top.table("rule", required=True)
    name = rule_table.get("name", str, required=True) if rule_table else None
    variable = _variable(rule_table) if rule_table else None
    if rule_table:
        rule_table.finish()
    inputs = _inputs(top.table("inputs", required=True))
    grid = _grid(top.table("grid", required=True))
    processing = _processing(top.table("processing", required=False))
    steps = _steps(top, fragments)
    top.finish()
    what = f"rule {name!r} ({path})" if name else f"rule file {path}"
    if problems:
        raise RuleError(what, problems)
    assert name and variable and inputs and grid
    return Rule(name, variable, inputs, grid, processing, steps, source=path)


def load_rules(
    directory: str | Path, pattern: str = "*.toml", fragments: Fragments | None = None
) -> list[Rule]:
    """Load every rule file in ``directory`` (sorted by name). Rule names must be unique.

    Files that fail are all reported together.
    """
    directory = Path(directory)
    rules, problems = [], []
    for path in sorted(directory.glob(pattern)):
        try:
            rules.append(load_rule(path, fragments))
        except RuleError as err:
            problems.append(str(err))
    seen: dict[str, Path | None] = {}
    for rule in rules:
        if rule.name in seen:
            problems.append(
                f"rule {rule.name!r} defined twice: {seen[rule.name]} and {rule.source}"
            )
        seen[rule.name] = rule.source
    if problems:
        raise RuleError(f"rules in {directory}", problems)
    return rules


_IDENTITY_FIELDS = ("activity_id", "institution_id", "source_id", "experiment_id", "variant_label")


def load_run(path: str | Path) -> RunConfig:
    """Load a run file: what all rules of a run share."""
    path = Path(path)
    data = _read_toml(path, f"run file {path}")
    problems: list[str] = []
    top = _Table(data, "", problems)
    table = top.table("identity", required=True)
    identity = None
    if table is not None:
        values = {f: table.get(f, str, required=True) for f in _IDENTITY_FIELDS}
        mip_era = table.get("mip_era", str, required=False)
        resolution = table.get("nominal_resolution", str, required=False)
        license_id = table.get("license_id", str, required=False)
        table.finish()
        if all(values.values()):
            identity = OutputIdentity(
                **values,
                mip_era=mip_era or "CMIP7",
                nominal_resolution=resolution,
                license_id=license_id,
            )
    model = ModelSetup()
    model_table = top.table("model", required=False)
    if model_table is not None:
        period = model_table.get("accumulation_period", str, required=False)
        model_table.finish()
        if period is not None:
            try:
                duration_seconds(period)
            except UnitsError as err:
                model_table._problem("accumulation_period", str(err))
            model = ModelSetup(accumulation_period=period)
    fragments = None
    rules_table = top.table("rules", required=False)
    if rules_table is not None:
        fragments_file = rules_table.get("fragments", str, required=False)
        rules_table.finish()
        if fragments_file:
            fragments_path = path.parent / fragments_file
            if not fragments_path.is_file():
                rules_table._problem("fragments", f"no file {fragments_path}")
            else:
                try:
                    fragments = load_fragments(fragments_path)
                except RuleError as err:
                    problems.extend(str(err).splitlines())
    input_dir, years, units_table = _input_table(top.table("input", required=False), path.parent)
    output_root, time_units = None, None
    output = top.table("output", required=False)
    if output is not None:
        root = output.get("root", str, required=True)
        time_units = output.get("time_units", str, required=False)
        output.finish()
        output_root = path.parent / root if root else None
    memory_budget, threads, workers = _compute_table(top.table("compute", required=False))
    top.finish()
    if problems:
        raise RuleError(f"run file {path}", problems)
    assert identity is not None
    return RunConfig(
        identity,
        model=model,
        fragments=fragments,
        input_dir=input_dir,
        years=years,
        units_table=units_table,
        output_root=output_root,
        time_units=time_units or RunConfig.time_units,
        source=path,
        memory_budget=memory_budget,
        threads=threads,
        workers=workers,
    )


def _compute_table(table: _Table | None) -> tuple[int | None, int | None, int | None]:
    """``[compute]``: ``memory_budget = "8 GB"``, ``threads = 4``, ``workers = 8``; optional."""
    if table is None:
        return None, None, None
    text = table.get("memory_budget", str, required=False)
    threads = table.get("threads", int, required=False)
    workers = table.get("workers", int, required=False)
    table.finish()
    budget = None
    if text is not None:
        try:
            budget = parse_bytes(text)
        except ValueError:
            table._problem("memory_budget", f"{text!r} is not a size like '8 GB'")
    if threads is not None and threads < 1:
        table._problem("threads", f"must be at least 1, not {threads}")
        threads = None
    if workers is not None and workers < 1:
        table._problem("workers", f"must be at least 1, not {workers}")
        workers = None
    return budget, threads, workers


def _input_table(
    table: _Table | None, base: Path
) -> tuple[Path | None, tuple[int, int] | None, str | None]:
    if table is None:
        return None, None, None
    directory = table.get("directory", str, required=True)
    value = table.get("years", list, required=False)
    units = table.get("units", str, required=False)
    if units is not None and not re.fullmatch(r"[\w.]+:\w+", units):
        table._problem("units", f"expected 'module:name' of a units table, got {units!r}")
    table.finish()
    years = None
    if value is not None:
        if len(value) != 2 or not all(
            isinstance(v, int) and not isinstance(v, bool) for v in value
        ):
            table._problem("years", f"expected [first, last] as two integers, got {value!r}")
        elif value[0] > value[1]:
            table._problem("years", f"first year {value[0]} is after last year {value[1]}")
        else:
            years = (value[0], value[1])
    return (base / directory if directory else None), years, units

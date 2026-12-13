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

    [model]                     # optional: how the model wrote its output
    accumulation_period = "1 hour"  # for deaccumulate; set by time step and output frequency

    [input]                     # optional here, required to run
    directory = "outdata/oifs"  # relative to the run file
    years = [2000, 2009]        # optional: first and last year
    units = "awiesm3.units:XIOS"  # optional: model units table for files without units

    [output]                    # optional here, required to run
    root = "cmorized"           # relative to the run file
    time_units = "days since 1850-01-01"  # optional
"""

import difflib
import re
import tomllib
from collections.abc import Iterable
from pathlib import Path
from typing import Any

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
from toypycmor.rules.model import Rule, RunConfig, StepCall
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


def _steps(top: _Table) -> tuple[StepCall, ...]:
    value = top.get("steps", list, required=True)
    if value is None:
        return ()
    if not value:
        top._problem("steps", "empty; a rule needs at least one step")
    calls = []
    for position, entry in enumerate(value, start=1):
        where = f"steps[{position}]"
        if not isinstance(entry, dict):
            top.problems.append(f"{where}: expected a table, got {type(entry).__name__}")
            continue
        name = entry.get("step")
        if name is None:
            top.problems.append(f"{where}: no 'step' key")
            continue
        if not isinstance(name, str) or not _STEP_NAME.fullmatch(name):
            top.problems.append(
                f"{where}.step: {name!r} is not a step name "
                "(a built-in like 'convert_units', or 'module:function')"
            )
            continue
        params = {k: v for k, v in entry.items() if k != "step"}
        calls.append(StepCall(name, params, position))
    return tuple(calls)


def _variable(rule: _Table) -> VariableSpec | None:
    text = rule.get("compound_name", str, required=True)
    if text is None:
        return None
    try:
        return VariableSpec.from_tables(CompoundName.parse(text))
    except (CompoundNameError, TableError) as err:
        rule._problem("compound_name", str(err))
        return None


def load_rule(path: str | Path) -> Rule:
    """Load one rule file. Raises ``RuleError`` listing every problem."""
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
    steps = _steps(top)
    top.finish()
    what = f"rule {name!r} ({path})" if name else f"rule file {path}"
    if problems:
        raise RuleError(what, problems)
    assert name and variable and inputs and grid
    return Rule(name, variable, inputs, grid, processing, steps, source=path)


def load_rules(directory: str | Path, pattern: str = "*.toml") -> list[Rule]:
    """Load every rule file in ``directory`` (sorted by name). Rule names must be unique.

    Files that fail are all reported together.
    """
    directory = Path(directory)
    rules, problems = [], []
    for path in sorted(directory.glob(pattern)):
        try:
            rules.append(load_rule(path))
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
    input_dir, years, units_table = _input_table(top.table("input", required=False), path.parent)
    output_root, time_units = None, None
    output = top.table("output", required=False)
    if output is not None:
        root = output.get("root", str, required=True)
        time_units = output.get("time_units", str, required=False)
        output.finish()
        output_root = path.parent / root if root else None
    top.finish()
    if problems:
        raise RuleError(f"run file {path}", problems)
    assert identity is not None
    return RunConfig(
        identity,
        model=model,
        input_dir=input_dir,
        years=years,
        units_table=units_table,
        output_root=output_root,
        time_units=time_units or RunConfig.time_units,
        source=path,
    )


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

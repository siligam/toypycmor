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
    model:                            # optional: how the model wrote its output
      accumulation_period: 1 hour     # for deaccumulate; the time step times the output frequency
      finished_config: ../config/pi_finished_config.yaml   # optional: compared with the period
    input:                            # optional here, required to run
      directory: outdata/oifs         # relative to the run file
      years: [2000, 2009]             # optional: first and last year
      units: awiesm3.units:XIOS       # optional: model units table for files without units
    output:                           # optional here, required to run
      root: cmorized                  # relative to the run file
      time_units: days since 1850-01-01   # optional
    rule_set: rules.yaml              # relative to the run file; or write the rule set inline
    select: [tas, rsut]               # optional: the rules to run when none are named

A **rule set** is what stays the same for a model setup: a default grid, a template for the
input file names, shared step lists ("fragments") and the rules::

    grid: {label: g271, description: "OpenIFS TCO95 ..."}     # a rule may override it
    input_pattern: 'atm_remapped_1m_{variable}_1m_\\d{4}-\\d{4}\\.nc$'   # {variable}: the input's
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
from collections.abc import Iterable
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml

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
from toypycmor.rules.model import Fragments, Rule, RuleSet, RunConfig, StepCall
from toypycmor.rules.yamlio import read_yaml
from toypycmor.units import UnitsError, duration_seconds

_STEP_NAME = re.compile(r"[A-Za-z_]\w*|[A-Za-z_][\w.]*:[A-Za-z_]\w*")
_RULE_SET_KEYS = ("grid", "input_pattern", "fragments", "rules")


class RuleError(ValueError):
    """A rule or run file with problems. ``problems`` lists them, each naming its field."""

    def __init__(self, what: str, problems: list[str]) -> None:
        self.what = what
        self.problems = list(problems)
        super().__init__(what + ":\n" + "\n".join(f"  {p}" for p in self.problems))


class _Table:
    """Reads one mapping, recording problems instead of raising."""

    def __init__(self, data: Any, where: str, problems: list[str]) -> None:
        self.where = where
        self.problems = problems
        self.used: set[str] = set()
        if isinstance(data, dict):
            self.data: dict[str, Any] = data
        else:
            self.data = {}
            self._problem("", f"expected a mapping, got {type(data).__name__}")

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
        # A whole number is fine where a float is expected; booleans are not numbers here.
        if float in kinds and isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        if not isinstance(value, kinds) or (isinstance(value, bool) and bool not in kinds):
            names = " or ".join(k.__name__ for k in kinds)
            hint = ""
            if str in kinds and isinstance(value, (bool, int, float)):
                hint = " (YAML read it as a number or boolean; put it in quotes to keep it text)"
            self._problem(key, f"expected {names}, got {type(value).__name__} {value!r}{hint}")
            return None
        return value

    def table(self, key: str, *, required: bool) -> _Table | None:
        value = self.get(key, dict, required=required)
        return None if value is None else _Table(value, self._path(key), self.problems)

    def finish(self, extra_allowed: Iterable[str] = ()) -> None:
        allowed = self.used | set(extra_allowed)
        for key in self.data:
            if key not in allowed:
                close = difflib.get_close_matches(str(key), sorted(map(str, allowed)), n=1)
                hint = f"; did you mean {close[0]!r}?" if close else ""
                self._problem(str(key), f"unknown key{hint}")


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


def _inputs(value: Any, where: str, problems: list[str], template: str | None) -> InputSpec | None:
    """``{tisr: J m-2, tsr: {units: J m-2, pattern: ...}}``, or just a list of names."""
    if isinstance(value, list):
        if not all(isinstance(v, str) for v in value):
            problems.append(f"{where}: a list of inputs holds names (text)")
            return None
        value = dict.fromkeys(value)
    table = _Table(value, where, problems)
    items = []
    for name, spec in table.data.items():
        if not isinstance(name, str):
            table._problem(str(name), f"input names are text; quote {name!r}")
            continue
        variable = units = pattern = None
        if isinstance(spec, str):
            units = spec
        elif isinstance(spec, dict):
            sub = _Table(spec, table._path(name), problems)
            variable = sub.get("variable", str, required=False)
            units = sub.get("units", str, required=False)
            pattern = sub.get("pattern", str, required=False)
            sub.finish()
        elif spec is not None:
            hint = " (put it in quotes to keep it text)" if isinstance(spec, (int, float)) else ""
            table._problem(
                name,
                f"expected units (text) or a mapping of units, pattern, variable; "
                f"got {spec!r}{hint}",
            )
            continue
        if pattern is None and template is not None:
            pattern = template.replace("{variable}", re.escape(variable or name))
        if pattern is not None:
            try:
                re.compile(pattern)
            except re.error as err:
                table._problem(name, f"pattern is not a valid regular expression: {err}")
        items.append(Input(name, variable or "", units, pattern))
    if not items and not problems:
        table._problem("", "a rule needs at least one input")
    return InputSpec(items) if items else None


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
    if not value:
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


def _fragments(table: _Table, source: Path) -> Fragments:
    """``fragments: {finish: [set_time_bounds, ...]}``: steps only, no ``use`` inside."""
    section = table.table("fragments", required=False)
    lists: dict[str, tuple[StepCall, ...]] = {}
    if section is not None:
        for name, value in section.data.items():
            section.used.add(name)
            lists[str(name)] = _steps(
                value, section._path(str(name)), Fragments({}), table.problems, in_fragment=True
            )
    return Fragments(MappingProxyType(lists), source=source)


def _variable(rule: _Table) -> VariableSpec | None:
    text = rule.get("compound_name", str, required=True)
    if text is None:
        return None
    try:
        return VariableSpec.from_tables(CompoundName.parse(text))
    except (CompoundNameError, TableError) as err:
        rule._problem("compound_name", str(err))
        return None


def _rule(
    name: str,
    table: _Table,
    fragments: Fragments,
    default_grid: dict[str, Any] | None,
    template: str | None,
    source: Path,
) -> Rule | None:
    problems = table.problems
    variable = _variable(table)
    table.used.add("inputs")
    if "inputs" in table.data:
        inputs = _inputs(table.data["inputs"], table._path("inputs"), problems, template)
    else:
        table._problem("inputs", "missing")
        inputs = None
    grid_data = {**(default_grid or {}), **(table.data.get("grid") or {})}
    table.used.add("grid")
    if not grid_data:
        table._problem("grid", "missing (set it on the rule, or once at the top of the rule set)")
        grid = None
    else:
        grid = _grid(_Table(grid_data, table._path("grid"), problems))
    processing = _processing(table.table("processing", required=False))
    table.used.add("steps")
    if "steps" in table.data:
        steps = _steps(table.data["steps"], table._path("steps"), fragments, problems)
    else:
        table._problem("steps", "missing")
        steps = ()
    table.finish()
    if variable is None or inputs is None or grid is None:
        return None
    return Rule(name, variable, inputs, grid, processing, steps, source=source)


def _rule_set(top: _Table, source: Path) -> RuleSet:
    """The ``grid``, ``input_pattern``, ``fragments`` and ``rules`` keys of ``top``."""
    problems = top.problems
    template = top.get("input_pattern", str, required=False)
    if template is not None and "{variable}" not in template:
        top._problem("input_pattern", "must contain {variable}, where each input's name goes")
        template = None
    grid_table = top.table("grid", required=False)
    default_grid = None if grid_table is None else dict(grid_table.data)
    fragments = _fragments(top, source)
    rules_table = top.table("rules", required=False)
    rules: dict[str, Rule] = {}
    if rules_table is not None:
        for key, value in rules_table.data.items():
            rules_table.used.add(key)
            if not isinstance(key, str):
                rules_table._problem(str(key), f"rule names are text; quote {key!r}")
                continue
            rule = _rule(
                key,
                _Table(value, rules_table._path(key), problems),
                fragments,
                default_grid,
                template,
                source,
            )
            if rule is not None:
                rules[key] = rule
    return RuleSet(MappingProxyType(rules), fragments, source)


def load_rule_set(path: str | Path) -> RuleSet:
    """Load a rule set file. Raises ``RuleError`` listing every problem."""
    path = Path(path)
    what = f"rule set {path}"
    problems: list[str] = []
    top = _Table(_read(path, what), "", problems)
    rule_set = _rule_set(top, path)
    top.finish()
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


_IDENTITY_FIELDS = ("activity_id", "institution_id", "source_id", "experiment_id", "variant_label")


def load_run(path: str | Path) -> RunConfig:
    """Load a run file: what all rules of a run share, and the rules themselves."""
    path = Path(path)
    problems: list[str] = []
    top = _Table(_read(path, f"run file {path}"), "", problems)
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
        config_file = model_table.get("finished_config", str, required=False)
        model_table.finish()
        if period is not None:
            try:
                duration_seconds(period)
            except UnitsError as err:
                model_table._problem("accumulation_period", str(err))
        config_path = None
        if config_file is not None:
            config_path = path.parent / config_file
            if not config_path.is_file():
                model_table._problem("finished_config", f"no file {config_path}")
        model = ModelSetup(accumulation_period=period, finished_config=config_path)
    rule_set = _run_rule_set(top, path, problems)
    select = top.get("select", list, required=False)
    if select is not None and not all(isinstance(n, str) for n in select):
        top._problem("select", f"expected a list of rule names, got {select!r}")
        select = None
    elif select is not None and rule_set is not None:
        problems += [f"select: {m}" for m in _unknown_rules(select, list(rule_set.rules))]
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
        rules=rule_set.rules if rule_set else MappingProxyType({}),
        fragments=rule_set.fragments if rule_set else None,
        select=tuple(select) if select is not None else None,
        input_dir=input_dir,
        years=years,
        units_table=units_table,
        output_root=output_root,
        time_units=time_units or RunConfig.time_units,
        source=path,
    )


def _run_rule_set(top: _Table, path: Path, problems: list[str]) -> RuleSet | None:
    """The run file's rule set: in the file named by ``rule_set``, or written inline."""
    named = top.get("rule_set", str, required=False)
    inline = [k for k in _RULE_SET_KEYS if k in top.data]
    if named is not None and inline:
        top.used.update(inline)
        top._problem(
            "rule_set",
            f"give either a rule set file or the rule set inline, not both ({', '.join(inline)})",
        )
        return None
    if named is not None:
        rule_set_path = path.parent / named
        if not rule_set_path.is_file():
            top._problem("rule_set", f"no file {rule_set_path}")
            return None
        try:
            return load_rule_set(rule_set_path)
        except RuleError as err:
            problems.extend(str(err).splitlines())
            return None
    return _rule_set(top, path) if inline else None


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

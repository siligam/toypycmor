"""What a rule set and a run file become after loading."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

from toypycmor.contract import (
    Contract,
    Grid,
    InputSpec,
    ModelSetup,
    OutputIdentity,
    Processing,
    VariableSpec,
    build_contract,
)


def _freeze(value: Any) -> Any:
    """Read-only copies of YAML values: mappings stay mappings, lists become tuples."""
    if isinstance(value, dict):
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(v) for v in value)
    return value


def periods(years: tuple[int, int], per_file: int | None) -> list[tuple[int, int]]:
    """Split the years ``(first, last)`` into the periods that get one file each.

    Periods start at multiples of ``per_file`` (the calendar), so a run from 1855 with 10 years per
    file gives 1855-1859, 1860-1869, ... and ends with a shorter piece. ``None`` means one period.
    """
    first, last = years
    if per_file is None:
        return [(first, last)]
    if per_file < 1:
        raise ValueError(f"years per file must be a positive integer, got {per_file}")
    result = []
    start = first
    while start <= last:
        end = min((start // per_file + 1) * per_file - 1, last)
        result.append((start, end))
        start = end + 1
    return result


@dataclass(frozen=True)
class StepCall:
    """One entry of a rule's step list: a step name and its parameters, not yet checked.

    Built-in steps have plain names (``convert_units``); model steps are ``module:function``
    (``awiesm3.steps:xios_time``). The parameters are checked against the step's schema when
    the pipeline is validated.
    """

    name: str
    params: Mapping[str, Any]
    position: int  # 1-based, for messages
    fragment: str | None = None  # the shared fragment this step came from, if any

    def __init__(
        self,
        name: str,
        params: Mapping[str, Any],
        position: int,
        fragment: str | None = None,
    ) -> None:
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "params", _freeze(dict(params)))
        object.__setattr__(self, "position", position)
        object.__setattr__(self, "fragment", fragment)

    @property
    def is_model_step(self) -> bool:
        return ":" in self.name

    def __hash__(self) -> int:
        return hash((self.name, self.position, tuple(sorted(self.params))))


@dataclass(frozen=True)
class Rule:
    """One rule: one output variable, its named inputs, its grid and the step list."""

    name: str
    variable: VariableSpec
    inputs: InputSpec
    grid: Grid
    processing: Processing
    steps: tuple[StepCall, ...]
    source: Path | None = None

    def contract(self, identity: OutputIdentity, model: ModelSetup | None = None) -> Contract:
        return build_contract(
            self.variable, identity, self.inputs, self.grid, self.processing, model
        )


@dataclass(frozen=True)
class Fragments:
    """Named step lists that rules include with ``use: name``. See ``load_rule_set``."""

    lists: Mapping[str, tuple[StepCall, ...]]
    source: Path | None = None


@dataclass(frozen=True)
class RuleSet:
    """Rules that share fragments, a default grid and an input file-name template.

    Stable for a model setup: the same rule set serves every experiment of that setup.
    """

    rules: Mapping[str, Rule]
    fragments: Fragments
    source: Path | None = None


@dataclass(frozen=True)
class RunConfig:
    """What all rules of a run share (identity, where inputs are and outputs go), and its rules."""

    identity: OutputIdentity
    model: ModelSetup = field(default_factory=ModelSetup)
    rules: Mapping[str, Rule] = field(default_factory=lambda: MappingProxyType({}))
    fragments: Fragments | None = None
    select: tuple[str, ...] | None = None  # the rules to run when none are named
    input_dir: Path | None = None
    years: tuple[int, int] | None = None
    units_table: str | None = None
    time_stamps: str | None = None
    """Where in its period a time value sits (start, middle, end), for files without bounds."""
    output_root: Path | None = None
    years_per_file: int | None = None
    """Years in each output file; ``None``: one file for the run's years. See ``periods``."""
    time_units: str = "days since 1850-01-01"
    source: Path | None = None

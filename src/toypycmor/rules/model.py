"""What a rule file and a run file become after loading."""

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
    """Read-only copies of TOML values: tables become mappings, arrays tuples."""
    if isinstance(value, dict):
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(v) for v in value)
    return value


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
    """Named step lists that rules include with ``use = "name"``. See ``load_fragments``."""

    lists: Mapping[str, tuple[StepCall, ...]]
    source: Path | None = None


@dataclass(frozen=True)
class RunConfig:
    """What all rules of a run share: the identity, where inputs are and outputs go."""

    identity: OutputIdentity
    model: ModelSetup = field(default_factory=ModelSetup)
    fragments: Fragments | None = None
    input_dir: Path | None = None
    years: tuple[int, int] | None = None
    units_table: str | None = None
    output_root: Path | None = None
    time_units: str = "days since 1850-01-01"
    source: Path | None = None
    memory_budget: int | None = None
    """Bytes; ``diagnose`` warns when its estimate is above it. From ``[compute] memory_budget``."""
    threads: int | None = None
    """Threads (per worker, with ``workers``) the estimate assumes. From ``[compute] threads``."""
    workers: int | None = None
    """Distributed workers the estimate assumes; it is then per worker. ``[compute] workers``."""

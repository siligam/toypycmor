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

    def __init__(self, name: str, params: Mapping[str, Any], position: int) -> None:
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "params", _freeze(dict(params)))
        object.__setattr__(self, "position", position)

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
class RunConfig:
    """What all rules of a run share: the identity, where inputs are and outputs go."""

    identity: OutputIdentity
    model: ModelSetup = field(default_factory=ModelSetup)
    input_dir: Path | None = None
    years: tuple[int, int] | None = None
    units_table: str | None = None
    output_root: Path | None = None
    time_units: str = "days since 1850-01-01"
    source: Path | None = None

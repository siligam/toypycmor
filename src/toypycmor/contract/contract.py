"""The contract: what one rule's output must look like, and what its inputs must be."""

from dataclasses import dataclass, field

from toypycmor.contract.compound import CompoundName
from toypycmor.contract.parts import Grid, InputSpec, ModelSetup, OutputIdentity, Processing
from toypycmor.contract.variable import VariableSpec


@dataclass(frozen=True)
class Contract:
    """Read-only. Built with ``build_contract``; checks and steps only read it."""

    variable: VariableSpec
    identity: OutputIdentity
    inputs: InputSpec
    grid: Grid
    processing: Processing = field(default_factory=Processing)
    model: ModelSetup = field(default_factory=ModelSetup)

    @property
    def output_name(self) -> str:
        """Name of the output variable in the file (``tas``)."""
        return self.variable.out_name

    @property
    def compound_name(self) -> CompoundName:
        return self.variable.compound_name


def build_contract(
    variable: str | CompoundName | VariableSpec,
    identity: OutputIdentity,
    inputs: InputSpec,
    grid: Grid,
    processing: Processing | None = None,
    model: ModelSetup | None = None,
) -> Contract:
    """The one way to build a contract.

    ``variable`` may be a compound name (looked up in the vendored CMOR tables) or a ready
    ``VariableSpec``.
    """
    spec = variable if isinstance(variable, VariableSpec) else VariableSpec.from_tables(variable)
    return Contract(spec, identity, inputs, grid, processing or Processing(), model or ModelSetup())

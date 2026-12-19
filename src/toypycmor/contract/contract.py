"""The contract: what one rule's output must look like, and what its inputs must be."""

from dataclasses import dataclass, field, replace

from toypycmor.contract.compound import CompoundName
from toypycmor.contract.parts import Grid, InputSpec, ModelSetup, OutputIdentity, Processing
from toypycmor.contract.variable import Axis, VariableSpec

# The cell index of an unstructured grid (esgvoc grid_axis i_index): the one horizontal
# dimension, in place of latitude and longitude.
CELL_AXIS = Axis(
    key="i_index",
    out_name="i",
    standard_name="",
    long_name="cell index along first dimension",
    units="1",
    axis="",
    positive="",
    stored_direction="increasing",
    must_have_bounds=False,
    value=None,
    requested=(),
    valid_min=None,
    valid_max=None,
    tolerance=None,
)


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

    @property
    def unstructured(self) -> bool:
        return self.grid.type == "unstructured"

    @property
    def dimension_axes(self) -> tuple[Axis, ...]:
        """The output's dimensions in CF order (T, Z, Y, X), as the file has them.

        The table's on a regular grid. On an unstructured grid latitude and longitude are not
        dimensions: one cell index ``i`` takes their place.
        """
        axes = self.variable.dimension_axes
        if not self.unstructured:
            return axes
        out: list[Axis] = []
        for axis in axes:
            if axis.axis in ("X", "Y"):
                if CELL_AXIS not in out:
                    out.append(CELL_AXIS)
            else:
                out.append(axis)
        return tuple(out)

    @property
    def horizontal_axes(self) -> tuple[Axis, ...]:
        """Latitude and longitude (Y, X) under the names the file has them.

        On a regular grid the table's dimensions (``lat``, ``lon``). On an unstructured grid
        auxiliary coordinates on ``i``, named (and long-named) ``latitude`` and ``longitude`` as
        esgvoc's grid variables are.
        """
        axes = tuple(a for a in self.variable.dimension_axes if a.axis in ("X", "Y"))
        if not self.unstructured:
            return axes
        return tuple(replace(a, out_name=a.standard_name, long_name=a.standard_name) for a in axes)

    def horizontal_bounds_name(self, axis: Axis) -> str:
        """``lat_bnds`` on a regular grid; ``vertices_latitude`` on an unstructured one."""
        if self.unstructured:
            return f"vertices_{axis.out_name}"
        return f"{axis.out_name}_bnds"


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

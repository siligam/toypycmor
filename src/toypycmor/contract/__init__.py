"""The contract and its parts. Imports nothing from checks, steps or I/O."""

from toypycmor.contract.compound import CompoundName, CompoundNameError
from toypycmor.contract.contract import CELL_AXIS, Contract, build_contract
from toypycmor.contract.parts import (
    GRID_TYPES,
    Grid,
    Input,
    InputSpec,
    ModelSetup,
    OutputIdentity,
    ParentRun,
    Processing,
)
from toypycmor.contract.variable import Axis, TableError, VariableSpec

__all__ = [
    "CELL_AXIS",
    "GRID_TYPES",
    "Axis",
    "CompoundName",
    "CompoundNameError",
    "Contract",
    "Grid",
    "Input",
    "InputSpec",
    "ModelSetup",
    "OutputIdentity",
    "ParentRun",
    "Processing",
    "TableError",
    "VariableSpec",
    "build_contract",
]

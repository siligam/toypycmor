"""The contract and its parts. Imports nothing from checks, steps or I/O."""

from toypycmor.contract.compound import CompoundName, CompoundNameError
from toypycmor.contract.contract import Contract, build_contract
from toypycmor.contract.parts import (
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

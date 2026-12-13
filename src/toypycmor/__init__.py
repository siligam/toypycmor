"""toypycmor: a prototype of a CMORization architecture.

A contract says what the output must look like, steps declare what they need, provide and
invalidate, and the real data is checked before and after every step. See DESIGN.md.
"""

from toypycmor import accessor as _accessor  # noqa: F401  (registers ds.cmor)
from toypycmor.checks import CheckReport, CheckResult, Finding, Status, run_checks
from toypycmor.contract import (
    CompoundName,
    Contract,
    Grid,
    Input,
    InputSpec,
    OutputIdentity,
    Processing,
    VariableSpec,
    build_contract,
)

__version__ = "0.1.0"

__all__ = [
    "CheckReport",
    "CheckResult",
    "CompoundName",
    "Contract",
    "Finding",
    "Grid",
    "Input",
    "InputSpec",
    "OutputIdentity",
    "Processing",
    "Status",
    "VariableSpec",
    "build_contract",
    "run_checks",
]

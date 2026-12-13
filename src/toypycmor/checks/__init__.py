"""Checks: one global registry of named checks, each returning pass, fail or na."""

from toypycmor.checks import file as _file  # noqa: F401  (registers checks)
from toypycmor.checks import inputs as _inputs  # noqa: F401  (registers checks)
from toypycmor.checks import output as _output  # noqa: F401  (registers checks)
from toypycmor.checks.registry import (
    CHECKS,
    Check,
    UnknownCheckError,
    check,
    get_check,
    run_checks,
)
from toypycmor.checks.result import CheckReport, CheckResult, Finding, Status

__all__ = [
    "CHECKS",
    "Check",
    "CheckReport",
    "CheckResult",
    "Finding",
    "Status",
    "UnknownCheckError",
    "check",
    "get_check",
    "run_checks",
]

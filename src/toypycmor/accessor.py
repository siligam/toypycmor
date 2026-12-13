"""The ``ds.cmor`` accessor."""

from collections.abc import Iterable

import xarray as xr

from toypycmor.checks import CheckReport, run_checks
from toypycmor.checks.registry import Scope
from toypycmor.contract import Contract
from toypycmor.pipeline import Pipeline
from toypycmor.run import RunResult, run


@xr.register_dataset_accessor("cmor")
class CmorAccessor:
    def __init__(self, ds: xr.Dataset) -> None:
        self._ds = ds

    def check(
        self,
        contract: Contract,
        *,
        scope: Scope | None = None,
        names: Iterable[str] | None = None,
    ) -> CheckReport:
        """Run the contract's checks on this dataset. Works on any dataset, also written files."""
        return run_checks(self._ds, contract, scope=scope, names=names)

    def run(self, pipeline: Pipeline) -> RunResult:
        """Run a validated pipeline on this dataset, checking before and after every step."""
        return run(pipeline, self._ds)

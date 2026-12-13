"""File checks: global attributes, checked on a written and reopened file."""

import xarray as xr

from toypycmor import cv
from toypycmor.checks.registry import check
from toypycmor.checks.result import CheckResult, Status
from toypycmor.contract import Contract


@check("global_attributes_valid", scope="file")
def global_attributes_valid(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """esgvoc accepts the global attributes: all required ones present, every term known."""
    problems = cv.validate_global_attributes(ds.attrs)
    if problems:
        return CheckResult("global_attributes_valid", Status.FAIL, "", "; ".join(problems))
    return CheckResult("global_attributes_valid", Status.PASS)


def _expected(contract: Contract) -> dict[str, str]:
    ident, cn = contract.identity, contract.variable.compound_name
    return {
        "variable_id": contract.variable.out_name,
        "branded_variable": cn.branded_name,
        "frequency": cn.frequency,
        "region": cn.region,
        "realm": cn.realm,
        "grid_label": contract.grid.label,
        "activity_id": ident.activity_id,
        "institution_id": ident.institution_id,
        "source_id": ident.source_id,
        "experiment_id": ident.experiment_id,
        "variant_label": ident.variant_label,
    }


@check("global_attributes_match", scope="file")
def global_attributes_match(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """The global attributes describe this contract (valid terms can still be the wrong ones)."""
    wrong = [
        f"{key}={ds.attrs.get(key)!r} (expected {want!r})"
        for key, want in _expected(contract).items()
        if ds.attrs.get(key) != want
    ]
    tracking = str(ds.attrs.get("tracking_id", ""))
    if not tracking.startswith(cv.TRACKING_PREFIX):
        wrong.append(f"tracking_id={tracking!r} (expected {cv.TRACKING_PREFIX}<uuid>)")
    if wrong:
        return CheckResult("global_attributes_match", Status.FAIL, "", "; ".join(wrong))
    return CheckResult("global_attributes_match", Status.PASS)

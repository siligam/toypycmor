import pytest
import xarray as xr

import toypycmor  # noqa: F401  (registers ds.cmor)
from toypycmor.checks import (
    CHECKS,
    CheckResult,
    Finding,
    Status,
    UnknownCheckError,
    check,
    run_checks,
)

OUTPUT_CHECKS = {
    "bounds_shape_valid",
    "bounds_values_consistent",
    "coordinate_attrs_correct",
    "coordinate_values_in_range",
    "coordinates_attr_consistent",
    "coordinates_monotonic",
    "dimensions_correct",
    "fill_value_set",
    "frequency_matches",
    "output_present",
    "scalar_coordinates_correct",
    "spatial_bounds_present",
    "time_bounds_present",
    "time_midpoint_correct",
    "units_correct",
    "units_known",
    "time_method_matches",
    "variable_attrs_correct",
    "vertical_levels_correct",
}
INPUT_CHECKS = {"inputs_present", "input_units_match"}
FILE_CHECKS = {"global_attributes_valid", "global_attributes_match"}


def test_the_registered_checks():
    # Steps name checks in requires/provides/invalidates, so the set is part of the interface.
    assert {n for n, c in CHECKS.items() if c.scope == "output"} == OUTPUT_CHECKS
    assert {n for n, c in CHECKS.items() if c.scope == "input"} == INPUT_CHECKS
    assert {n for n, c in CHECKS.items() if c.scope == "file"} == FILE_CHECKS
    assert all(c.description for c in CHECKS.values())


def test_scope_and_names_select_checks(tas_contract, make_cmorized):
    ds = make_cmorized(tas_contract)
    assert {r.name for r in run_checks(ds, tas_contract, scope="input")} == INPUT_CHECKS
    assert len(run_checks(ds, tas_contract)) == len(CHECKS)
    assert [r.name for r in run_checks(ds, tas_contract, names=["units_known"])] == ["units_known"]


def test_unknown_check_name_lists_known_ones(tas_contract, make_cmorized):
    with pytest.raises(UnknownCheckError, match="units_correct"):
        run_checks(make_cmorized(tas_contract), tas_contract, names=["unit_correct"])


def test_names_are_unique():
    with pytest.raises(ValueError, match="already registered"):
        check("units_known")(lambda ds, contract: CheckResult("units_known", Status.PASS))


def test_report_findings_and_text(tas_contract, make_xios_tas):
    report = make_xios_tas().cmor.check(tas_contract, scope="output")
    assert not report.ok
    finding = next(f for f in report.findings(step="rename") if f.check == "output_present")
    assert finding == Finding("output_present", "tas", finding.message, "rename")
    assert str(finding).startswith("[rename] output_present (tas): no 'tas'")
    assert "fail  output_present" in str(report)
    assert repr(report).startswith("CheckReport(")


def test_accessor_is_registered():
    assert hasattr(xr.Dataset(), "cmor")

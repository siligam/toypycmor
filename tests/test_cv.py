"""CMIP7 vocabularies through esgvoc (database cmip7 2.5.11 must be installed)."""

import dataclasses
from datetime import UTC, datetime

import numpy as np
import pytest
from conftest import EXAMPLES, FRAGMENTS, GRID, IDENTITY, MODEL, TAS

from toypycmor import cv
from toypycmor.contract import Grid, Input, InputSpec, build_contract
from toypycmor.rules import load_rules


def contract(compound=TAS, identity=IDENTITY, grid=GRID):
    return build_contract(compound, identity, InputSpec([Input("x", units="K")]), grid)


def test_the_awi_examples_pass():
    for rule in load_rules(EXAMPLES / "rules", fragments=FRAGMENTS):
        assert cv.check_contract(rule.contract(IDENTITY, MODEL)) == [], rule.name


def test_mistakes_are_named():
    identity = dataclasses.replace(
        IDENTITY,
        source_id="AWI-ESM9",
        experiment_id="historical",
        activity_id="ScenarioMIP",
        license_id=None,
        nominal_resolution="100km",
    )
    found = cv.check_contract(
        contract("atmos.tas.tavg-h2m-hxy-u.day.30S-90S", identity, Grid("gr"))
    )
    assert found == [
        "source_id: 'AWI-ESM9' is not a CMIP7 source term",
        "nominal_resolution: '100km' is not a CMIP7 nominal_resolution term; "
        "did you mean '100 km'?",
        "license_id: missing",
        "experiment_id: 'historical' belongs to activity 'CMIP', not 'ScenarioMIP'",
        "grid.label: 'gr' is not a CMIP7 grid_label term",
        "compound_name: atmos.tas.tavg-h2m-hxy-u.day.30S-90S is not requested; "
        "tas_tavg-h2m-hxy-u has: atmos.tas.tavg-h2m-hxy-u.1hr.glb, "
        "atmos.tas.tavg-h2m-hxy-u.6hr.glb, "
        "atmos.tas.tavg-h2m-hxy-u.day.glb, atmos.tas.tavg-h2m-hxy-u.mon.30S-90S, "
        "atmos.tas.tavg-h2m-hxy-u.mon.glb",
    ]


def test_case_of_a_term_matters():
    found = cv.check_contract(
        contract(identity=dataclasses.replace(IDENTITY, experiment_id="picontrol"))
    )
    assert found == [
        "experiment_id: 'picontrol' is not a CMIP7 experiment term; did you mean 'piControl'?"
    ]


def test_a_grid_for_another_region():
    found = cv.check_contract(contract("atmos.tas.tavg-h2m-hxy-u.mon.30S-90S"))
    assert found == ["grid.label: 'g271' covers region 'glb', the compound name says '30S-90S'"]


def test_file_name_and_directory():
    c = contract()
    assert cv.file_name(c, "200001-200112") == (
        "tas_tavg-h2m-hxy-u_mon_glb_g271_AWI-ESM3-5-2-cc-LR_piControl_r1i1p1f1_200001-200112.nc"
    )
    assert str(cv.directory(c, "v20261214")) == (
        "MIP-DRS7/CMIP7/CMIP/AWI/AWI-ESM3-5-2-cc-LR/piControl/r1i1p1f1/glb/mon/tas/"
        "tavg-h2m-hxy-u/g271/v20261214"
    )
    assert "AWI_" not in cv.file_name(c, "200001-200112")  # no institution in CMIP7 file names


def test_time_ranges():
    cftime = pytest.importorskip("cftime")
    months = np.array(["2000-01-16T12", "2001-12-16T12"], dtype="datetime64[ns]")
    assert cv.time_range(months, "mon") == "200001-200112"
    assert cv.time_range(months, "day") == "20000116-20011216"
    assert cv.time_range(months, "yr") == "2000-2001"
    days360 = np.array([cftime.Datetime360Day(1850, 2, 30), cftime.Datetime360Day(1850, 3, 1)])
    assert cv.time_range(days360, "day") == "18500230-18500301"


def test_global_attributes_pass_esgvoc_and_name_the_contract():
    when = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)
    attrs = cv.global_attributes(contract(), tracking_id=cv.new_tracking_id(), creation_date=when)
    assert cv.validate_global_attributes(attrs) == []
    assert attrs["creation_date"] == "2026-12-14T09:30:00Z"
    assert (attrs["vertical_label"], attrs["area_label"], attrs["forcing_index"]) == (
        "h2m",
        "u",
        "f1",
    )
    assert attrs["Conventions"] == "CF-1.12"


def test_esgvoc_refuses_bad_attributes():
    attrs = cv.global_attributes(
        contract(), tracking_id="not-a-handle", creation_date=datetime.now(UTC)
    )
    del attrs["region"]
    problems = cv.validate_global_attributes(attrs)
    assert "region: missing" in problems
    assert any("tracking_id" in p for p in problems)


def test_tracking_ids_differ():
    assert cv.new_tracking_id() != cv.new_tracking_id()


def test_wrong_database_version(monkeypatch):
    monkeypatch.setattr(cv, "DB_VERSION", "9.9.9")
    cv._api.cache_clear()
    try:
        with pytest.raises(cv.CVError, match=r"2.5.11 is active, toypycmor is pinned to 9.9.9"):
            cv.check_contract(contract())
    finally:
        monkeypatch.undo()
        cv._api.cache_clear()

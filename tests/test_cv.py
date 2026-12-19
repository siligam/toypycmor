"""CMIP7 vocabularies through esgvoc (database cmip7 2.5.11 must be installed)."""

import dataclasses
from datetime import UTC, datetime

import numpy as np
import pytest
from conftest import GRID, IDENTITY, MODEL, RULES, TAS

from toypycmor import cv
from toypycmor.contract import Grid, Input, InputSpec, build_contract


def contract(compound=TAS, identity=IDENTITY, grid=GRID):
    return build_contract(compound, identity, InputSpec([Input("x", units="K")]), grid)


def test_the_awi_examples_pass():
    for rule in RULES.values():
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


# Parent and branch attributes: required when the experiment has a parent.
assert IDENTITY.parent is not None
PARENT = IDENTITY.parent


def _with_parent(experiment="piControl", activity="CMIP", **changes):
    """The test contract for ``experiment``, its parent section changed (``parent=None``: none)."""
    parent = None if "parent" in changes else dataclasses.replace(PARENT, **changes)
    identity = dataclasses.replace(
        IDENTITY, experiment_id=experiment, activity_id=activity, parent=parent
    )
    return contract(identity=identity)


def test_the_parent_experiment_comes_from_the_vocabulary():
    assert cv.parent_of("piControl") == ("CMIP", "piControl-spinup", "CMIP7")
    assert cv.parent_of("historical") == ("CMIP", "piControl", "CMIP7")
    assert cv.parent_of("amip") is None
    assert cv.parent_of("no-such-experiment") is None


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (
            {"parent": None},
            "identity.parent: missing; piControl branches from piControl-spinup, so CMIP7 "
            "wants the parent run's variant_label, time_units, branch_time_in_parent and "
            "branch_time_in_child",
        ),
        (
            {"experiment_id": "piControl"},
            "identity.parent.experiment_id: 'piControl', but piControl's parent is "
            "'piControl-spinup'",
        ),
        (
            {"mip_era": "CMIP6"},
            "identity.parent.mip_era: 'CMIP6', but piControl's parent is 'CMIP7'",
        ),
        (
            {"source_id": "AWI-ESM9"},
            "identity.parent.source_id: 'AWI-ESM9' is not a CMIP7 source term",
        ),
        (
            {"variant_label": "r1i1p1"},
            "identity.parent.variant_label: 'r1i1p1' is not r<n>i<n>p<n>f<n>",
        ),
        (
            {"time_units": "seconds since 1850-01-01"},
            "identity.parent.time_units: 'seconds since 1850-01-01' is not 'days since <date>'",
        ),
    ],
)
def test_parent_mistakes_are_named(changes, message):
    assert cv.check_contract(_with_parent(**changes)) == [message]


def test_an_experiment_without_parent_takes_no_parent_section():
    assert cv.check_contract(_with_parent("amip", parent=None)) == []
    assert cv.check_contract(_with_parent("amip")) == [
        "identity.parent: amip has no parent experiment; leave the section out"
    ]


def test_the_parent_attributes_are_written_with_their_types():
    when = datetime(2026, 12, 19, tzinfo=UTC)
    attrs = cv.global_attributes(contract(), tracking_id=cv.new_tracking_id(), creation_date=when)
    assert cv.validate_global_attributes(attrs) == []
    assert {k: v for k, v in attrs.items() if k.startswith(("parent_", "branch_"))} == {
        "branch_time_in_child": 0.0,
        "branch_time_in_parent": 1826.0,
        "parent_activity_id": "CMIP",
        "parent_experiment_id": "piControl-spinup",
        "parent_mip_era": "CMIP7",
        "parent_source_id": "AWI-ESM3-5-2-cc-LR",  # this run's, when not given
        "parent_time_units": "days since 1850-01-01",
        "parent_variant_label": "r1i1p1f1",
    }
    assert all(type(attrs[k]) is float for k in ("branch_time_in_child", "branch_time_in_parent"))
    other = cv.global_attributes(
        _with_parent(source_id="AWI-ESM3-4-2-veg-HR"), tracking_id="x", creation_date=when
    )
    assert other["parent_source_id"] == "AWI-ESM3-4-2-veg-HR"


def test_the_universe_pin_is_the_one_the_cmip7_database_was_built_against():
    import sqlite3
    from contextlib import closing

    from esgvoc.core.service.configuration.home import EsgvocHome

    db = EsgvocHome.resolve().dbs_project_dir(cv.PROJECT) / f"{cv.DB_VERSION}.db"
    with closing(sqlite3.connect(db)) as conn:
        (version,) = conn.execute(
            "select value from _esgvoc_metadata where key = 'universe_version'"
        ).fetchone()
    assert version == cv.UNIVERSE_VERSION
    assert cv.INSTALL.endswith(f"universe@{version}")

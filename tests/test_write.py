"""Writing: CMIP7 names, atomic, reopened and checked; refusals leave nothing behind."""

import dataclasses

import netCDF4
import numpy as np
import pytest
import xarray as xr
from conftest import IDENTITY
from test_steps import CASES, inputs, pipeline, snapshot

from toypycmor import cv
from toypycmor.checks import run_checks
from toypycmor.contract import build_contract
from toypycmor.run import run
from toypycmor.write import WriteError, write


def files(root):
    return sorted(p.relative_to(root) for p in root.rglob("*") if p.is_file())


def produce(name, make_xios):
    p = pipeline(name)
    return p, run(p, inputs(name, make_xios))


@pytest.mark.usefixtures("awiesm3_steps")
@pytest.mark.parametrize("name", CASES)
def test_the_cases_are_written_and_pass_on_reopen(name, make_xios, tmp_path):
    p, result = produce(name, make_xios)
    before, meta = snapshot(result.dataset)
    labels = [r.label for r in result.record]
    written = write(result.dataset, p.contract, tmp_path, steps=labels, version="v20261214")
    assert written.report.ok
    assert files(tmp_path) == [written.path.relative_to(tmp_path)]
    assert written.path.parent.name == "v20261214"
    with xr.open_dataset(written.path) as ds:
        assert ds.attrs["tracking_id"] == written.tracking_id
        assert ds.attrs["history"].endswith(", ".join(labels))
        assert run_checks(ds, p.contract, scope="output").ok
    xr.testing.assert_identical(result.dataset, before)
    assert {
        n: (dict(v.attrs), dict(v.encoding)) for n, v in result.dataset.variables.items()
    } == meta


@pytest.mark.usefixtures("awiesm3_steps")
def test_the_file_on_disk(make_xios, tmp_path):
    """What CF and CMIP7 want, read back without xarray's decoding."""
    p, result = produce("tas", make_xios)
    path = write(result.dataset, p.contract, tmp_path).path
    with netCDF4.Dataset(path) as nc:
        assert nc["tas"].dtype == np.float32 and nc["tas"]._FillValue == np.float32(1e20)
        assert nc["tas"].coordinates == "height"
        for name in ("time", "lat", "lon", "height", "time_bnds", "lat_bnds", "lon_bnds"):
            assert "_FillValue" not in nc[name].ncattrs(), name
        for name in ("time_bnds", "lat_bnds", "lon_bnds"):
            assert "coordinates" not in nc[name].ncattrs(), name
        assert nc["time"].dtype == np.float64 and nc["time_bnds"].dtype == np.float64
        assert nc["time"].units == "days since 1850-01-01"
        assert nc["time"][0] == (nc["time_bnds"][0, 0] + nc["time_bnds"][0, 1]) / 2
        assert "coordinates" not in nc.ncattrs()


@pytest.mark.usefixtures("awiesm3_steps")
def test_each_file_gets_its_own_tracking_id(make_xios, tmp_path):
    p, result = produce("tas", make_xios)
    first = write(result.dataset, p.contract, tmp_path / "a")
    second = write(result.dataset, p.contract, tmp_path / "b")
    assert first.tracking_id != second.tracking_id


@pytest.mark.usefixtures("awiesm3_steps")
def test_an_existing_file_is_not_replaced_silently(make_xios, tmp_path):
    p, result = produce("tas", make_xios)
    first = write(result.dataset, p.contract, tmp_path, version="v20261214")
    with pytest.raises(FileExistsError):
        write(result.dataset, p.contract, tmp_path, version="v20261214")
    again = write(result.dataset, p.contract, tmp_path, version="v20261214", overwrite=True)
    assert again.path == first.path and again.tracking_id != first.tracking_id


@pytest.mark.usefixtures("awiesm3_steps")
def test_vocabulary_mistakes_stop_before_writing(make_xios, tmp_path):
    p, result = produce("tas", make_xios)
    bad = dataclasses.replace(IDENTITY, source_id="AWI-ESM9")
    contract = build_contract(p.contract.variable, bad, p.contract.inputs, p.contract.grid)
    with pytest.raises(WriteError, match="source_id: 'AWI-ESM9' is not a CMIP7 source term"):
        write(result.dataset, contract, tmp_path)
    assert files(tmp_path) == []


def test_unfinished_data_stops_before_writing(tas_contract, make_xios, tmp_path):
    with pytest.raises(WriteError, match=r"\[before writing\] output_present"):
        write(make_xios({"2t": "K"}), tas_contract, tmp_path)
    assert files(tmp_path) == []


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_file_failing_on_reopen_is_removed(make_xios, tmp_path, monkeypatch):
    p, result = produce("tas", make_xios)
    monkeypatch.setattr(cv, "validate_global_attributes", lambda attrs: ["license_id: pretend"])
    with pytest.raises(WriteError, match=r"global_attributes_valid: license_id: pretend"):
        write(result.dataset, p.contract, tmp_path)
    assert files(tmp_path) == []


def test_the_calendar_is_kept(tas_contract, make_cmorized, tmp_path):
    cftime = pytest.importorskip("cftime")
    ds = make_cmorized(tas_contract)
    edges = [cftime.Datetime360Day(2000 + m // 12, m % 12 + 1, 1) for m in range(25)]
    bounds = np.array([edges[:-1], edges[1:]], dtype=object).T
    mid = np.array([s + (e - s) / 2 for s, e in bounds], dtype=object)
    ds = ds.assign_coords(time=("time", mid, ds["time"].attrs))
    ds["time_bnds"] = (("time", "bnds"), bounds)
    path = write(ds, tas_contract, tmp_path).path
    assert path.name.endswith("_200001-200112.nc")
    with netCDF4.Dataset(path) as nc:
        assert nc["time"].calendar == "360_day"

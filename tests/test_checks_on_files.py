"""Checks give the same answer on a written and reopened file.

xarray moves things around on read: ``coordinates`` and time ``units`` go to ``.encoding``,
bounds come back as data variables.
"""

import pytest
import xarray as xr

from toypycmor.checks import run_checks


@pytest.mark.parametrize("which", ["tas_contract", "rsut_contract", "ta_contract"])
def test_checks_pass_on_a_reopened_file(which, request, make_cmorized, tmp_path):
    contract = request.getfixturevalue(which)
    path = tmp_path / "out.nc"
    make_cmorized(contract).to_netcdf(path)
    with xr.open_dataset(path) as ds:
        report = run_checks(ds, contract, scope="output")
    assert report.ok, str(report)

"""Cost rule: no check reads the output data variable.

Checks must be cheap on a login node against a large archive: metadata and small coordinate or
bounds arrays only. The data variable here is a Dask array over a source that counts reads.
Every registered check runs, so a new check that reads the data fails this test.
"""

import dask.array as da
import numpy as np
import pytest

from toypycmor.checks import run_checks


class CountingSource:
    """Array-like that counts reads of actual data.

    Empty reads don't count: ``da.from_array`` reads a zero-size slice once to learn the meta.
    """

    def __init__(self, array: np.ndarray) -> None:
        self._array = array
        self.shape, self.dtype, self.ndim = array.shape, array.dtype, array.ndim
        self.reads = 0

    def __getitem__(self, key):
        result = self._array[key]
        if result.size:
            self.reads += 1
        return result


@pytest.mark.parametrize("which", ["tas_contract", "rsut_contract", "ta_contract"])
def test_no_check_reads_the_data_variable(which, request, make_cmorized):
    contract = request.getfixturevalue(which)
    ds = make_cmorized(contract)
    name = contract.output_name
    source = CountingSource(ds[name].values)
    ds[name] = ds[name].copy(data=da.from_array(source, chunks=6))

    run_checks(ds, contract)  # every check, input checks too
    assert source.reads == 0

    output = run_checks(ds, contract, scope="output")
    assert output.ok, str(output)
    assert source.reads == 0


def test_the_counter_sees_reads(tas_contract, make_cmorized):
    ds = make_cmorized(tas_contract)
    source = CountingSource(ds["tas"].values)
    ds["tas"] = ds["tas"].copy(data=da.from_array(source, chunks=6))
    ds["tas"].mean().compute()
    assert source.reads > 0

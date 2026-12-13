"""Contracts for the acceptance cases and datasets built to match them.

``cmorized(contract)`` builds a dataset that should pass every output check, driven only by
the table entries; if it doesn't, either a check or the tables disagree with us.
"""

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from toypycmor.contract import (
    Contract,
    Grid,
    Input,
    InputSpec,
    OutputIdentity,
    build_contract,
)

IDENTITY = OutputIdentity(
    activity_id="CMIP",
    institution_id="AWI",
    source_id="AWI-ESM3-5-2-cc-LR",
    experiment_id="piControl",
    variant_label="r1i1p1f1",
)
GRID = Grid(label="gr", description="OpenIFS TCO95 interpolated by XIOS to 400 x 192")

TAS = "atmos.tas.tavg-h2m-hxy-u.mon.glb"
RSUT = "atmos.rsut.tavg-u-hxy-u.mon.glb"
TA = "atmos.ta.tavg-p19-hxy-air.mon.glb"


@pytest.fixture
def tas_contract() -> Contract:
    return build_contract(TAS, IDENTITY, InputSpec([Input("2t", units="K")]), GRID)


@pytest.fixture
def rsut_contract() -> Contract:
    inputs = InputSpec([Input("tisr", units="J m-2"), Input("tsr", units="J m-2")])
    return build_contract(RSUT, IDENTITY, inputs, GRID)


@pytest.fixture
def ta_contract() -> Contract:
    return build_contract(TA, IDENTITY, InputSpec([Input("t", units="K")]), GRID)


def monthly_time(n: int, start: str = "2000-01") -> tuple[np.ndarray, np.ndarray]:
    """Midpoints and bounds of ``n`` calendar months, as datetime64[ns]."""
    edges = pd.date_range(start, periods=n + 1, freq="MS").values.astype("datetime64[ns]")
    starts, ends = edges[:-1], edges[1:]
    s, e = starts.astype("int64"), ends.astype("int64")
    mid = (s + (e - s) // 2).astype("datetime64[ns]")
    return mid, np.stack([starts, ends], axis=1)


def _centers_and_bounds(lo: float, hi: float, n: int) -> tuple[np.ndarray, np.ndarray]:
    edges = np.linspace(lo, hi, n + 1)
    return (edges[:-1] + edges[1:]) / 2, np.stack([edges[:-1], edges[1:]], axis=1)


def cmorized(contract: Contract, n_time: int = 24) -> xr.Dataset:
    spec = contract.variable
    coords: dict = {}
    data_vars: dict = {}
    dims, shape = [], []
    for axis in spec.dimension_axes:
        name = axis.out_name
        attrs = {
            "standard_name": axis.standard_name,
            "long_name": axis.long_name,
            "axis": axis.axis,
        }
        if axis.positive:
            attrs["positive"] = axis.positive
        bounds = None
        if axis.is_time:
            values, bounds = monthly_time(n_time)
        elif axis.requested:
            values = np.array(axis.requested)
        elif axis.axis == "Y":
            values, bounds = _centers_and_bounds(-90.0, 90.0, 8)
        elif axis.axis == "X":
            values, bounds = _centers_and_bounds(0.0, 360.0, 16)
        else:
            raise NotImplementedError(axis.key)
        if not axis.is_time:
            attrs["units"] = axis.units
        if axis.must_have_bounds and bounds is not None:
            attrs["bounds"] = f"{name}_bnds"
            data_vars[f"{name}_bnds"] = ((name, "bnds"), bounds)
        coords[name] = (name, values, attrs)
        dims.append(name)
        shape.append(len(values))
    scalar_names = []
    for axis in spec.scalar_axes:
        attrs = {
            "standard_name": axis.standard_name,
            "long_name": axis.long_name,
            "units": axis.units,
            "axis": axis.axis,
        }
        if axis.positive:
            attrs["positive"] = axis.positive
        coords[axis.out_name] = ((), axis.value, attrs)
        scalar_names.append(axis.out_name)
    var_attrs = {
        "standard_name": spec.standard_name,
        "long_name": spec.long_name,
        "units": spec.units,
        "cell_methods": spec.cell_methods,
    }
    if spec.positive:
        var_attrs["positive"] = spec.positive
    if scalar_names:
        var_attrs["coordinates"] = " ".join(scalar_names)
    data = np.random.default_rng(0).random(shape).astype("float32")
    data_vars[spec.out_name] = (tuple(dims), data, var_attrs)
    ds = xr.Dataset(data_vars, coords=coords)
    ds[spec.out_name].encoding["_FillValue"] = spec.missing_value
    if spec.time_axis is not None:
        ds[spec.time_axis.out_name].encoding.update(
            units="days since 1850-01-01", calendar="proleptic_gregorian", dtype="float64"
        )
    return ds


@pytest.fixture
def make_cmorized():
    return cmorized


def xios_tas(n_time: int = 24) -> xr.Dataset:
    """Raw OpenIFS ``2t`` as XIOS writes it: ``time_counter``, already monthly, in K."""
    mid, _ = monthly_time(n_time)
    lat, _ = _centers_and_bounds(-90.0, 90.0, 8)
    lon, _ = _centers_and_bounds(0.0, 360.0, 16)
    data = 280 + np.random.default_rng(1).random((n_time, 8, 16)).astype("float32")
    return xr.Dataset(
        {
            "2t": (
                ("time_counter", "lat", "lon"),
                data,
                {"units": "K", "long_name": "2m temperature"},
            )
        },
        coords={"time_counter": mid, "lat": lat, "lon": lon},
    )


@pytest.fixture
def make_xios_tas():
    return xios_tas

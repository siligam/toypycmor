"""AWI-ESM3 model steps, named ``awiesm3.steps:<function>`` in the rules."""

import numpy as np
import xarray as xr

from toypycmor.contract import Contract
from toypycmor.steps import StepError, step

_XIOS_EXTRA = ("time_centered", "time_centered_bounds", "time_counter_bounds")
XIOS_CELL = "cell"  # XIOS's dimension of an unstructured domain
_XIOS_CELL_NAMES = {XIOS_CELL: "i", "nvertex": "vertices", "lat": "latitude", "lon": "longitude"}


@step(requires={"inputs_present"}, provides={"dimensions_correct"}, kind="metadata")
def xios_time(ds: xr.Dataset, contract: Contract) -> xr.Dataset:
    """XIOS names to CMIP names: time_counter to time, pressure_levels to plev, and on the
    native grid cell to i, nvertex to vertices, lat and lon to latitude and longitude; drop
    time_centered if it repeats time_counter.

    XIOS writes both time axes. For averaged output they should agree; if they don't, which one
    is meant is a question for a person, so this refuses. ``pressure_levels`` is only renamed;
    choosing and converting the levels is ``select_pressure_levels``'s job. On the native grid
    the cell vertices (``bounds_lat``) keep their names; ``set_spatial_bounds`` renames them.
    """
    if "time_counter" not in ds.dims:
        raise StepError("no time_counter dimension; is this XIOS output?")
    if "time_centered" in ds.variables and not np.array_equal(
        ds["time_centered"].values, ds["time_counter"].values
    ):
        raise StepError("time_centered differs from time_counter; which one is meant?")
    ds = ds.drop_vars([n for n in _XIOS_EXTRA if n in ds.variables])
    time = ds["time_counter"]
    attrs = {k: v for k, v in time.attrs.items() if k != "bounds"}
    ds = ds.assign_coords(time_counter=time.copy().assign_attrs(attrs))
    native = XIOS_CELL in ds.dims
    if native != contract.unstructured:
        raise StepError(
            f"input on the native grid ({XIOS_CELL!r} dimension), rule grid type 'regular'"
            if native
            else f"rule grid type 'unstructured', but the input has no {XIOS_CELL!r} dimension"
        )
    renamed = _XIOS_CELL_NAMES if native else {}
    for name in list(ds.data_vars):
        names = ds[name].encoding.get("coordinates", "").split()
        listed = [renamed.get(n, n) for n in names if n != "time_centered"]
        if listed != names:
            # A new variable object: editing .encoding in place would change the step's input.
            da = ds[name].copy(deep=False)
            da.encoding = {**da.encoding, "coordinates": " ".join(listed)}
            ds = ds.assign({name: da})
    names = {"time_counter": "time"}
    if native:
        for xios, cmip in _XIOS_CELL_NAMES.items():
            if xios not in ds.variables and xios not in ds.dims:
                raise StepError(f"native-grid input without {xios!r}")
            if cmip in ds.variables:
                raise StepError(f"both {xios} and {cmip}; which one is meant?")
        names.update(_XIOS_CELL_NAMES)
        ds = ds.assign_coords({XIOS_CELL: np.arange(ds.sizes[XIOS_CELL], dtype="int32")})
    if "pressure_levels" in ds.dims:
        if "plev" in ds.variables:
            raise StepError("both pressure_levels and plev; which one is meant?")
        names["pressure_levels"] = "plev"
    return ds.rename(names)

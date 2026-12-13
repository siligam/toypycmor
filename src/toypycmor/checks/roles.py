"""Find variables and coordinates by their role in the contract, not by a fixed name.

Before a rename the output variable is still called ``2t`` and the time coordinate
``time_counter``; checks should still be able to answer "does it have units" for it.
"""

import numpy as np
import xarray as xr

from toypycmor.contract import Contract


def output_variable(ds: xr.Dataset, contract: Contract) -> str | None:
    """The variable playing the output role.

    The output name (``tas``) if present; otherwise, for a one-input rule, that input's
    variable (``2t``, before the rename). ``None`` if neither: a multi-input rule has no
    output until a step makes one.
    """
    if contract.output_name in ds.data_vars:
        return contract.output_name
    if len(contract.inputs) == 1:
        (only,) = contract.inputs.values()
        if only.variable in ds.data_vars:
            return only.variable
    return None


def is_datetime_like(values: np.ndarray) -> bool:
    if np.issubdtype(values.dtype, np.datetime64):
        return True
    return values.dtype == object and values.size > 0 and hasattr(values.flat[0], "calendar")


def time_coordinate(ds: xr.Dataset, contract: Contract) -> str | None:
    """The coordinate playing the time role.

    The table's out_name (``time``) if present; otherwise the one dimension coordinate with
    datetime values (``time_counter``). ``None`` if there is none or more than one.
    """
    axis = contract.variable.time_axis
    if axis is not None and axis.out_name in ds.coords:
        return axis.out_name
    candidates = [
        str(name)
        for name, coord in ds.coords.items()
        if name in ds.dims and is_datetime_like(coord.values)
    ]
    return candidates[0] if len(candidates) == 1 else None


def bounds_variable(ds: xr.Dataset, coord: str) -> str | None:
    """The CF bounds variable of ``coord``, if its ``bounds`` attribute names one present."""
    name = ds[coord].attrs.get("bounds") or ds[coord].encoding.get("bounds")
    return str(name) if name and name in ds.variables else None


def coordinates_attribute(da: xr.DataArray) -> str | None:
    """The CF ``coordinates`` attribute; xarray moves it to ``encoding`` when reading a file."""
    value = da.attrs.get("coordinates") or da.encoding.get("coordinates")
    return str(value) if value else None

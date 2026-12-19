"""Output checks: what a CMIP7 file for this contract must satisfy.

Cost rule: a check reads metadata and coordinate or bounds arrays, never the output data
variable (``tests/test_check_cost.py`` enforces this). Several checks are ports of
cc-plugin-wcrp checks (named where they are).
"""

import math

import numpy as np
import xarray as xr

from toypycmor.checks.registry import check
from toypycmor.checks.result import CheckResult, Status
from toypycmor.checks.roles import (
    bounds_variable,
    coordinates_attribute,
    is_datetime_like,
    output_variable,
    time_coordinate,
)
from toypycmor.contract import Axis, Contract
from toypycmor.contract.cell_methods import (
    CellMethodsError,
    input_time_method,
    time_method,
    time_methods,
)
from toypycmor.infer_freq import infer_frequency
from toypycmor.timeaxis import midpoints
from toypycmor.units import UnitsError, same_units

PASS, FAIL, NA = Status.PASS, Status.FAIL, Status.NA
VERTICES = "vertices"  # the dimension of cell vertices (esgvoc grid_axis)


def _has_time_bounds(contract: Contract) -> bool:
    axis = contract.variable.time_axis
    return axis is not None and axis.must_have_bounds


def _has_scalars(contract: Contract) -> bool:
    return bool(contract.variable.scalar_axes)


def _has_levels(contract: Contract) -> bool:
    return any(a.requested and not a.is_time for a in contract.variable.dimension_axes)


def _has_spatial_bounds(contract: Contract) -> bool:
    return any(a.must_have_bounds for a in contract.horizontal_axes)


def _has_time_method(contract: Contract) -> bool:
    return bool(time_methods(contract.variable.cell_methods))


def _has_spacing(contract: Contract) -> bool:
    return contract.variable.approx_interval_days is not None


def _result(name: str, problems: list[str], subject: str) -> CheckResult:
    if problems:
        return CheckResult(name, FAIL, subject, "; ".join(problems))
    return CheckResult(name, PASS, subject)


def _attr_problems(attrs: dict, expected: dict[str, str]) -> list[str]:
    problems = []
    for key, want in expected.items():
        have = attrs.get(key)
        if have is None:
            problems.append(f"{key} missing (expected {want!r})")
        elif str(have) != want:
            problems.append(f"{key}={have!r} (expected {want!r})")
    return problems


def _axis_attrs(axis: Axis) -> dict[str, str]:
    expected = {"standard_name": axis.standard_name, "axis": axis.axis}
    if axis.positive:
        expected["positive"] = axis.positive
    return {k: v for k, v in expected.items() if v}  # the cell index i has neither


def _auxiliary_axes(contract: Contract) -> tuple[Axis, ...]:
    """Latitude and longitude when they are auxiliary coordinates (unstructured grid)."""
    return contract.horizontal_axes if contract.unstructured else ()


@check("output_present")
def output_present(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """The output variable exists under its CMOR name."""
    name = contract.output_name
    if name in ds.data_vars:
        return CheckResult("output_present", PASS, name)
    found = sorted(str(v) for v in ds.data_vars)
    return CheckResult("output_present", FAIL, name, f"no {name!r}; data variables: {found}")


@check("units_known")
def units_known(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """The variable in the output role has a units attribute."""
    var = output_variable(ds, contract)
    if var is None:
        return CheckResult("units_known", FAIL, contract.output_name, "no output variable yet")
    if ds[var].attrs.get("units") is None:
        return CheckResult("units_known", FAIL, var, "no units attribute")
    return CheckResult("units_known", PASS, var)


@check("units_correct")
def units_correct(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """The output role's units are the table's, spelled as the table spells them."""
    want = contract.variable.units
    var = output_variable(ds, contract)
    if var is None:
        return CheckResult("units_correct", FAIL, contract.output_name, "no output variable yet")
    have = ds[var].attrs.get("units")
    if have is None:
        return CheckResult("units_correct", FAIL, var, f"no units attribute (expected {want!r})")
    if have == want:
        return CheckResult("units_correct", PASS, var)
    try:
        same = same_units(str(have), want)
    except UnitsError as err:
        return CheckResult("units_correct", FAIL, var, str(err))
    if same:
        message = f"units {have!r} mean {want!r} but should be spelled {want!r}"
    else:
        message = f"units {have!r}, expected {want!r}"
    return CheckResult("units_correct", FAIL, var, message)


@check("variable_attrs_correct")
def variable_attrs_correct(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """standard_name, long_name, cell_methods (and positive) as in the table."""
    spec, name = contract.variable, contract.output_name
    if name not in ds.data_vars:
        return CheckResult("variable_attrs_correct", FAIL, name, f"no {name!r}")
    expected = {
        "standard_name": spec.standard_name,
        "long_name": spec.long_name,
        "cell_methods": spec.cell_methods,
    }
    if spec.positive:
        expected["positive"] = spec.positive
    return _result("variable_attrs_correct", _attr_problems(ds[name].attrs, expected), name)


@check("time_method_matches", applies=_has_time_method)
def time_method_matches(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """The output role's values are taken over time as the table says: its ``cell_methods``
    (from XIOS, or set by a step such as ``time_mean``) name the same method (``mean``,
    ``point``, ``maximum``) as the table's. Before a combination makes the output, every input
    must. Masks (``where land``) are not compared."""
    table = contract.variable.cell_methods
    var = output_variable(ds, contract)
    try:
        want = time_method(table)
    except CellMethodsError:
        subject = var or contract.output_name
        return CheckResult("time_method_matches", FAIL, subject, f"table {table!r}: not supported")
    if want is None:
        return CheckResult("time_method_matches", NA, var or contract.output_name, "no time method")
    names = [var] if var else [i.variable for i in contract.inputs.values() if i.variable in ds]
    if not names:
        return CheckResult("time_method_matches", FAIL, contract.output_name, "no variable yet")
    problems = []
    for name in names:
        try:
            have, source = input_time_method(dict(ds[name].attrs))
        except CellMethodsError as err:
            problems.append(f"{name}: {err}")
            continue
        if have is None:
            problems.append(f"{name}: {source}, so how it was taken over time is unknown")
        elif have != want:
            problems.append(f"{name}: {source} is time: {have}")
    if problems:
        message = "; ".join(problems) + f" (the table wants time: {want}, {table!r})"
        return CheckResult("time_method_matches", FAIL, ", ".join(names), message)
    return CheckResult("time_method_matches", PASS, ", ".join(names))


@check("fill_value_set")
def fill_value_set(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """The output variable's _FillValue and missing_value are both the table's missing value
    (1e20). CF lets a file give either; CMIP7's checker (cc-plugin-wcrp) wants both."""
    name, want = contract.output_name, contract.variable.missing_value
    if name not in ds.data_vars:
        return CheckResult("fill_value_set", FAIL, name, f"no {name!r}")
    # Compare in the variable's own dtype: a float32 variable stores 1e20 as float32(1e20).
    dtype = ds[name].dtype if np.issubdtype(ds[name].dtype, np.floating) else np.dtype("float64")
    problems = []
    for key in ("_FillValue", "missing_value"):
        have = ds[name].encoding.get(key)
        if have is None:
            problems.append(f"no {key} (expected {want:g})")
        elif dtype.type(have) != dtype.type(want):
            problems.append(f"{key} {have!r}, expected {want:g}")
    if problems:
        return CheckResult("fill_value_set", FAIL, name, "; ".join(problems))
    return CheckResult("fill_value_set", PASS, name)


@check("dimensions_correct")
def dimensions_correct(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """The output role's dimensions are the table's, in CF order (time, level, lat, lon; on an
    unstructured grid time, level, i)."""
    want = tuple(a.out_name for a in contract.dimension_axes)
    var = output_variable(ds, contract)
    if var is None:
        return CheckResult(
            "dimensions_correct", FAIL, contract.output_name, "no output variable yet"
        )
    have = tuple(str(d) for d in ds[var].dims)
    if have == want:
        return CheckResult("dimensions_correct", PASS, var)
    return CheckResult("dimensions_correct", FAIL, var, f"dimensions {have}, expected {want}")


@check("coordinate_attrs_correct")
def coordinate_attrs_correct(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """Each dimension coordinate exists with the table's standard_name, units, axis, positive.

    On an unstructured grid latitude and longitude are auxiliary coordinates on ``i``: they need
    standard_name and units (no axis), and the output's 'coordinates' attribute names them.
    """
    axes = contract.dimension_axes
    problems: list[str] = []
    for axis in axes:
        name = axis.out_name
        if name not in ds.coords:
            problems.append(f"no coordinate {name!r}")
            continue
        coord = ds.coords[name]
        found = _attr_problems(coord.attrs, _axis_attrs(axis))
        if axis.is_time:
            # Decoded datetimes get their units at write time; raw numbers need "<unit> since".
            units = coord.attrs.get("units") or coord.encoding.get("units")
            if not is_datetime_like(coord.values) and " since " not in str(units or ""):
                found.append(f"units {units!r} (expected '<unit> since <date>')")
        elif coord.attrs.get("units") != axis.units:
            found.append(f"units={coord.attrs.get('units')!r} (expected {axis.units!r})")
        problems.extend(f"{name}: {p}" for p in found)
    auxiliary = _auxiliary_axes(contract)
    for axis in auxiliary:
        name = axis.out_name
        if name not in ds.coords:
            problems.append(f"no auxiliary coordinate {name!r}")
            continue
        expected = {"standard_name": axis.standard_name, "units": axis.units}
        problems.extend(f"{name}: {p}" for p in _attr_problems(ds.coords[name].attrs, expected))
    var = output_variable(ds, contract)
    if auxiliary and var is not None:
        listed = (coordinates_attribute(ds[var]) or "").split()
        missing = [a.out_name for a in auxiliary if a.out_name not in listed]
        if missing:
            problems.append(f"{var}: 'coordinates' doesn't name {missing}")
    subject = ", ".join(a.out_name for a in (*axes, *auxiliary))
    return _result("coordinate_attrs_correct", problems, subject)


@check("scalar_coordinates_correct", applies=_has_scalars)
def scalar_coordinates_correct(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """Scalar coordinates (height 2 m) exist with the table's value and attributes."""
    axes = contract.variable.scalar_axes
    if not axes:
        return CheckResult("scalar_coordinates_correct", NA, message="no scalar coordinates")
    problems: list[str] = []
    for axis in axes:
        name = axis.out_name
        if name not in ds.coords:
            problems.append(f"no scalar coordinate {name!r} (expected {axis.value:g} {axis.units})")
            continue
        coord = ds.coords[name]
        if coord.ndim != 0:
            problems.append(f"{name}: has dimensions {coord.dims}, should be scalar")
            continue
        assert axis.value is not None
        if not math.isclose(float(coord.values), axis.value, rel_tol=1e-9):
            problems.append(f"{name}: value {float(coord.values):g}, expected {axis.value:g}")
        expected = {**_axis_attrs(axis), "units": axis.units}
        problems.extend(f"{name}: {p}" for p in _attr_problems(coord.attrs, expected))
    subject = ", ".join(a.out_name for a in axes)
    return _result("scalar_coordinates_correct", problems, subject)


@check("coordinate_values_in_range")
def coordinate_values_in_range(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """Coordinate values lie within the table's valid_min/valid_max (lat -90..90, lon 0..360)."""
    checked, problems = [], []
    for axis in (*contract.dimension_axes, *_auxiliary_axes(contract)):
        if axis.valid_min is None and axis.valid_max is None:
            continue
        if axis.out_name not in ds.coords:
            continue  # coordinate_attrs_correct reports a missing coordinate
        checked.append(axis.out_name)
        values = np.asarray(ds.coords[axis.out_name].values, dtype="float64")
        lo = -np.inf if axis.valid_min is None else axis.valid_min
        hi = np.inf if axis.valid_max is None else axis.valid_max
        outside = (values < lo) | (values > hi)
        if outside.any():
            problems.append(
                f"{axis.out_name}: {int(outside.sum())} values outside [{lo:g}, {hi:g}] "
                f"(min {values.min():g}, max {values.max():g})"
            )
    if not checked:
        return CheckResult("coordinate_values_in_range", NA, message="no ranged coordinate")
    return _result("coordinate_values_in_range", problems, ", ".join(checked))


@check("coordinates_monotonic")
def coordinates_monotonic(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """Coordinates are strictly monotonic in the table's stored_direction (wcrp VAR005)."""
    checked, problems = [], []
    for axis in contract.dimension_axes:
        if axis.stored_direction not in ("increasing", "decreasing"):
            continue
        if axis.out_name not in ds.coords:
            continue
        coord = ds.coords[axis.out_name]
        checked.append(axis.out_name)
        if coord.size < 2:
            continue
        values = coord.values
        if values.dtype.kind == "M":
            values = values.astype("datetime64[ns]").astype("int64")
        diffs = np.diff(values)  # numbers, or timedeltas for cftime
        zero = diffs[0] - diffs[0]
        if axis.stored_direction == "increasing":
            ok = all(d > zero for d in diffs)
        else:
            ok = all(d < zero for d in diffs)
        if not ok:
            problems.append(f"{axis.out_name}: not strictly {axis.stored_direction}")
    if not checked:
        return CheckResult("coordinates_monotonic", NA, message="no ordered coordinate")
    return _result("coordinates_monotonic", problems, ", ".join(checked))


@check("vertical_levels_correct", applies=_has_levels)
def vertical_levels_correct(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """A coordinate with requested levels (plev19) has exactly those values, in that order."""
    axes = [a for a in contract.variable.dimension_axes if a.requested and not a.is_time]
    if not axes:
        return CheckResult("vertical_levels_correct", NA, message="no requested levels")
    problems = []
    for axis in axes:
        if axis.out_name not in ds.coords:
            problems.append(f"no coordinate {axis.out_name!r} ({axis.key})")
            continue
        have = np.asarray(ds.coords[axis.out_name].values, dtype="float64")
        want = np.asarray(axis.requested)
        if have.shape != want.shape:
            problems.append(
                f"{axis.out_name}: {have.size} levels, expected {want.size} ({axis.key})"
            )
        elif not np.allclose(have, want, rtol=0, atol=1e-6):
            problems.append(f"{axis.out_name}: values differ from {axis.key}")
    return _result("vertical_levels_correct", problems, ", ".join(a.out_name for a in axes))


@check("time_bounds_present", applies=_has_time_bounds)
def time_bounds_present(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """The time coordinate has a CF bounds variable, when the table requires bounds."""
    axis = contract.variable.time_axis
    if axis is None or not axis.must_have_bounds:
        return CheckResult("time_bounds_present", NA, message="no time bounds required")
    coord = time_coordinate(ds, contract)
    if coord is None:
        return CheckResult("time_bounds_present", FAIL, axis.out_name, "no time coordinate")
    if bounds_variable(ds, coord) is None:
        return CheckResult(
            "time_bounds_present", FAIL, coord, "no bounds variable named by its 'bounds' attribute"
        )
    return CheckResult("time_bounds_present", PASS, coord)


@check("time_midpoint_correct", applies=_has_time_bounds)
def time_midpoint_correct(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """Each time value is the midpoint of its bounds."""
    axis = contract.variable.time_axis
    if axis is None or not axis.must_have_bounds:
        return CheckResult("time_midpoint_correct", NA, message="no time bounds required")
    coord = time_coordinate(ds, contract)
    if coord is None:
        return CheckResult("time_midpoint_correct", FAIL, axis.out_name, "no time coordinate")
    bnds = bounds_variable(ds, coord)
    if bnds is None:
        return CheckResult("time_midpoint_correct", FAIL, coord, "no time bounds")
    times = ds[coord].values
    expected = midpoints(ds[bnds].values)
    if times.dtype.kind == "M":
        times = times.astype("datetime64[ns]")
    wrong = [i for i, (t, m) in enumerate(zip(times, expected, strict=True)) if t != m]
    if wrong:
        i = wrong[0]
        return CheckResult(
            "time_midpoint_correct",
            FAIL,
            coord,
            f"{len(wrong)} of {len(times)} not at the midpoint "
            f"(first: {times[i]} vs {expected[i]})",
        )
    return CheckResult("time_midpoint_correct", PASS, coord)


@check("spatial_bounds_present", applies=_has_spatial_bounds)
def spatial_bounds_present(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """Latitude and longitude have float64 bounds variables, when the table requires bounds
    (on an unstructured grid: their cell vertices, ``vertices_latitude``)."""
    axes = [a for a in contract.horizontal_axes if a.must_have_bounds]
    if not axes:
        return CheckResult("spatial_bounds_present", NA, message="no horizontal bounds required")
    problems = []
    for axis in axes:
        name = axis.out_name
        if name not in ds.coords:
            problems.append(f"no coordinate {name!r}")
            continue
        bnds = bounds_variable(ds, name)
        if bnds is None:
            problems.append(f"{name}: no bounds variable named by its 'bounds' attribute")
            continue
        for var in (name, bnds):
            if ds[var].dtype != np.float64:
                problems.append(f"{var}: dtype {ds[var].dtype}, expected float64")
    return _result("spatial_bounds_present", problems, ", ".join(a.out_name for a in axes))


def _bounded_coordinates(ds: xr.Dataset) -> list[tuple[str, str]]:
    pairs = []
    for name in sorted(str(n) for n in ds.coords):
        bnds = bounds_variable(ds, name)
        if bnds is not None:
            pairs.append((name, bnds))
    return pairs


@check("bounds_shape_valid")
def bounds_shape_valid(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """Every bounds variable of a 1-D coordinate has shape (n, 2) (cc-plugin-wcrp VAR004); cell
    vertices (last dimension ``vertices``) have shape (n, k), k >= 3."""
    pairs = _bounded_coordinates(ds)
    if not pairs:
        return CheckResult("bounds_shape_valid", NA, message="no bounds variables")
    problems = []
    for coord, bnds in pairs:
        n = ds[coord].size
        if ds[coord].ndim != 1:
            problems.append(f"{coord}: only 1-D coordinates are supported")
        elif ds[bnds].ndim == 2 and ds[bnds].dims[-1] == VERTICES:
            if (
                ds[bnds].shape[0] != n
                or ds[bnds].shape[1] < 3
                or ds[bnds].dims[0] != ds[coord].dims[0]
            ):
                problems.append(
                    f"{bnds}: shape {ds[bnds].shape} on {ds[bnds].dims}, expected ({n}, k >= 3)"
                )
        elif ds[bnds].shape != (n, 2) or ds[bnds].dims[0] != ds[coord].dims[0]:
            problems.append(f"{bnds}: shape {ds[bnds].shape} on {ds[bnds].dims}, expected ({n}, 2)")
    return _result("bounds_shape_valid", problems, ", ".join(b for _, b in pairs))


@check("bounds_values_consistent")
def bounds_values_consistent(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """Each coordinate value lies within its own bounds (cc-plugin-wcrp VAR012)."""
    pairs = [(c, b) for c, b in _bounded_coordinates(ds) if ds[b].ndim == 2 and ds[b].shape[1] == 2]
    if not pairs:
        return CheckResult("bounds_values_consistent", NA, message="no interval bounds")
    problems = []
    for coord, bnds in pairs:
        values, bounds = ds[coord].values, ds[bnds].values
        if len(values) != len(bounds):
            problems.append(f"{bnds}: {len(bounds)} rows for {len(values)} values")
            continue
        outside = [
            i
            for i, (v, (a, b)) in enumerate(zip(values, bounds, strict=True))
            if not (min(a, b) <= v <= max(a, b))
        ]
        if outside:
            problems.append(f"{coord}: {len(outside)} values outside their bounds")
    return _result("bounds_values_consistent", problems, ", ".join(c for c, _ in pairs))


@check("coordinates_attr_consistent")
def coordinates_attr_consistent(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """The output variable's 'coordinates' attribute names only variables that exist."""
    name = contract.output_name
    if name not in ds.data_vars:
        return CheckResult("coordinates_attr_consistent", NA, name, f"no {name!r}")
    value = coordinates_attribute(ds[name])
    if value is None:
        return CheckResult("coordinates_attr_consistent", NA, name, "no 'coordinates' attribute")
    missing = [n for n in value.split() if n not in ds.variables]
    if missing:
        return CheckResult(
            "coordinates_attr_consistent", FAIL, name, f"'coordinates' names missing {missing}"
        )
    return CheckResult("coordinates_attr_consistent", PASS, name)


@check("frequency_matches", applies=_has_spacing)
def frequency_matches(ds: xr.Dataset, contract: Contract) -> CheckResult:
    """The time axis is regular, without gaps or duplicates, at the compound name's frequency."""
    spec = contract.variable
    approx = spec.approx_interval_days
    if approx is None:
        return CheckResult(
            "frequency_matches", NA, message=f"no time spacing for {spec.frequency!r}"
        )
    coord = time_coordinate(ds, contract)
    if coord is None:
        return CheckResult("frequency_matches", FAIL, spec.frequency, "no time coordinate")
    values = ds[coord].values
    if values.size < 2:
        return CheckResult("frequency_matches", NA, coord, "fewer than two time steps")
    result = infer_frequency(values, strict=True)
    if result.status != "valid":
        return CheckResult("frequency_matches", FAIL, coord, f"time axis: {result.status}")
    assert result.delta_days is not None
    tolerance = contract.processing.frequency_tolerance
    if abs(result.delta_days - approx) > tolerance * approx:
        return CheckResult(
            "frequency_matches",
            FAIL,
            coord,
            f"spacing {result.delta_days:g} days, expected about {approx:g} ({spec.frequency})",
        )
    return CheckResult("frequency_matches", PASS, coord)

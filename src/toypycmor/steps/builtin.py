"""Built-in steps. Each makes named checks true; the table entries say what "true" means.

Steps replace coordinates and attributes through new objects (``assign_attrs``,
``assign_coords``), never by editing ``.attrs`` in place: xarray shares attribute dicts between
shallow copies, so an in-place edit would also change the step's input.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
import xarray as xr

from toypycmor.checks.output import VERTICES
from toypycmor.checks.roles import bounds_variable, output_variable, time_coordinate
from toypycmor.contract import CELL_AXIS, Axis, Contract
from toypycmor.contract.cell_methods import input_time_method, time_method
from toypycmor.contract.variable import APPROX_INTERVAL_DAYS
from toypycmor.infer_freq import infer_frequency
from toypycmor.steps.registry import Step, StepError, step
from toypycmor.timeaxis import PERIOD_FREQUENCIES, durations_days, midpoints, period_bounds
from toypycmor.units import (
    UnitsError,
    combined_units,
    constant,
    conversion,
    duration_seconds,
    per_second,
)


def _output(ds: xr.Dataset, contract: Contract) -> str:
    name = output_variable(ds, contract)
    if name is None:
        raise StepError(
            f"no output variable: neither {contract.output_name!r} nor a single input is present"
        )
    return name


def _time(ds: xr.Dataset, contract: Contract) -> str:
    name = time_coordinate(ds, contract)
    if name is None:
        raise StepError("no time coordinate (or more than one datetime dimension)")
    return name


def _input_problems(field: str, input_name: str, contract: Contract) -> list[str]:
    if input_name in contract.inputs:
        return []
    known = ", ".join(contract.inputs)
    return [f"{field}: {input_name!r} is not an input of this rule (inputs: {known})"]


def _axis_attributes(axis: Axis, auxiliary: bool = False) -> dict[str, str]:
    """CF attributes of a coordinate; an auxiliary one (latitude on ``i``) gets no ``axis``."""
    attrs = {"standard_name": axis.standard_name, "long_name": axis.long_name}
    if not auxiliary:
        attrs["axis"] = axis.axis
    if axis.positive:
        attrs["positive"] = axis.positive
    if not axis.is_time:
        attrs["units"] = axis.units
    return {k: v for k, v in attrs.items() if v}  # the cell index i has no standard_name, axis


# --- names and values -------------------------------------------------------------------


@dataclass(frozen=True)
class RenameToOutput:
    input: str | None = None  # default: the rule's only input

    def problems(self, contract: Contract) -> list[str]:
        if self.input is None:
            if len(contract.inputs) == 1:
                return []
            known = ", ".join(contract.inputs)
            return [f"input: needed, since the rule has several inputs ({known})"]
        return _input_problems("input", self.input, contract)


@step(
    requires={"inputs_present"}, provides={"output_present"}, kind="metadata", params=RenameToOutput
)
def rename_to_output(ds: xr.Dataset, contract: Contract, params: RenameToOutput) -> xr.Dataset:
    """Rename an input variable to the output name (2t -> tas)."""
    name = params.input if params.input is not None else next(iter(contract.inputs))
    source = contract.inputs[name].variable
    if source == contract.output_name:
        return ds
    return ds.rename({source: contract.output_name})


@dataclass(frozen=True)
class Term:
    input: str
    factor: float


@dataclass(frozen=True)
class LinearCombination:
    """Written as a mapping of input to factor: ``{tisr: 1, tsr: -1}``. The first input's units
    are the result's, so the order is meaningful."""

    terms: tuple[Term, ...]

    @classmethod
    def parse(cls, value: Any, where: str, problems: list[str]) -> LinearCombination | None:
        if not isinstance(value, Mapping):
            problems.append(
                f"{where or 'linear_combination'}: expected a mapping of input to factor "
                "({tisr: 1, tsr: -1}), "
                f"got {type(value).__name__}"
            )
            return None
        before = len(problems)
        terms = []
        for name, factor in value.items():
            if isinstance(factor, bool) or not isinstance(factor, (int, float)):
                problems.append(
                    f"{where}.{name}: expected a number, got {factor!r}"
                    if where
                    else f"{name}: expected a number, got {factor!r}"
                )
                continue
            terms.append(Term(str(name), float(factor)))
        if not value:
            problems.append(f"{where or 'linear_combination'}: no terms")
        return None if len(problems) > before else cls(tuple(terms))

    def problems(self, contract: Contract) -> list[str]:
        known = ", ".join(contract.inputs)
        return [
            f"{term.input}: not an input of this rule (inputs: {known})"
            for term in self.terms
            if term.input not in contract.inputs
        ]


@step(
    requires={"inputs_present", "input_units_match"},
    provides={"output_present", "units_known"},
    kind="data",
    params=LinearCombination,
)
def linear_combination(ds: xr.Dataset, contract: Contract, params: LinearCombination) -> xr.Dataset:
    """Output = sum of factor × input; the inputs are dropped.

    Factors are plain numbers. The result is in the first term's units, taken from the data:
    the other terms are converted to them first, and terms that measure different things are
    refused. Nothing here declares units; later steps derive them (``deaccumulate``) and
    ``convert_units`` turns them into the table's.

    Inputs in one dataset share their coordinates; reading them in with ``join="exact"`` is the
    input edge's job.
    """
    names = [contract.inputs[t.input].variable for t in params.terms]
    methods = {ds[n].attrs.get("cell_methods") for n in names}
    if len(methods) > 1:
        raise StepError(f"the terms are taken differently over time: {sorted(map(str, methods))}")
    units = []
    for name in names:
        have = ds[name].attrs.get("units")
        if have is None:
            raise StepError(f"{name}: no units attribute")
        units.append(str(have))
    total = None
    for name, term, have in zip(names, params.terms, units, strict=True):
        try:
            scale, offset = conversion(have, units[0])
        except UnitsError as err:
            raise StepError(f"{name}: {err} (the terms must measure the same thing)") from err
        value = ds[name] * scale + offset if (scale, offset) != (1.0, 0.0) else ds[name]
        total = value * term.factor if total is None else total + value * term.factor
    assert isinstance(total, xr.DataArray)
    result = total.rename(contract.output_name).assign_attrs(units=units[0])
    (method,) = methods
    if method is not None:  # the same for every term, so the sum's too
        result = result.assign_attrs(cell_methods=method)
    return ds.drop_vars(names).assign({contract.output_name: result})


@dataclass(frozen=True)
class Deaccumulate:
    period: str | None = None  # default: the run file's model.accumulation_period

    def seconds(self, contract: Contract) -> float:
        period = self.period or contract.model.accumulation_period
        if period is None:
            raise UnitsError(
                "no accumulation period: set model.accumulation_period in the run file"
            )
        return duration_seconds(period)

    def problems(self, contract: Contract) -> list[str]:
        try:
            self.seconds(contract)
        except UnitsError as err:
            return [f"period: {err}"]
        return []


@step(
    requires={"output_present", "units_known"},
    invalidates={"units_correct"},
    kind="data",
    params=Deaccumulate,
)
def deaccumulate(ds: xr.Dataset, contract: Contract, params: Deaccumulate) -> xr.Dataset:
    """Divide an amount accumulated over the period by its length in seconds: a rate.

    The units follow: ``J m-2`` over ``"1 hour"`` becomes ``J m-2 s-1``, which ``convert_units``
    then writes as the table's ``W m-2``. The period is the model's output setting (time step
    and output frequency); the data can't show it. It comes from the run file's
    ``model.accumulation_period``; ``period`` on the step overrides it for one rule.
    """
    name = _output(ds, contract)
    da = ds[name]
    units = per_second(str(da.attrs["units"]))
    rate = (da / params.seconds(contract)).assign_attrs(da.attrs)
    rate.encoding = dict(da.encoding)
    return ds.assign({name: rate.assign_attrs(units=units)})


@dataclass(frozen=True)
class ScaleBy:
    multiply_by: str | None = None  # a number with units: "1000 kg m-3"
    divide_by: str | None = None  # "9.80665 m s-2"

    def problems(self, contract: Contract) -> list[str]:
        given = [
            (k, v)
            for k, v in (("multiply_by", self.multiply_by), ("divide_by", self.divide_by))
            if v
        ]
        if len(given) != 1:
            return ["give exactly one of multiply_by and divide_by"]
        field, text = given[0]
        try:
            constant(text)
        except UnitsError as err:
            return [f"{field}: {err}"]
        return []


@step(
    requires={"output_present", "units_known"},
    invalidates={"units_correct"},
    kind="data",
    params=ScaleBy,
)
def scale_by(ds: xr.Dataset, contract: Contract, params: ScaleBy) -> xr.Dataset:
    """Multiply or divide the output variable by a constant that has units.

    For conversions that need a physical constant, which no units conversion can do:
    ``m s-1`` of liquid water to ``kg m-2 s-1`` is ``multiply_by = "1000 kg m-3"``; geopotential
    ``m2 s-2`` to height ``m`` is ``divide_by = "9.80665 m s-2"``. The constant is written in
    the rule where a reader sees it, and the units follow from it (so ``convert_units`` still
    has the last word). pycmor folds such constants into one scale factor per rule.
    """
    name = _output(ds, contract)
    da = ds[name]
    divide = params.divide_by is not None
    value, units = constant(params.divide_by if divide else str(params.multiply_by))
    result = (da / value if divide else da * value).assign_attrs(da.attrs)
    result.encoding = dict(da.encoding)
    new_units = combined_units(str(da.attrs["units"]), units, divide=divide)
    return ds.assign({name: result.assign_attrs(units=new_units)})


@step(requires={"units_known"}, provides={"units_correct"}, kind="data")
def convert_units(ds: xr.Dataset, contract: Contract) -> xr.Dataset:
    """Convert the output variable to the table's units, spelled as the table spells them."""
    name = _output(ds, contract)
    da = ds[name]
    have, want = da.attrs["units"], contract.variable.units
    try:
        scale, offset = conversion(have, want)
    except UnitsError as err:
        raise StepError(f"{name}: {err}") from err
    if (scale, offset) != (1.0, 0.0):
        converted = da * scale + offset if offset else da * scale
        da = converted.assign_attrs(da.attrs)
        da.encoding = dict(ds[name].encoding)
    return ds.assign({name: da.assign_attrs(units=want)})


# --- time ---------------------------------------------------------------------------------

_RESAMPLE = {"day": "D", "mon": "MS", "yr": "YS"}


def _weighted_mean(da: xr.DataArray, time: str, per: dict, spacing_days: float) -> xr.DataArray:
    """Mean over each period, each step weighted by the length of its own period: a yearly mean
    of months counts January 31 days and February 28. Missing values are left out, as by
    ``mean``; a point with none in the period is missing.

    Steps of a day or less are all the same length (6-hourly, daily); only monthly input (for a
    yearly mean) needs weights, the steps counted as months as ``input_frequency`` does.
    """
    if spacing_days < 0.85 * APPROX_INTERVAL_DAYS["mon"]:
        return da.resample(per).mean()
    days = durations_days(period_bounds(da[time].values, "mon"))
    weights = xr.DataArray(days, dims=time, coords={time: da[time]})
    total = (da * weights).resample(per).sum()
    weight = weights.where(da.notnull()).resample(per).sum()
    mean = total / weight.where(weight > 0)
    return mean.astype(da.dtype) if da.dtype.kind == "f" else mean


@step(
    requires={"output_present"},
    provides={"frequency_matches", "time_method_matches"},
    invalidates={
        "time_bounds_present",
        "time_midpoint_correct",
        "variable_attrs_correct",
        "fill_value_set",
    },
    kind="data",
)
def time_mean(ds: xr.Dataset, contract: Contract) -> xr.Dataset:
    """Average to the compound name's frequency (daily -> monthly); drops the old time bounds.

    Each step counts by the length of its own period, so a yearly mean of months weights
    January by 31 days and February by 28. Refuses incomplete periods (a January with 24 of 31
    days) instead of averaging them.
    """
    frequency = contract.variable.frequency
    if frequency not in _RESAMPLE:
        raise StepError(f"time_mean can't average to {frequency!r}; it knows {sorted(_RESAMPLE)}")
    name, time = _output(ds, contract), _time(ds, contract)
    values = ds[time].values
    found = infer_frequency(values, strict=True)
    if found.status != "valid" or found.delta_days is None:
        raise StepError(f"{time}: input time axis is {found.status}")
    per: dict = {time: _RESAMPLE[frequency]}
    counts = ds[time].resample(per).count()
    target = contract.variable.approx_interval_days
    assert target is not None
    if found.delta_days >= target * (1 - contract.processing.frequency_tolerance):
        raise StepError(
            f"{time}: input spacing {found.delta_days:g} days is not finer than {frequency!r}"
        )
    expected = np.rint(
        durations_days(period_bounds(counts[time].values, frequency)) / found.delta_days
    )
    short = np.flatnonzero(counts.values != expected)
    if short.size:
        i = short[0]
        raise StepError(
            f"{time}: {short.size} of {counts.size} periods incomplete (first: "
            f"{counts[time].values[i]} has {int(counts.values[i])} of {int(expected[i])} steps)"
        )
    want = time_method(contract.variable.cell_methods)
    if want != "mean":
        raise StepError(f"time_mean makes time means; the table wants time: {want}")
    have, source = input_time_method(dict(ds[name].attrs))
    if have not in (None, "mean", "point"):
        raise StepError(f"{name}: {source}; a mean of those isn't a plain time mean")
    mean = _weighted_mean(ds[name], time, per, found.delta_days)
    mean.attrs = {k: v for k, v in ds[name].attrs.items() if k != "online_operation"}
    mean.attrs["cell_methods"] = "time: mean"
    old = ds[time]
    attrs = {k: v for k, v in old.attrs.items() if k != "bounds"}
    out = ds.drop_dims(time).assign({name: mean})
    new_time = out[time].assign_attrs(attrs)
    new_time.encoding = {k: v for k, v in old.encoding.items() if k in ("units", "calendar")}
    return out.assign_coords({time: new_time})


@step(
    requires={"output_present", "dimensions_correct", "frequency_matches"},
    provides={"time_bounds_present", "bounds_shape_valid", "bounds_values_consistent"},
    kind="describe",
)
def set_time_bounds(ds: xr.Dataset, contract: Contract) -> xr.Dataset:
    """Time bounds: the calendar period of each value (month start to next month start)."""
    frequency = contract.variable.frequency
    if frequency not in PERIOD_FREQUENCIES:
        raise StepError(f"no calendar period for {frequency!r}; known: {PERIOD_FREQUENCIES}")
    time = _time(ds, contract)
    old = bounds_variable(ds, time)
    if old is not None:
        ds = ds.drop_vars(old)
    bnds = f"{time}_bnds"
    bounds = period_bounds(ds[time].values, frequency)
    ds = ds.assign({bnds: ((time, "bnds"), bounds)})
    return ds.assign_coords({time: ds[time].assign_attrs(bounds=bnds)})


@step(
    requires={"output_present", "dimensions_correct", "time_bounds_present"},
    provides={"time_midpoint_correct"},
    kind="describe",
)
def set_time_midpoint(ds: xr.Dataset, contract: Contract) -> xr.Dataset:
    """Move each time value to the midpoint of its bounds."""
    time = _time(ds, contract)
    bnds = bounds_variable(ds, time)
    if bnds is None:
        raise StepError(f"{time}: no bounds variable")
    return ds.assign_coords({time: ds[time].copy(data=midpoints(ds[bnds].values))})


# --- space --------------------------------------------------------------------------------


def _float64(values: np.ndarray) -> np.ndarray:
    """float64 values; float32 ones by their shortest decimal, which is what was meant."""
    if values.dtype == np.float32:
        return values.astype(str).astype("float64")
    return values.astype("float64")


def _edges(values: np.ndarray) -> np.ndarray:
    """Cell bounds halfway between neighbours, extrapolated at the ends."""
    mid = (values[:-1] + values[1:]) / 2
    first = values[0] - (mid[0] - values[0])
    last = values[-1] + (values[-1] - mid[-1])
    edges = np.concatenate([[first], mid, [last]])
    return np.stack([edges[:-1], edges[1:]], axis=1)


@step(
    requires={"coordinates_monotonic"},
    provides={"spatial_bounds_present", "bounds_shape_valid", "bounds_values_consistent"},
    kind="describe",
)
def set_spatial_bounds(ds: xr.Dataset, contract: Contract) -> xr.Dataset:
    """Latitude and longitude bounds halfway between points, all float64; latitude kept in ±90.

    float32 coordinates (XIOS writes them) are read as the decimals they print as (0.45, not
    0.44999998807907104), so the bounds of a 0.9 degree grid are 0 and 360, not -3e-08 and
    359.99998. On an unstructured grid the cell vertices can't be inferred from the centres:
    they must come with the input (XIOS ``bounds_lat``); this makes them float64 and names
    them ``vertices_latitude`` and ``vertices_longitude``.
    """
    if contract.unstructured:
        return _cell_vertices(ds, contract)
    for axis in contract.horizontal_axes:
        if not axis.must_have_bounds:
            continue
        name = axis.out_name
        if name not in ds.coords:
            raise StepError(f"no coordinate {name!r}")
        values = _float64(ds[name].values)
        if values.size < 2:
            raise StepError(f"{name}: one point, can't infer cell bounds")
        bounds = _edges(values)
        if axis.axis == "Y":
            bounds = np.clip(bounds, -90.0, 90.0)
        bnds = f"{name}_bnds"
        old = bounds_variable(ds, name)
        if old is not None:
            ds = ds.drop_vars(old)
        coord = ds[name].copy(data=values).assign_attrs(bounds=bnds)
        ds = ds.assign_coords({name: coord}).assign({bnds: ((name, "bnds"), bounds)})
    return ds


def _cell_vertices(ds: xr.Dataset, contract: Contract) -> xr.Dataset:
    cell = CELL_AXIS.out_name
    for axis in contract.horizontal_axes:
        name = axis.out_name
        if name not in ds.coords:
            raise StepError(f"no coordinate {name!r}")
        if ds[name].dims != (cell,):
            raise StepError(f"{name}: dimensions {ds[name].dims}, expected ({cell!r},)")
        old = bounds_variable(ds, name)
        if old is None:
            raise StepError(
                f"{name}: no cell vertices (its 'bounds' attribute names none); on an "
                "unstructured grid they must come with the input"
            )
        if ds[old].ndim != 2 or ds[old].dims[0] != cell:
            raise StepError(f"{old}: dimensions {ds[old].dims}, expected ({cell!r}, vertices)")
        vertices = ds[old].dims[1]
        bnds = contract.horizontal_bounds_name(axis)
        values = _float64(ds[old].values)
        ds = ds.drop_vars(old)
        coord = ds[name].copy(data=_float64(ds[name].values)).assign_attrs(bounds=bnds)
        ds = ds.assign_coords({name: coord}).assign({bnds: ((cell, vertices), values)})
        if vertices != VERTICES:
            ds = ds.rename_dims({vertices: VERTICES})
    return ds


@step(requires={"output_present"}, provides={"vertical_levels_correct"}, kind="data")
def select_pressure_levels(ds: xr.Dataset, contract: Contract) -> xr.Dataset:
    """Keep exactly the table's requested levels (plev19), in its order and units (Pa).

    Levels are matched within the table's tolerance; a missing level is an error, never
    interpolated here.
    """
    for axis in contract.variable.dimension_axes:
        if not axis.requested or axis.is_time:
            continue
        name = axis.out_name
        if name not in ds.coords:
            raise StepError(f"no coordinate {name!r} for {axis.key}")
        units = ds[name].attrs.get("units", axis.units)
        try:
            scale, offset = conversion(units, axis.units)
        except UnitsError as err:
            raise StepError(f"{name}: {err}") from err
        have = ds[name].values.astype("float64") * scale + offset
        want = np.asarray(axis.requested, dtype="float64")
        tolerance = axis.tolerance or 1e-6
        index, missing = [], []
        for level in want:
            hits = np.flatnonzero(np.abs(have - level) <= tolerance)
            if hits.size:
                index.append(int(hits[0]))
            else:
                missing.append(f"{level:g}")
        if missing:
            raise StepError(
                f"{name}: {len(missing)} of {want.size} {axis.key} levels missing "
                f"({', '.join(missing)} {axis.units})"
            )
        ds = ds.isel({name: index})
        coord = ds[name].copy(data=want).assign_attrs(units=axis.units)
        ds = ds.assign_coords({name: coord})
    return ds


# --- attributes ---------------------------------------------------------------------------


@step(provides={"scalar_coordinates_correct"}, kind="describe")
def set_scalar_coordinates(ds: xr.Dataset, contract: Contract) -> xr.Dataset:
    """Add the table's scalar coordinates (height = 2 m) with their attributes."""
    for axis in contract.variable.scalar_axes:
        attrs = {**_axis_attributes(axis), "units": axis.units}
        ds = ds.assign_coords({axis.out_name: xr.DataArray(axis.value, attrs=attrs)})
    return ds


@step(
    requires={
        "output_present",
        "dimensions_correct",
        "vertical_levels_correct",
        "scalar_coordinates_correct",
    },
    provides={"coordinate_attrs_correct", "coordinates_attr_consistent"},
    kind="describe",
)
def set_coordinate_attributes(ds: xr.Dataset, contract: Contract) -> xr.Dataset:
    """CF attributes on the coordinates, and the output's 'coordinates' list of scalars (and,
    on an unstructured grid, of latitude and longitude).

    A 'coordinates' value read from the input (XIOS writes 'time_centered lat lon') is replaced.
    """
    auxiliary = contract.horizontal_axes if contract.unstructured else ()
    for axis, aux in [(a, False) for a in contract.dimension_axes] + [(a, True) for a in auxiliary]:
        if axis.out_name in ds.coords:
            coord = ds[axis.out_name]
            attrs = _axis_attributes(axis, auxiliary=aux)
            ds = ds.assign_coords({axis.out_name: coord.assign_attrs(attrs)})
    name = _output(ds, contract)
    da = ds[name]
    attrs = {k: v for k, v in da.attrs.items() if k != "coordinates"}
    listed = [a.out_name for a in contract.variable.scalar_axes] + [a.out_name for a in auxiliary]
    present = [n for n in listed if n in ds.coords]
    if present:
        attrs["coordinates"] = " ".join(present)
    new = da.copy(deep=False)
    new.attrs = attrs
    new.encoding = {k: v for k, v in da.encoding.items() if k != "coordinates"}
    return ds.assign({name: new})


@step(
    requires={"output_present", "time_method_matches"},
    provides={"variable_attrs_correct", "fill_value_set"},
    kind="describe",
)
def set_variable_attributes(ds: xr.Dataset, contract: Contract) -> xr.Dataset:
    """The table's standard_name, long_name, cell_methods and positive; _FillValue and
    missing_value 1e20 (CMIP7's checker wants both).

    Of the attributes already there only ``units`` and ``coordinates`` (set_scalar_coordinates)
    stay: the rest came with the input and describe how the model wrote the field (XIOS
    ``online_operation``, ``interval_operation``, ``interval_write``), not the CMIP7 variable.
    """
    spec = contract.variable
    name = contract.output_name
    if name not in ds.data_vars:
        raise StepError(f"no {name!r}; rename or combine the inputs first")
    da = ds[name]
    attrs = {k: v for k, v in da.attrs.items() if k in ("units", "coordinates")}
    attrs.update(
        standard_name=spec.standard_name,
        long_name=spec.long_name,
        cell_methods=spec.cell_methods,
    )
    if spec.positive:
        attrs["positive"] = spec.positive
    new = da.copy(deep=False)
    new.attrs = attrs
    fill = spec.missing_value
    new.encoding = {**da.encoding, "_FillValue": fill, "missing_value": fill}
    return ds.assign({name: new})


BUILTIN: dict[str, Step] = {
    s.name: s
    for s in (
        rename_to_output,
        linear_combination,
        deaccumulate,
        scale_by,
        convert_units,
        time_mean,
        set_time_bounds,
        set_time_midpoint,
        set_spatial_bounds,
        select_pressure_levels,
        set_scalar_coordinates,
        set_coordinate_attributes,
        set_variable_attributes,
    )
}

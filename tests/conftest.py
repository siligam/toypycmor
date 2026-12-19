"""Contracts for the acceptance cases and datasets built to match them.

``cmorized(contract)`` builds a dataset that should pass every output check, driven only by
the table entries; if it doesn't, either a check or the tables disagree with us.
"""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import xarray as xr
import yaml

from toypycmor.contract import (
    Contract,
    Grid,
    Input,
    InputSpec,
    ModelSetup,
    OutputIdentity,
    ParentRun,
    build_contract,
)
from toypycmor.rules import Rule, load_rule, load_rule_set, load_run

MODEL = ModelSetup(accumulation_period="1 hour")  # as examples/awiesm3/run.yaml
IDENTITY = OutputIdentity(
    activity_id="CMIP",
    institution_id="AWI",
    source_id="AWI-ESM3-5-2-cc-LR",
    experiment_id="piControl",
    variant_label="r1i1p1f1",
    nominal_resolution="100 km",
    license_id="CC-BY-4.0",
    parent=ParentRun(
        variant_label="r1i1p1f1",
        time_units="days since 1850-01-01",
        branch_time_in_parent=1826.0,
        branch_time_in_child=0.0,
    ),
)
GRID = Grid(label="g271", description="OpenIFS TCO95 interpolated by XIOS to 400 x 192")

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
    ds[spec.out_name].encoding["missing_value"] = spec.missing_value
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


EXAMPLES = Path(__file__).parents[1] / "examples" / "awiesm3"
RUN = load_run(EXAMPLES / "run.yaml")  # the example run: its rules and fragments
RULES = RUN.rules
FRAGMENTS = load_rule_set(EXAMPLES / "rules.yaml").fragments


# A rule on the native OpenIFS grid, as AWI-ESM3 writes atmos_day_minmax_tasmax_* (the example
# rule set has none yet), with the example rule set's finishing steps.
NATIVE_RULES = """\
grid: {label: g235, type: unstructured, description: OpenIFS TCO95 native reduced Gaussian grid}
input_pattern: 'atmos_day_minmax_{variable}_(?P<first>\\d{4})-(?P<last>\\d{4})\\.nc$'
fragments:
  finish: %s
rules:
  tasmax:
    compound_name: atmos.tas.tmax-h2m-hxy-u.day.glb
    inputs: {tasmax: K}
    steps:
      - awiesm3.steps:xios_time
      - rename_to_output
      - convert_units
      - use: finish
"""
TASMAX = "atmos.tas.tmax-h2m-hxy-u.day.glb"


def load_native_rule(directory: Path) -> Rule:
    finish = yaml.safe_load((EXAMPLES / "rules.yaml").read_text())["fragments"]["finish"]
    path = directory / "native-rules.yaml"
    path.write_text(NATIVE_RULES % finish)
    return load_rule(path, "tasmax")


def write_run(tmp_path, name="run.yaml", **changes):
    """A run file like the example's, with its rules, and with ``changes`` to its top-level keys.

    ``input`` and ``output`` are left out unless given, so a test names its own directories.
    """
    data = yaml.safe_load((EXAMPLES / "run.yaml").read_text())
    data.pop("input"), data.pop("output"), data.pop("select")
    data["rule_set"] = str(EXAMPLES / "rules.yaml")
    data.update(changes)
    if data["rule_set"] is None:  # rule_set=None: the test brings its rules inline
        del data["rule_set"]
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return path


# XIOS pressure-level output has more levels than plev19, in hPa here to exercise conversion.
XIOS_PLEV_HPA = np.array(
    [1000, 975, 925, 850, 700, 600, 500, 400, 300, 250, 200, 150, 100, 70, 50, 30, 20, 10, 5, 1],
    dtype="float64",
)


# The native OpenIFS TCO95 grid (g235) has 40320 cells; 240 x 168 quadrilaterals have as many.
G235_CELLS = (240, 168)


def native_grid(nlat: int, nlon: int) -> dict:
    """Coordinates of an unstructured grid as XIOS writes one: ``nlat * nlon`` quadrilateral
    cells on a ``cell`` dimension, ``lat``/``lon`` and anticlockwise ``bounds_lat``/
    ``bounds_lon`` on (cell, nvertex), all float32 (real AWI-ESM3 ``atmos_day_minmax_*``)."""
    lat_edges = np.linspace(-90.0, 90.0, nlat + 1)
    lon_edges = np.linspace(0.0, 360.0, nlon + 1)
    lat, lon = np.meshgrid(
        (lat_edges[:-1] + lat_edges[1:]) / 2, (lon_edges[:-1] + lon_edges[1:]) / 2, indexing="ij"
    )
    south, north = lat_edges[:-1, None], lat_edges[1:, None]
    west, east = lon_edges[None, :-1], lon_edges[None, 1:]
    full = np.ones((nlat, nlon))
    vlat = np.stack([south * full, south * full, north * full, north * full], axis=-1)
    vlon = np.stack([west * full, east * full, east * full, west * full], axis=-1)
    n = nlat * nlon

    def f32(values):
        return values.reshape(n, *values.shape[2:]).astype("float32")

    return {
        "lat": (
            "cell",
            f32(lat),
            {"standard_name": "latitude", "units": "degrees_north", "bounds": "bounds_lat"},
        ),
        "lon": (
            "cell",
            f32(lon),
            {"standard_name": "longitude", "units": "degrees_east", "bounds": "bounds_lon"},
        ),
        "bounds_lat": (("cell", "nvertex"), f32(vlat)),
        "bounds_lon": (("cell", "nvertex"), f32(vlon)),
    }


XIOS_METHOD = {"average": "mean", "maximum": "maximum", "minimum": "minimum"}


def xios(
    variables: dict[str, str],
    n_time: int = 24,
    *,
    daily: bool = False,
    levels: np.ndarray | None = None,
    cells: tuple[int, int] | None = None,
    operation: str = "average",
    seed: int = 1,
    ranges: dict[str, tuple[float, float]] | None = None,
) -> xr.Dataset:
    """Raw OpenIFS output as XIOS writes it.

    ``time_counter`` plus an identical ``time_centered``, which each variable names in its
    ``coordinates`` encoding (as after reading a file). Monthly midpoints, or daily at noon.
    ``levels`` (hPa) adds a ``pressure_levels`` dimension, named as XIOS names it. ``cells``
    (nlat, nlon) puts the data on a native grid (``native_grid``) instead of 8 x 16 regular
    latitudes and longitudes. ``operation`` is XIOS's (``average``, ``maximum``). Each variable
    says how it was taken over time, as XIOS writes it (``cell_methods: time: mean (interval:
    6 h)``, ``online_operation: average``, ``interval_operation``, ``interval_write``; real
    AWI-ESM3 output). Values are
    random, uniform in ``ranges[name]`` (``0 .. 100`` for a variable not named there).
    """
    if daily:
        days = pd.date_range("2000-01-01 12:00", periods=n_time, freq="D")
        time = days.values.astype("datetime64[ns]")
    else:
        time, _ = monthly_time(n_time)
    lat, _ = _centers_and_bounds(-90.0, 90.0, 8)
    lon, _ = _centers_and_bounds(0.0, 360.0, 16)
    horizontal: tuple[str, ...] = ("lat", "lon")
    coords: dict = {"time_counter": time, "lat": lat, "lon": lon}
    grid_vars: dict = {}
    if cells is not None:
        horizontal = ("cell",)
        grid = native_grid(*cells)
        coords = {"time_counter": time, "lat": grid.pop("lat"), "lon": grid.pop("lon")}
        grid_vars = grid
    dims: tuple[str, ...] = ("time_counter", *horizontal)
    if levels is not None:
        dims = ("time_counter", "pressure_levels", *horizontal)
        coords["pressure_levels"] = ("pressure_levels", levels, {"units": "hPa"})
    coords["time_centered"] = ("time_counter", time)
    ds = xr.Dataset(grid_vars, coords=coords)
    shape = tuple(ds.sizes[d] for d in dims)
    rng = np.random.default_rng(seed)
    for name, units in variables.items():
        attrs = {} if units is None else {"units": units}  # None: a file without units
        attrs |= {
            "online_operation": operation,
            "cell_methods": f"time: {XIOS_METHOD[operation]} (interval: 6 h)",
            "interval_operation": "6 h",
            "interval_write": "1 d" if daily else "1 month",
        }
        low, high = (ranges or {}).get(name, (0.0, 100.0))
        ds[name] = (dims, (low + (high - low) * rng.random(shape)).astype("float32"), attrs)
        ds[name].encoding["coordinates"] = "time_centered" + (" lat lon" if cells else "")
    return ds


@pytest.fixture
def make_xios():
    return xios


def write_xios(
    directory: Path,
    stem: str,
    variables: dict[str, str],
    years: range,
    *,
    daily: bool = False,
    levels: np.ndarray | None = None,
    cells: tuple[int, int] | None = None,
    operation: str = "average",
    drop: tuple[str, ...] = (),
    seed: int = 1,
    ranges: dict[str, tuple[float, float]] | None = None,
) -> list[Path]:
    """Yearly files as XIOS writes them: ``{stem}_{year}-{year}.nc``.

    ``time_counter`` in seconds since the first year with a ``gregorian`` calendar,
    ``time_centered`` (listed in each variable's ``coordinates``), ``time_counter_bounds`` and
    some XIOS global attributes. ``drop`` removes time steps by date prefix (``"2001-03"``).
    """
    if daily:
        n = int(
            (np.datetime64(f"{years[-1] + 1}-01-01") - np.datetime64(f"{years[0]}-01-01")).astype(
                int
            )
        )
    else:
        n = 12 * len(years)
    full = xios(
        variables,
        n,
        daily=daily,
        levels=levels,
        cells=cells,
        operation=operation,
        seed=seed,
        ranges=ranges,
    )
    full = full.assign_coords(
        time_counter=full["time_counter"]
        + (np.datetime64(f"{years[0]}-01-01") - np.datetime64("2000-01-01"))
    )
    full = full.assign_coords(time_centered=("time_counter", full["time_counter"].values))
    keep = [not any(str(t).startswith(d) for d in drop) for t in full["time_counter"].values]
    full = full.isel(time_counter=np.flatnonzero(keep))
    half = np.timedelta64(12, "h") if daily else None
    paths = []
    for year in years:
        ds = full.sel(time_counter=str(year))
        if ds.sizes["time_counter"] == 0:
            continue
        t = ds["time_counter"].values
        if daily:
            bounds = np.stack([t - half, t + half], axis=1)
        else:
            starts = t.astype("datetime64[M]").astype("datetime64[ns]")
            ends = (t.astype("datetime64[M]") + np.timedelta64(1, "M")).astype("datetime64[ns]")
            bounds = np.stack([starts, ends], axis=1)
        ds["time_counter_bounds"] = (("time_counter", "axis_nbounds"), bounds)
        ds["time_counter"].attrs["bounds"] = "time_counter_bounds"
        ds.attrs = {"name": stem, "description": "Created by xios", "title": "Created by xios"}
        for name in ("time_counter", "time_centered", "time_counter_bounds"):
            ds[name].encoding.update(
                units=f"seconds since {years[0]}-01-01 00:00:00",
                calendar="gregorian",
                dtype="float64",
            )
        for name in variables:
            ds[name].encoding.pop("coordinates", None)
        path = directory / f"{stem}_{year}-{year}.nc"
        ds.to_netcdf(path)
        paths.append(path)
    return paths


class XiosFiles:
    """Writes XIOS-style files into one input directory."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def __call__(self, stem, variables, years=range(2000, 2002), **kw) -> list[Path]:
        return write_xios(self.directory, stem, variables, years, **kw)


@pytest.fixture
def xios_files(tmp_path) -> XiosFiles:
    directory = tmp_path / "outdata"
    directory.mkdir()
    return XiosFiles(directory)

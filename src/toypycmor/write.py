"""Write one CMIP7 file: name and directory from esgvoc, written atomically, reopened and checked.

1. The contract is checked against the vocabularies and the data against every output check;
   either failing stops before anything is written.
2. The file goes to a hidden temporary name in the target directory.
3. It is reopened from disk, and the output and file checks run on what was actually written
   (xarray moves attributes into ``.encoding`` on the way, so this is a real test). The values
   are summarized from the file, one on-disk chunk at a time: minimum, maximum, mean and missing.
   An infinite value (also what a value too large for the output type becomes), a time step
   without one valid value, or nothing but missing values fails.
4. Only then is it renamed to its final name. A failed check removes the temporary file.

Each file gets its own ``tracking_id``. Time and its bounds are written as float64 in
``time_units`` with the data's own calendar (``gregorian`` and ``standard`` as
``proleptic_gregorian`` when the dates allow, as CMIP7 asks); coordinates and bounds get no
``_FillValue`` or ``missing_value`` and are stored as double.
The output variable is compressed as CMOR does (deflate level 1 with shuffle), in on-disk chunks of
whole time steps: at least 4 MiB and at most 64 per file, one for a small file. How the input
files were stored (compression filters such as XIOS's blosc_zstd, on-disk chunks, the source
path) is dropped from every variable: it describes the input, and netCDF refuses some of it.
"""

import os
import warnings
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import cftime
import dask
import numpy as np
import xarray as xr

from toypycmor import __version__, cv
from toypycmor.checks import CheckReport, Finding, run_checks
from toypycmor.checks.roles import bounds_variable, time_coordinate
from toypycmor.contract import Contract

DEFAULT_TIME_UNITS = "days since 1850-01-01"


class WriteError(RuntimeError):
    def __init__(self, what: str, findings: Iterable[Finding]) -> None:
        self.findings = list(findings)
        super().__init__(what + ":\n" + "\n".join(f"  {f}" for f in self.findings))


@dataclass(frozen=True)
class Values:
    """The written variable's values, summarized from the file before it gets its final name."""

    minimum: float | None
    """Of the finite values; ``None`` when there are none."""
    maximum: float | None
    mean: float | None
    missing: int
    """Values that are NaN, written as the fill value."""
    size: int
    units: str
    infinite: int = 0
    """Infinite values; a value too large for the output type is written as one."""
    empty_steps: tuple[str, ...] = ()
    """Time steps without one valid value."""

    def __str__(self) -> str:
        if self.minimum is None or self.maximum is None or self.mean is None:
            return f"values: none valid; {self.missing} of {self.size} missing"
        return (
            f"values: {self.minimum:.6g} .. {self.maximum:.6g} {self.units}, "
            f"mean {self.mean:.6g}; {self.missing} of {self.size} missing"
        )

    def findings(self, name: str) -> list[Finding]:
        problems = []
        if self.infinite:
            problems.append(f"{self.infinite} infinite value(s)")
        if self.minimum is None:
            problems.append("no valid value at all")
        elif self.empty_steps:
            steps = ", ".join(self.empty_steps[:5]) + (" ..." if len(self.empty_steps) > 5 else "")
            problems.append(f"{len(self.empty_steps)} time step(s) without a valid value: {steps}")
        return [Finding("values", name, p) for p in problems]


@dataclass(frozen=True)
class Written:
    path: Path
    tracking_id: str
    report: CheckReport
    values: Values | None = None


def _calendar(ds: xr.Dataset, time: str) -> str:
    """The data's own calendar, by the name CMIP7 asks for.

    CF 1.12 deprecates ``gregorian`` for ``standard``, and CMIP7's checker refuses it; it
    recommends ``proleptic_gregorian``. The two differ only before 1582-10-15, so dates from
    then on (and their bounds) are written as ``proleptic_gregorian``, the same numbers; earlier
    ones keep ``standard``. numpy datetime64 values are proleptic Gregorian already; cftime
    values are standard-calendar dates outside datetime64's range (2262 on, or before 1582).
    """
    calendar = _input_calendar(ds, time)
    if calendar not in ("gregorian", "standard"):
        return calendar
    values = ds[time].values
    if values.dtype.kind == "M":
        return "proleptic_gregorian"
    bnds = bounds_variable(ds, time)
    earliest = min(ds[bnds].values.min() if bnds is not None else values.min(), values.min())
    return "proleptic_gregorian" if earliest >= GREGORIAN_START else "standard"


GREGORIAN_START = cftime.DatetimeGregorian(1582, 10, 15)
"""The first Gregorian date; the standard calendar is Julian before it."""


def _input_calendar(ds: xr.Dataset, time: str) -> str:
    values = ds[time].values
    if values.dtype == object and values.size:
        return str(values.flat[0].calendar)
    return str(ds[time].encoding.get("calendar", "proleptic_gregorian"))


# How a variable was stored in its input file; never carried to the output.
_STORAGE = frozenset(
    {
        "zlib", "szip", "zstd", "bzip2", "blosc", "compression", "complevel", "shuffle",
        "fletcher32", "contiguous", "chunksizes", "preferred_chunks", "endian",
        "least_significant_digit", "significant_digits", "quantize_mode", "source",
        "original_shape",
    }
)  # fmt: skip
OUTPUT_COMPRESSION = {"zlib": True, "complevel": 1, "shuffle": True}  # as CMOR writes


# CMIP7 file rules (checker FILE004d, FILE004a): data chunks of at least 4 MiB unless there is
# only one, and the whole chunk index before the first data chunk. HDF5's first index node
# holds 64 chunks; with more, the next node is written after data and the file fails.
MIN_CHUNK_BYTES = 4 * 1024 * 1024
MAX_CHUNKS = 64


def steps_per_chunk(da: xr.DataArray, time: str, itemsize: int) -> int:
    """Time steps in one on-disk chunk of ``da``: enough for 4 MiB, at most 64 chunks."""
    steps = da.sizes[time]
    step_bytes = itemsize * (da.size // steps if steps else 0)
    for_size = -(-MIN_CHUNK_BYTES // step_bytes) if step_bytes else steps
    return max(1, min(steps, max(for_size, -(-steps // MAX_CHUNKS))))


def _storage_chunks(da: xr.DataArray, time: str | None, itemsize: int) -> xr.DataArray:
    """``da`` with on-disk chunks of whole time steps (every other dimension whole), its Dask
    chunks cut the same along time unless their boundaries already fall on on-disk ones.

    Otherwise netCDF chunks spanning several Dask chunks are compressed and
    rewritten once per Dask chunk under the file lock (a 400 MB write on 4 workers took 74 s
    instead of 4 s, and the file grew to 1.5 GB with the old copies).
    """
    if time is None or time not in da.dims:
        da.encoding["chunksizes"] = da.shape  # one chunk
        return da
    per = steps_per_chunk(da, time, itemsize)
    if da.chunks is not None and not _aligned(da.chunks[da.dims.index(time)], per):
        da = da.chunk({time: per})
    da.encoding["chunksizes"] = tuple(per if d == time else da.sizes[d] for d in da.dims)
    return da


def _aligned(chunks: tuple[int, ...], per: int) -> bool:
    """Every Dask chunk boundary on an on-disk chunk boundary: then each on-disk chunk is
    written once, and a Dask chunk holding several (a whole year of a file) needn't be cut,
    which would make one input chunk feed many tasks."""
    return all(size % per == 0 for size in chunks[:-1])


def as_written(ds: xr.Dataset, contract: Contract) -> xr.Dataset:
    """``ds`` with the output variable's Dask chunks as ``write`` cuts them before writing."""
    name = contract.output_name
    itemsize = np.dtype(contract.processing.output_dtype or "float32").itemsize
    da = ds[name].copy(deep=False)
    return ds.assign({name: _storage_chunks(da, time_coordinate(ds, contract), itemsize)})


def _values(ds: xr.Dataset, name: str, time: str) -> Values:
    """Summarize ``ds[name]`` (lazy, one on-disk chunk per Dask chunk) in one pass."""
    da = ds[name]
    finite = xr.apply_ufunc(np.isfinite, da, dask="allowed")
    values = da.where(finite).astype("float64")
    (stats,) = dask.compute(
        {
            "minimum": values.min().data,
            "maximum": values.max().data,
            "mean": values.mean().data,
            "missing": da.isnull().sum().data,
            "infinite": xr.apply_ufunc(np.isinf, da, dask="allowed").sum().data,
            "per_step": finite.sum([d for d in da.dims if d != time]).data,
        }
    )
    per_step = np.asarray(stats.pop("per_step"))
    number = {k: float(v) for k, v in stats.items()}
    return Values(
        *(None if np.isnan(number[k]) else number[k] for k in ("minimum", "maximum", "mean")),
        missing=int(number["missing"]),
        size=int(da.size),
        units=str(da.attrs.get("units", "")),
        infinite=int(number["infinite"]),
        empty_steps=tuple(
            _step_label(t) for t, n in zip(ds[time].values, per_step, strict=True) if n == 0
        ),
    )


def _step_label(value: object) -> str:
    if isinstance(value, np.datetime64):
        return str(np.datetime_as_string(value, unit="D"))
    return str(value)[:10]


def _encode(ds: xr.Dataset, contract: Contract, time_units: str) -> xr.Dataset:
    out = ds.copy(deep=False)  # new variable objects, so encodings can change; data shared
    name = contract.output_name
    dtype = contract.processing.output_dtype or "float32"
    for var in out.variables:
        out[var].encoding = {k: v for k, v in out[var].encoding.items() if k not in _STORAGE}
        if var == name:
            continue
        # CF: no fill value on coordinates and bounds.
        dropped = ("_FillValue", "missing_value", "coordinates")
        out[var].encoding = {k: v for k, v in out[var].encoding.items() if k not in dropped}
        out[var].encoding["_FillValue"] = None
        if out[var].dtype.kind == "f":
            # CMIP7 wants coordinates and bounds in double; XIOS stores pressure_levels as
            # float32, and that storage type stays in the encoding after the values change.
            out[var].encoding["dtype"] = "float64"
        if var in out.data_vars:
            # Bounds: xarray would list scalar coordinates (height) on them too.
            out[var].encoding["coordinates"] = None
    time = time_coordinate(out, contract)
    out[name].encoding = {**out[name].encoding, "dtype": dtype, **OUTPUT_COMPRESSION}
    out[name] = _storage_chunks(out[name], time, np.dtype(dtype).itemsize)
    if time is not None:
        calendar = _calendar(out, time)
        targets = [time]
        bnds = bounds_variable(out, time)
        if bnds is not None:
            targets.append(bnds)
        for var in targets:
            out[var].encoding.update(units=time_units, calendar=calendar, dtype="float64")
    return out


def write(
    ds: xr.Dataset,
    contract: Contract,
    root: str | os.PathLike,
    *,
    steps: Iterable[str] = (),
    time_units: str = DEFAULT_TIME_UNITS,
    version: str | None = None,
    overwrite: bool = False,
) -> Written:
    """Write ``ds`` as one CMIP7 file under ``root``; return its path, tracking_id and checks.

    ``steps`` (labels of the steps that ran) go into ``history``. ``version`` is the directory
    date, ``v`` plus today's date by default.
    """
    problems = cv.check_contract(contract)
    if problems:
        raise WriteError(
            "the contract fails the CMIP7 vocabularies",
            [Finding("vocabulary", contract.output_name, p) for p in problems],
        )
    before = run_checks(ds, contract, scope="output")
    if not before.ok:
        raise WriteError("the data fails output checks", before.findings(step="before writing"))

    now = datetime.now(UTC)
    time = time_coordinate(ds, contract)
    assert time is not None  # frequency_matches passed, so there is one
    span = cv.time_range(ds[time].values, contract.variable.frequency)
    directory = Path(root) / cv.directory(contract, version or now.strftime("v%Y%m%d"))
    path = directory / cv.file_name(contract, span)
    if path.exists() and not overwrite:
        raise FileExistsError(f"{path} exists; pass overwrite=True to replace it")

    tracking_id = cv.new_tracking_id()
    steps = list(steps)
    history = None
    if steps:
        history = f"{now:%Y-%m-%dT%H:%M:%SZ} toypycmor {__version__}: {', '.join(steps)}"
    out = _encode(ds, contract, time_units)
    measures = cv.cell_measures(contract)
    if measures:
        out[contract.output_name].attrs["cell_measures"] = measures
    out.attrs = cv.global_attributes(
        contract, tracking_id=tracking_id, creation_date=now, history=history
    )

    directory.mkdir(parents=True, exist_ok=True)
    tmp = directory / f".{path.name}.{os.getpid()}.part"
    name = contract.output_name
    try:
        with warnings.catch_warnings():
            # A value too large for the output type: found below as an infinite value.
            warnings.filterwarnings("ignore", "overflow encountered in cast", RuntimeWarning)
            out.to_netcdf(tmp, format="NETCDF4")
        # Read back the way the data came: cftime dates stay cftime (xarray would try datetime64
        # first and warn when they don't fit, as standard-calendar dates before 1582 don't).
        cftime = out[time].values.dtype == object if time is not None else False
        dates = xr.coders.CFDatetimeCoder(use_cftime=True) if cftime else True
        with xr.open_dataset(tmp, chunks={}, decode_times=dates) as reopened:
            values = _values(reopened, name, time)
        problems = values.findings(name)
        if problems:
            raise WriteError(f"the written values fail checks ({path.name}, {values})", problems)
        with xr.open_dataset(tmp, decode_times=dates) as reopened:
            report = CheckReport(
                [
                    *run_checks(reopened, contract, scope="output"),
                    *run_checks(reopened, contract, scope="file"),
                ]
            )
        if not report.ok:
            raise WriteError(f"the written file fails checks ({path.name})", report.findings())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return Written(path, tracking_id, report, values)

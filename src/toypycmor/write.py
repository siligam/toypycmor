"""Write one CMIP7 file: name and directory from esgvoc, written atomically, reopened and checked.

1. The contract is checked against the vocabularies and the data against every output check;
   either failing stops before anything is written.
2. The file goes to a hidden temporary name in the target directory.
3. It is reopened from disk, and the output and file checks run on what was actually written
   (xarray moves attributes into ``.encoding`` on the way, so this is a real test).
4. Only then is it renamed to its final name. A failed check removes the temporary file.

Each file gets its own ``tracking_id``. Time and its bounds are written as float64 in
``time_units`` with the data's own calendar; coordinates and bounds get no ``_FillValue``.
The output variable is compressed as CMOR does: deflate level 1 with shuffle, one on-disk chunk per
time step. How the input
files were stored (compression filters such as XIOS's blosc_zstd, on-disk chunks, the source
path) is dropped from every variable: it describes the input, and netCDF refuses some of it.
"""

import os
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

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
class Written:
    path: Path
    tracking_id: str
    report: CheckReport


def _calendar(ds: xr.Dataset, time: str) -> str:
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


def _one_chunk_per_step(da: xr.DataArray, time: str | None) -> dict:
    """On-disk chunks of one time step, every other dimension whole, as CMOR writes.

    Without them netCDF picks chunks spanning many steps (32 months of a 720 x 1440 field), and
    dask writes one step at a time: each compressed chunk is then rewritten once per step under
    the file lock. On a 4-worker cluster that made a 400 MB write take 74 s instead of 4 s, and
    the file 1.5 GB (the old copies stay in it).
    """
    if time is None or time not in da.dims:
        return {}
    return {"chunksizes": tuple(1 if d == time else da.sizes[d] for d in da.dims)}


def _encode(ds: xr.Dataset, contract: Contract, time_units: str) -> xr.Dataset:
    out = ds.copy(deep=False)  # new variable objects, so encodings can change; data shared
    name = contract.output_name
    dtype = contract.processing.output_dtype or "float32"
    for var in out.variables:
        out[var].encoding = {k: v for k, v in out[var].encoding.items() if k not in _STORAGE}
        if var == name:
            continue
        # CF: no fill value on coordinates and bounds.
        out[var].encoding = {
            k: v for k, v in out[var].encoding.items() if k not in ("_FillValue", "coordinates")
        }
        out[var].encoding["_FillValue"] = None
        if var in out.data_vars:
            # Bounds: xarray would list scalar coordinates (height) on them too.
            out[var].encoding["coordinates"] = None
    time = time_coordinate(out, contract)
    out[name].encoding = {
        **out[name].encoding,
        "dtype": dtype,
        **OUTPUT_COMPRESSION,
        **_one_chunk_per_step(out[name], time),
    }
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
    out.attrs = cv.global_attributes(
        contract, tracking_id=tracking_id, creation_date=now, history=history
    )

    directory.mkdir(parents=True, exist_ok=True)
    tmp = directory / f".{path.name}.{os.getpid()}.part"
    try:
        out.to_netcdf(tmp, format="NETCDF4")
        with xr.open_dataset(tmp) as reopened:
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
    return Written(path, tracking_id, report)

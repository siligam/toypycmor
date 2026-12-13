"""The input edge: find each named input's files, open them lazily, merge, check for gaps.

Not a step: it sits before the steps, like ``write`` sits after them.

- Each input's ``pattern`` (a regular expression on the file name, from the rule) selects files
  in the input directory. No match is an error naming the input and the pattern.
- Files are opened with Dask, one chunk per file; only the input's variable and its
  coordinates are kept.
- ``years`` (first, last) selects time steps; asking for years the files don't have is an error.
- Named inputs are merged with ``join="exact"``: inputs that don't share their coordinates
  (one month short) are refused, never silently cut to the common part.
- Gaps and duplicates are refused with the periods named (``2000-03..2000-05``), for daily,
  monthly and yearly input. Other spacings aren't gap-checked yet.
"""

import itertools
import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import xarray as xr

from toypycmor.checks.roles import is_datetime_like
from toypycmor.contract import Contract, Input
from toypycmor.timeaxis import next_period, period_start


class InputError(RuntimeError):
    """The input files are missing, don't fit together, or don't cover what was asked for."""


def find_files(directory: Path, spec: Input) -> list[Path]:
    if not spec.pattern:
        raise InputError(f"input {spec.name!r}: no file pattern in the rule")
    try:
        pattern = re.compile(spec.pattern)
    except re.error as err:
        raise InputError(f"input {spec.name!r}: bad pattern {spec.pattern!r}: {err}") from err
    if not directory.is_dir():
        raise InputError(f"input directory {directory} does not exist")
    files = sorted(p for p in directory.iterdir() if p.is_file() and pattern.search(p.name))
    if not files:
        raise InputError(f"input {spec.name!r}: no file in {directory} matches {spec.pattern!r}")
    return files


def _time_dim(ds: xr.Dataset) -> str | None:
    dims = [str(d) for d in ds.dims if d in ds.coords and is_datetime_like(ds[d].values)]
    return dims[0] if len(dims) == 1 else None


def _open(directory: Path, spec: Input, years: tuple[int, int] | None) -> xr.Dataset:
    files = find_files(directory, spec)
    ds = xr.open_mfdataset(
        files,
        combine="by_coords",
        data_vars="minimal",
        coords="minimal",
        compat="override",
        chunks={},
        decode_times=xr.coders.CFDatetimeCoder(use_cftime=None),
    )
    if spec.variable not in ds.data_vars:
        raise InputError(
            f"input {spec.name!r}: no variable {spec.variable!r} in {files[0].name} "
            f"(has: {', '.join(map(str, ds.data_vars))})"
        )
    ds = ds[[spec.variable]]
    time = _time_dim(ds)
    if years is not None:
        if time is None:
            raise InputError(f"input {spec.name!r}: years given, but no time dimension")
        first, last = years
        ds = ds.sel({time: slice(f"{first}", f"{last}")})
        if ds.sizes[time] == 0:
            raise InputError(
                f"input {spec.name!r}: no time steps in {first}-{last} in {len(files)} file(s)"
            )
    ds.encoding["source_files"] = [str(p) for p in files]
    return ds


def _dates(values: np.ndarray) -> list[Any]:
    if values.dtype.kind == "M":
        return list(pd.DatetimeIndex(values))
    return list(values)


def _frequency(values: np.ndarray) -> str | None:
    """day, mon or yr from the median spacing; None for anything else."""
    if values.size < 2:
        return None
    dates = _dates(values)
    days = np.median([(b - a).total_seconds() / 86400 for a, b in itertools.pairwise(dates)])
    for name, low, high in (("day", 0.9, 1.1), ("mon", 27, 32), ("yr", 359, 367)):
        if low <= days <= high:
            return name
    return None


def _label(t: Any, frequency: str) -> str:
    if frequency == "day":
        return f"{t.year:04d}-{t.month:02d}-{t.day:02d}"
    if frequency == "mon":
        return f"{t.year:04d}-{t.month:02d}"
    return f"{t.year:04d}"


def gaps_and_duplicates(
    values: np.ndarray, frequency: str, years: tuple[int, int] | None = None
) -> tuple[list[str], list[str]]:
    """Missing periods as ranges (``2000-03..2000-05``), and periods present more than once.

    Expected: every period from the first to the last present, or all of ``years``.
    Calendar-aware: steps through the data's own calendar (a 360_day year has 360 days).
    """
    starts = [period_start(t, frequency) for t in _dates(values)]
    counts: dict[str, int] = {}
    for start in starts:
        key = _label(start, frequency)
        counts[key] = counts.get(key, 0) + 1
    duplicates = [k for k, n in counts.items() if n > 1]
    if not starts:
        return [], duplicates
    first, end = min(starts), next_period(max(starts), frequency)
    if years is not None:
        first = first.replace(year=years[0], month=1, day=1)
        end = first.replace(year=years[1] + 1)
    runs: list[list[str]] = []
    previous_missing = False
    t = first
    while t < end:
        label = _label(t, frequency)
        if label not in counts:
            if previous_missing:
                runs[-1][1] = label
            else:
                runs.append([label, label])
        previous_missing = label not in counts
        t = next_period(t, frequency)
    return [a if a == b else f"{a}..{b}" for a, b in runs], duplicates


def _check_gaps(ds: xr.Dataset, name: str, years: tuple[int, int] | None) -> None:
    time = _time_dim(ds)
    if time is None:
        return
    frequency = _frequency(ds[time].values)
    if frequency is None:
        return
    missing, duplicates = gaps_and_duplicates(ds[time].values, frequency, years)
    if duplicates:
        raise InputError(f"input {name!r}: present twice: {', '.join(duplicates)}")
    if missing:
        raise InputError(f"input {name!r}: missing {', '.join(missing)}")


def open_inputs(
    contract: Contract,
    directory: str | Path,
    *,
    years: tuple[int, int] | None = None,
) -> xr.Dataset:
    """Open every named input of the contract, merged into one lazy dataset."""
    directory = Path(directory)
    parts = []
    sources: dict[str, list[str]] = {}
    for spec in contract.inputs.values():
        ds = _open(directory, spec, years)
        _check_gaps(ds, spec.name, years)
        sources[spec.name] = ds.encoding["source_files"]
        parts.append(ds)
    try:
        # combine_attrs also applies to each variable's attributes: "drop" would lose units.
        merged = xr.merge(parts, join="exact", compat="override", combine_attrs="override")
    except ValueError as err:
        names = ", ".join(contract.inputs)
        raise InputError(f"inputs {names} don't share their coordinates: {err}") from err
    merged.attrs = {}  # the model's global attributes don't describe the CMIP7 output
    merged.encoding["source_files"] = sources
    return merged

"""The input edge: find each named input's files, open them lazily, merge, check for gaps.

Not a step: it sits before the steps, like ``write`` sits after them.

- Each input's ``pattern`` (a regular expression on the file name, from the rule) selects files
  in the input directory. No match is an error naming the input and the pattern.
- Files are opened lazily with Dask; only the input's variable and its coordinates are kept.
  One chunk per file, except for input finer than the output (daily for a monthly mean): then
  one chunk per output period (``period``, the output frequency), cut before Dask reads, so a
  monthly output chunk reads one month of the file. One chunk per file would make all twelve
  months depend on the whole year, and a distributed cluster then copies that year to every
  worker that computes one of its months.
- ``years`` (first, last) selects time steps; asking for years the files don't have is an error.
  A pattern with the named groups ``first`` and ``last`` (``(?P<first>\\d{4})-(?P<last>\\d{4})``)
  says which years each file holds: files outside ``years`` are then not opened at all. Without
  them every matching file is opened and the years are picked from the time axis.
- Named inputs are merged with ``join="exact"``: inputs that don't share their coordinates
  (one month short) are refused, never silently cut to the common part.
- Variables without a units attribute get theirs from the model's units table, if the run names
  one (``awiesm3.units:XIOS``): filled in only where missing, never over a file's own units, and
  reported by the input check.
- Gaps and duplicates are refused with the periods named (``2000-03..2000-05``). The input's
  period is the output's or a finer one (day, 6hr, 3hr, 1hr). With time bounds (CF ``bounds``,
  as XIOS writes ``time_counter_bounds``) it comes from the cells: each must be one whole
  calendar period, the same for all, and hold its time value; input coarser than the output
  is refused by name. Without bounds it comes from the spacing of the time steps; a gap never
  makes it coarser, so monthly input with every other month missing is refused, not read as
  two-monthly. Outputs with other frequencies (dec, subhr) aren't gap-checked.
- With time bounds, each time value is then moved to the middle of its cell, and the bounds
  are dropped. The steps that set the output's bounds read the period from the time value; a
  value stamped at the end of its cell (a January mean at 1 February) would otherwise be
  written as the next period. XIOS stamps the middle, so its values don't move; how many did
  is recorded (``time_moved``) and shown by ``diagnose``.
"""

import importlib
import itertools
import re
import warnings
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import xarray as xr
from xarray import SerializationWarning

from toypycmor.checks.roles import is_datetime_like
from toypycmor.contract import Contract, Input
from toypycmor.contract.cell_methods import time_methods
from toypycmor.contract.variable import APPROX_INTERVAL_DAYS
from toypycmor.timeaxis import midpoints, next_period, period_bounds, period_start
from toypycmor.units import UnitsError, parse_units

# ``input_frequency_from`` when there are no time bounds: the frequency is read from the steps.
TIME_STEPS = "time steps"


class InputError(RuntimeError):
    """The input files are missing, don't fit together, or don't cover what was asked for."""


def find_files(directory: Path, spec: Input, years: tuple[int, int] | None = None) -> list[Path]:
    """The files matching the input's pattern; with ``years`` and a pattern naming the groups
    ``first`` and ``last``, only those whose years overlap ``years``."""
    return _select_files(directory, spec, years)[0]


def _select_files(
    directory: Path, spec: Input, years: tuple[int, int] | None
) -> tuple[list[Path], int, tuple[int, int] | None]:
    """``find_files``, plus how many files matched and, when the pattern names them, the years
    all matching files hold (by their names)."""
    if not spec.pattern:
        raise InputError(f"input {spec.name!r}: no file pattern in the rule")
    try:
        pattern = re.compile(spec.pattern)
    except re.error as err:
        raise InputError(f"input {spec.name!r}: bad pattern '{spec.pattern}': {err}") from err
    if not directory.is_dir():
        raise InputError(f"input directory {directory} does not exist")
    # Name first: is_file() is a stat() per file, slow on Lustre in a directory of 40k files
    files = sorted(p for p in directory.iterdir() if pattern.search(p.name) and p.is_file())
    if not files:
        raise InputError(f"input {spec.name!r}: no file in {directory} matches '{spec.pattern}'")
    if not {"first", "last"} <= pattern.groupindex.keys():
        return files, len(files), None
    named = []
    for path in files:
        match = pattern.search(path.name)
        assert match is not None
        start, end = match["first"][:4], match["last"][:4]
        if not (start.isdigit() and end.isdigit()):
            raise InputError(
                f"input {spec.name!r}: the groups first and last of '{spec.pattern}' must be "
                f"years, got {match['first']!r} and {match['last']!r} in {path.name}"
            )
        named.append((path, int(start), int(end)))
    held = (min(n[1] for n in named), max(n[2] for n in named))
    if years is None:
        return files, len(files), held
    first, last = years
    kept = [path for path, start, end in named if start <= last and end >= first]
    if not kept:
        raise InputError(
            f"input {spec.name!r}: no file in {directory} holds {first}-{last} "
            f"(by the years in the names, '{spec.pattern}')"
        )
    return kept, len(files), held


def load_units_table(ref: str) -> dict[str, str]:
    """``"awiesm3.units:XIOS"`` -> that mapping of variable name to units, checked."""
    module_name, _, attr = ref.partition(":")
    try:
        module = importlib.import_module(module_name)
    except ImportError as err:
        raise InputError(f"units table {ref!r}: can't import {module_name!r}: {err}") from err
    table = getattr(module, attr, None)
    if not isinstance(table, Mapping):
        raise InputError(f"units table {ref!r}: {attr!r} is not a mapping in {module_name!r}")
    problems = []
    for name, units in table.items():
        try:
            parse_units(str(units))
        except UnitsError as err:
            problems.append(f"{name}: {err}")
    if problems:
        raise InputError(f"units table {ref!r}: " + "; ".join(problems))
    return {str(k): str(v) for k, v in table.items()}


def _time_dim(ds: xr.Dataset) -> str | None:
    dims = [str(d) for d in ds.dims if d in ds.coords and is_datetime_like(ds[d].values)]
    return dims[0] if len(dims) == 1 else None


# From coarse to fine: an input's period is the output's or one further down this list.
_PERIODS = ("yr", "mon", "day", "6hr", "3hr", "1hr")


def input_frequency(values: np.ndarray, output: str) -> str | None:
    """The period of an input time axis: ``output`` or the first finer one the steps fit.

    The steps fit a period when their median spacing is at least 85 % of it, so 28-day months
    count as monthly. A gap can only widen the spacing, so it never makes the period coarser
    than the output's: monthly input with every other month missing stays monthly, and its gaps
    are found. One time step gives ``output``. ``None`` when ``output`` isn't one of the periods
    here (dec, subhr) or the steps are closer than an hour.
    """
    if output not in _PERIODS:
        return None
    candidates = _PERIODS[_PERIODS.index(output) :]
    if values.size < 2:
        return output
    dates = _dates(values)
    days = float(np.median([(b - a).total_seconds() / 86400 for a, b in itertools.pairwise(dates)]))
    return next((f for f in candidates if days >= 0.85 * APPROX_INTERVAL_DAYS[f]), None)


def period_chunks(values: np.ndarray, period: str) -> tuple[int, ...]:
    """Time steps per calendar period, in order: (31, 29, 31, ...) for daily 2000 by month."""
    starts = [period_start(t, period) for t in _dates(values)]
    return tuple(len(list(group)) for _, group in itertools.groupby(starts))


def _finer_than(values: np.ndarray, period: str) -> bool:
    found = input_frequency(values, period)
    return found is not None and found != period


def _open_file(path: Path, period: str | None, cftime: bool | None = None) -> xr.Dataset:
    """One file, lazy: one Dask chunk, or one per ``period`` if the file is finer than that.

    Dates as numpy datetime64 where they fit (``cftime=None``), else cftime; ``cftime=True``
    for cftime throughout.
    """
    with warnings.catch_warnings():
        # Standard-calendar dates outside datetime64's range (2262 and later, before 1582)
        # come back as cftime with a warning; _open_files then reopens all files that way.
        warnings.filterwarnings(
            "ignore", "Unable to decode time axis into full numpy.datetime64", SerializationWarning
        )
        ds = xr.open_dataset(path, decode_times=xr.coders.CFDatetimeCoder(use_cftime=cftime))
    time = _time_dim(ds)
    chunks: dict[str, tuple[int, ...]] = {}
    if period is not None and time is not None and _finer_than(ds[time].values, period):
        chunks[time] = period_chunks(ds[time].values, period)
    return ds.chunk(chunks)


def _open_files(files: list[Path], period: str | None) -> list[xr.Dataset]:
    """Every file, with its dates all of one kind: datetime64 if they all fit, else cftime.

    A run crossing 2262 has files on both sides; datetime64 for the early ones and cftime for
    the late ones can't be combined ("mixed types").
    """
    opened = [_open_file(f, period) for f in files]
    kinds = {_date_kind(ds) for ds in opened} - {None}
    if len(kinds) > 1:
        for ds in opened:
            ds.close()
        opened = [_open_file(f, period, cftime=True) for f in files]
    return opened


def _date_kind(ds: xr.Dataset) -> str | None:
    time = _time_dim(ds)
    return None if time is None else ds[time].values.dtype.kind


def _open(
    directory: Path,
    spec: Input,
    years: tuple[int, int] | None,
    units: Mapping[str, str],
    units_source: str,
    period: str | None,
    time_stamps: str | None = None,
) -> xr.Dataset:
    files, matched, held = _select_files(directory, spec, years)
    opened = _open_files(files, period)
    ds = xr.combine_by_coords(
        opened,
        data_vars="minimal",
        coords="minimal",
        compat="override",
        combine_attrs="override",
    )
    assert isinstance(ds, xr.Dataset)

    def close() -> None:  # as open_mfdataset does
        for part in opened:
            part.close()

    ds.set_close(close)
    if spec.variable not in ds.data_vars:
        raise InputError(
            f"input {spec.name!r}: no variable {spec.variable!r} in {files[0].name} "
            f"(has: {', '.join(map(str, ds.data_vars))})"
        )
    keep = [spec.variable]
    time = _time_dim(ds)
    bounds = ds[time].attrs.get("bounds") if time is not None else None
    if bounds is not None:
        if bounds not in ds.variables:
            raise InputError(
                f"input {spec.name!r}: {time} names bounds {bounds!r}, not in {files[0].name}"
            )
        keep.append(bounds)  # kept for the gap check, dropped after it
    # Cell bounds of the other coordinates (XIOS bounds_lat on a native grid: the vertices,
    # which can't be inferred from the cell centres), as coordinates: open_input keeps only
    # the input's data variable.
    cell_bounds = []
    for name in sorted(str(c) for c in ds[spec.variable].coords):
        found = ds[name].attrs.get("bounds") or ds[name].encoding.get("bounds")
        if name != time and found in ds.data_vars:
            cell_bounds.append(found)
    ds = ds[keep + cell_bounds].set_coords(cell_bounds)
    if time is not None and bounds is None and time_stamps != "instant":
        ds = _place_stamps(ds, time, spec.name, time_stamps, period)
    if "units" not in ds[spec.variable].attrs and spec.variable in units:
        ds[spec.variable] = ds[spec.variable].assign_attrs(units=units[spec.variable])
        ds.encoding["units_assumed"] = {spec.variable: units_source}
    if years is not None:
        if time is None:
            raise InputError(f"input {spec.name!r}: years given, but no time dimension")
        first, last = years
        if held is None and ds.sizes[time]:  # the names don't say; the time axis of all does
            ends = _dates(ds[time].values[[0, -1]])
            held = (ends[0].year, ends[1].year)
        if bounds is not None:  # by the cell, wherever its time value sits
            year = np.array([t.year for t in _dates(midpoints(ds[bounds].values))])
            ds = ds.isel({time: np.flatnonzero((year >= first) & (year <= last))})
        else:
            ds = ds.sel({time: slice(f"{first}", f"{last}")})
        if ds.sizes[time] == 0:
            raise InputError(
                f"input {spec.name!r}: no time steps in {first}-{last} in {len(files)} file(s)"
            )
        if ds.encoding.get("time_moved"):  # start or end stamps: every value moved
            ds.encoding["time_moved"] = ds.sizes[time]
    ds.encoding["source_files"] = [str(p) for p in files]
    # For diagnose: how many files matched, whether the names gave the years, and the years
    # all matching files hold (by the names, or by the time axis when all were opened).
    ds.encoding["file_years"] = {
        "matched": matched,
        "named": "first" in re.compile(spec.pattern or "").groupindex,
        "held": held,
    }
    return ds


def _dates(values: np.ndarray) -> list[Any]:
    if values.dtype.kind == "M":
        return list(pd.DatetimeIndex(values))
    return list(values)


def _label(t: Any, frequency: str) -> str:
    if frequency in ("1hr", "3hr", "6hr"):
        return f"{t.year:04d}-{t.month:02d}-{t.day:02d}T{t.hour:02d}"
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


def _stamp(t: Any) -> str:
    day = f"{t.year:04d}-{t.month:02d}-{t.day:02d}"
    return day if (t.hour, t.minute, t.second) == (0, 0, 0) else f"{day}T{t:%H:%M}"


def bounds_frequency(values: np.ndarray, bounds: np.ndarray, output: str) -> str:
    """The period of an input time axis with bounds, read from its cells, not their spacing.

    Every cell must be one whole calendar period, the same for all, ``output``'s or a finer
    one, and hold its own time value. A gap between cells then can't be mistaken for a coarser
    period, and a time value at the end of its cell still names the right period.
    Raises ``ValueError`` saying which cell is wrong.
    """
    candidates = _PERIODS[_PERIODS.index(output) :]
    starts, ends = _dates(bounds[:, 0]), _dates(bounds[:, 1])
    for t, start, end in zip(_dates(values), starts, ends, strict=True):
        if not start <= t <= end:
            raise ValueError(
                f"time {_stamp(t)} is outside its bounds {_stamp(start)}..{_stamp(end)}"
            )

    def whole(start: Any, end: Any, period: str) -> bool:
        return period_start(start, period) == start and next_period(start, period) == end

    if not starts:
        return output
    # The first cell sets the period; every other cell must be one of the same.
    period = next((p for p in candidates if whole(starts[0], ends[0], p)), None)
    for start, end in zip(starts, ends, strict=True):
        cell = f"time bounds {_stamp(start)}..{_stamp(end)}"
        if period is None:
            *rest, last = candidates
            names = f"{', '.join(rest)} or {last}" if rest else last
            raise ValueError(f"{cell} are not one whole {names} (the output is {output})")
        if not whole(start, end, period):
            raise ValueError(f"{cell} are not one whole {period}, as the first cell is")
    assert period is not None
    return period


def _check_gaps(
    ds: xr.Dataset, name: str, years: tuple[int, int] | None, output: str | None
) -> None:
    time = _time_dim(ds)
    if time is None:
        return
    output = output or "yr"  # no output given: start from the coarsest period
    if output not in _PERIODS:
        return
    values = ds[time].values
    bounds = ds[time].attrs.get("bounds")
    if bounds in ds.variables:
        cells = ds[bounds].values
        try:
            frequency = bounds_frequency(values, cells, output)
        except ValueError as err:
            raise InputError(f"input {name!r}: {err}") from err
        values = midpoints(cells)  # the cell names the period, wherever the time value sits
        ds.encoding["input_frequency"] = frequency
        ds.encoding["input_frequency_from"] = bounds
    else:
        found = input_frequency(values, output)
        if found is None:
            raise InputError(f"input {name!r}: time steps less than an hour apart")
        frequency = found
        ds.encoding["input_frequency"] = frequency
        ds.encoding["input_frequency_from"] = TIME_STEPS
    missing, duplicates = gaps_and_duplicates(values, frequency, years)
    if duplicates:
        raise InputError(f"input {name!r}: present twice: {', '.join(duplicates)}")
    if missing:
        raise InputError(f"input {name!r}: missing {', '.join(missing)}")


def open_input(
    directory: Path,
    spec: Input,
    *,
    years: tuple[int, int] | None = None,
    units: Mapping[str, str] | None = None,
    units_source: str = "",
    period: str | None = None,
    time_stamps: str | None = None,
) -> xr.Dataset:
    """One named input: its files, opened lazily, units filled from ``units``, gaps refused.

    ``period``: the output frequency (``mon``); input finer than that is chunked by it.
    ``time_stamps``: where in its period a time value sits, for files without time bounds;
    ``"instant"`` for output of instantaneous values, whose stamps are not periods.
    """
    ds = _open(Path(directory), spec, years, units or {}, units_source, period, time_stamps)
    _check_gaps(ds, spec.name, years, period)
    ds = _to_cell_middles(ds)
    return ds.drop_vars([v for v in ds.data_vars if v != spec.variable])


def _to_cell_middles(ds: xr.Dataset) -> xr.Dataset:
    """Each time value at the middle of its bounds cell, so its period can't be misread."""
    time = _time_dim(ds)
    bounds = ds[time].attrs.get("bounds") if time is not None else None
    if time is None or bounds not in ds.variables:
        return ds
    return _move_time(ds, time, midpoints(ds[bounds].values))


def _move_time(ds: xr.Dataset, time: str, middles: np.ndarray) -> xr.Dataset:
    """``time`` set to ``middles``; how many values changed is kept as ``time_moved``."""
    values = ds[time].values
    moved = int(np.count_nonzero(values != middles))
    if moved == 0:
        return ds
    # Copies of the time values (XIOS's time_centered) move with them, so they still agree.
    copies = [
        name
        for name, c in ds.coords.items()
        if name != time and c.dims == (time,) and np.array_equal(c.values, values)
    ]
    out = ds.assign_coords({n: ds[n].copy(data=middles) for n in (time, *copies)})
    out.encoding = {**ds.encoding, "time_moved": moved}
    return out


TIME_STAMPS = ("start", "middle", "end")


def stamps_for(contract: Contract, time_stamps: str | None) -> str | None:
    """``time_stamps`` for opening the inputs, ``"instant"`` when the output is instantaneous
    (``time: point``): a point value's stamp is its time, not a period to place."""
    return "instant" if "point" in time_methods(contract.variable.cell_methods) else time_stamps


def _place_stamps(
    ds: xr.Dataset, time: str, name: str, stamps: str | None, output: str | None
) -> xr.Dataset:
    """Input without bounds: each time value moved to the middle of the period it stands for.

    A value on a period boundary (2000-02-01 00:00 for monthly data) is the start of one period
    or the end of the one before; the files can't say which, so ``stamps`` (the run file's
    ``input.time_stamps``) must. Values inside their period are left alone.
    """
    values = ds[time].values
    if values.size == 0:
        return ds
    frequency = input_frequency(values, output if output in _PERIODS else "yr")
    if frequency is None:
        return ds  # the gap check names it
    dates = _dates(values)
    edges = [period_start(t, frequency) == t for t in dates]
    if stamps in (None, "middle"):
        if any(edges):
            t = dates[edges.index(True)]
            if stamps is None:
                raise InputError(
                    f"input {name!r}: time {_stamp(t)} is on a {frequency} boundary and the files "
                    f"have no time bounds, so it can be the start of a period or the end of the "
                    f"one before; set input.time_stamps to start or end in the run file"
                )
            raise InputError(
                f"input {name!r}: input.time_stamps is 'middle', but time {_stamp(t)} is on a "
                f"{frequency} boundary"
            )
        return ds
    if not all(edges):
        t = dates[edges.index(False)]
        raise InputError(
            f"input {name!r}: input.time_stamps is {stamps!r}, but time {_stamp(t)} is not on a "
            f"{frequency} boundary"
        )
    # An end stamp belongs to the period just before it: step back a second to land inside.
    inside = values - (np.timedelta64(1, "s") if values.dtype.kind == "M" else timedelta(seconds=1))
    middles = midpoints(period_bounds(values if stamps == "start" else inside, frequency))
    return _move_time(ds, time, middles)


def _describe(values: np.ndarray) -> str:
    first, last = values[0], values[-1]
    if np.issubdtype(values.dtype, np.datetime64):
        first, last = (np.datetime_as_string(v, unit="D") for v in (first, last))
    return f"{values.size} values, {first} .. {last}"


def _differences(names: list[str], parts: list[xr.Dataset]) -> str:
    """'time_counter: tisr 24 values, 2000-01-16 .. 2001-12-16; tsr 36 values, ...'."""
    out = []
    dims = {str(d) for p in parts for d in p.dims if d in p.coords}
    for dim in sorted(dims):
        have = [(n, p[dim].values) for n, p in zip(names, parts, strict=True) if dim in p.coords]
        if any(not np.array_equal(have[0][1], v) for _, v in have[1:]):
            out.append(f"{dim}: " + "; ".join(f"{n} {_describe(v)}" for n, v in have))
    return " | ".join(out)


def merge_inputs(contract: Contract, parts: list[xr.Dataset]) -> xr.Dataset:
    """The named inputs as one dataset; inputs that don't line up exactly are refused."""
    try:
        # combine_attrs also applies to each variable's attributes: "drop" would lose units.
        merged = xr.merge(parts, join="exact", compat="override", combine_attrs="override")
    except ValueError as err:
        names = ", ".join(contract.inputs)
        detail = _differences(list(contract.inputs), parts) or str(err)
        raise InputError(f"inputs {names} don't share their coordinates: {detail}") from err
    merged.attrs = {}  # the model's global attributes don't describe the CMIP7 output
    merged.encoding["source_files"] = {
        spec.name: p.encoding["source_files"]
        for spec, p in zip(contract.inputs.values(), parts, strict=True)
    }
    merged.encoding["units_assumed"] = {
        k: v for p in parts for k, v in p.encoding.get("units_assumed", {}).items()
    }
    return merged


def open_inputs(
    contract: Contract,
    directory: str | Path,
    *,
    years: tuple[int, int] | None = None,
    units_table: str | None = None,
    time_stamps: str | None = None,
) -> xr.Dataset:
    """Open every named input of the contract, merged into one lazy dataset.

    ``units_table`` (``"module:name"``) fills in units the files lack.
    """
    units = load_units_table(units_table) if units_table else {}
    parts = [
        open_input(
            Path(directory),
            spec,
            years=years,
            units=units,
            units_source=units_table or "",
            period=contract.variable.frequency,
            time_stamps=stamps_for(contract, time_stamps),
        )
        for spec in contract.inputs.values()
    ]
    return merge_inputs(contract, parts)

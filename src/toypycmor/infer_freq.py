"""Infer the frequency of a time axis: robust to gaps, duplicates, cftime calendars and
timestamps that don't sit on a calendar anchor.

``xarray.infer_freq`` gives up on all four, which real model output has. The approach comes from
pycmor's ``core/infer_freq.py``: turn the timestamps into day numbers and look at the spacing.
One change: pycmor matches the *median* spacing to one class, so monthly data with March missing
(spacings 29 and 61 days, median 45) comes out as 6 weeks. Here every spacing must be close to a
whole multiple of the class's length (29 = 1 month, 61 = 2 months), which gives monthly with a
gap. Classes are tried coarsest first, since hours fit almost anything.
"""

from __future__ import annotations

from collections import namedtuple
from typing import Any

import numpy as np
import pandas as pd

FrequencyResult = namedtuple(
    "FrequencyResult",
    ["frequency", "delta_days", "step", "is_exact", "status"],
)

_DAYS_IN_CALENDAR_YEAR = {
    "standard": 365.25,
    "gregorian": 365.25,
    "noleap": 365.0,
    "360_day": 360.0,
}


def _base_freqs(calendar: str) -> dict[str, float]:
    days_per_year = _DAYS_IN_CALENDAR_YEAR.get(calendar, 365.25)
    return {
        "h": 1 / 24,
        "D": 1.0,
        "W": 7.0,
        "M": days_per_year / 12,
        "Q": days_per_year / 4,
        "Y": days_per_year,
    }


def _to_ordinal_days(times_values: np.ndarray) -> np.ndarray:
    """Timestamps (cftime, datetime64 or datetime) as day numbers; only differences are used."""
    first = times_values[0]
    if hasattr(first, "calendar"):
        # cftime: the whole difference from the series' own first timestamp, in its calendar
        # (there's no calendar-independent epoch). Not whole days plus each stamp's clock time:
        # from a first stamp at 06:00 that put the next 00:00 a quarter day *before* it.
        return np.array([(t - first).total_seconds() / 86400 for t in times_values])
    if hasattr(first, "toordinal"):
        return np.array(
            [t.toordinal() + t.hour / 24 + t.minute / 1440 + t.second / 86400 for t in times_values]
        )

    # datetime64, the usual case: nanoseconds since the epoch keep the differences exact.
    values_array = np.asarray(times_values)
    if np.issubdtype(values_array.dtype, np.datetime64):
        # NaT would become the smallest int64 and silently corrupt every delta.
        if np.isnat(values_array).any():
            raise ValueError("time values contain NaT; can't infer a frequency")
        return values_array.astype("datetime64[ns]").astype("int64") / 1e9 / 86400.0
    return np.array([_julian_date(t) for t in times_values])


def _julian_date(value: Any) -> float:
    timestamp = pd.Timestamp(value)
    if not isinstance(timestamp, pd.Timestamp):  # NaT
        raise ValueError("time values contain NaT; can't infer a frequency")
    return timestamp.to_julian_date()


# days; treats a duplicate timestamp as ~0, not "1x smallest unit"
_ZERO_DELTA_ATOL = 1e-6


def _match_all_deltas(
    deltas: np.ndarray,
    base_freqs: dict[str, float],
    tol: float,
    *,
    fallback_tol: float | None = None,
) -> tuple[str, int, np.ndarray] | None:
    """The coarsest class whose length, times a whole number, is close to every spacing.

    Returns the class, the smallest multiple (the normal step) and every spacing's multiple.
    Duplicate timestamps (zero spacing) are left out here and reported by the caller.
    ``fallback_tol`` is tried for the same class before going to a finer one: calendar months
    (28 to 31 days against 30.4) need it, or daily would always match first.
    """
    nonzero = deltas[deltas > _ZERO_DELTA_ATOL]
    if len(nonzero) == 0:
        return None
    for freq, base_days in sorted(base_freqs.items(), key=lambda kv: -kv[1]):
        multiples = np.round(nonzero / base_days)
        if np.any(multiples < 1):
            continue
        expected = multiples * base_days
        abs_error = np.abs(nonzero - expected)
        fits_tight = np.all(abs_error <= tol * expected)
        fits_loose = fallback_tol is not None and np.all(abs_error <= fallback_tol * expected)
        if fits_tight or fits_loose:
            step = int(multiples.min())
            return freq, step, multiples
    return None


def infer_frequency(
    times,
    *,
    tol: float = 0.05,
    strict: bool = False,
    calendar: str = "standard",
) -> FrequencyResult:
    """The frequency of ``times``, with a status.

    ``status`` is ``valid`` (regular), ``irregular`` (some spacing is several steps: a gap;
    ``missing_steps`` with ``strict=True``), ``duplicate_timestamps`` (always reported: a file
    read twice), ``no_match``, ``too_short`` (fewer than two timestamps) or ``invalid_input``.
    """
    times_values = np.asarray(times)
    if len(times_values) < 2:
        return FrequencyResult(None, None, None, False, "too_short")

    try:
        ordinals = _to_ordinal_days(times_values)
    except (AttributeError, TypeError, ValueError) as exc:
        return FrequencyResult(None, None, None, False, f"invalid_input: {exc}")

    deltas = np.diff(ordinals)
    median_delta = float(np.median(deltas))
    has_duplicates = bool(np.any(np.abs(deltas) <= _ZERO_DELTA_ATOL))

    base_freqs = _base_freqs(calendar)
    match = _match_all_deltas(deltas, base_freqs, tol, fallback_tol=0.5)
    if match is None:
        status = "duplicate_timestamps" if has_duplicates else "no_match"
        return FrequencyResult(None, median_delta, None, False, status)

    freq, step, multiples = match
    # Every spacing one step: regular. A larger multiple is a skipped timestamp, not jitter.
    is_exact = bool(np.all(multiples == multiples[0])) and not has_duplicates
    if has_duplicates:
        status = "duplicate_timestamps"
    else:
        status = "valid" if is_exact else "irregular"
        if strict and not is_exact:
            status = "missing_steps"

    freq_str = f"{step}{freq}" if step > 1 else freq
    return FrequencyResult(freq_str, median_delta, step, is_exact, status)

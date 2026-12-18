"""Calendar periods and midpoints, for numpy datetime64 and cftime values alike."""

from datetime import timedelta
from typing import Any

import numpy as np
import pandas as pd

PERIOD_FREQUENCIES = ("day", "mon", "yr")  # periods a step can set time bounds for
HOURS = {"1hr": 1, "3hr": 3, "6hr": 6}  # sub-daily periods, for checking input time axes


def period_start(t: Any, frequency: str) -> Any:
    zero = {"hour": 0, "minute": 0, "second": 0, "microsecond": 0}
    if frequency in HOURS:
        return t.replace(hour=t.hour - t.hour % HOURS[frequency], minute=0, second=0, microsecond=0)
    if frequency == "day":
        return t.replace(**zero)
    if frequency == "mon":
        return t.replace(day=1, **zero)
    if frequency == "yr":
        return t.replace(month=1, day=1, **zero)
    known = (*HOURS, *PERIOD_FREQUENCIES)
    raise ValueError(f"no calendar period for frequency {frequency!r}; known: {known}")


def next_period(start: Any, frequency: str) -> Any:
    if frequency in HOURS:
        return start + timedelta(hours=HOURS[frequency])
    if frequency == "day":
        # cftime and pandas both add a timedelta in their own calendar.
        return start + timedelta(days=1)
    if frequency == "mon":
        if start.month == 12:
            return start.replace(year=start.year + 1, month=1)
        return start.replace(month=start.month + 1)
    return start.replace(year=start.year + 1)


def period_bounds(values: np.ndarray, frequency: str) -> np.ndarray:
    """The calendar period around each time value: shape (n, 2), same kind of values.

    Monthly values anywhere in January 2000 get [2000-01-01, 2000-02-01]. cftime values keep
    their calendar (a 360_day February has 30 days).
    """
    if values.dtype.kind == "M":
        stamps = pd.DatetimeIndex(values)
        starts = [period_start(t, frequency) for t in stamps]
        ends = [next_period(s, frequency) for s in starts]
        return np.array([starts, ends], dtype="datetime64[ns]").T
    starts = [period_start(t, frequency) for t in values]
    ends = [next_period(s, frequency) for s in starts]
    return np.array([starts, ends], dtype=object).T


def midpoints(bounds: np.ndarray) -> np.ndarray:
    """Midpoint of each (start, end) row. datetime64 midpoints are exact to the nanosecond."""
    starts, ends = bounds[:, 0], bounds[:, 1]
    if starts.dtype.kind == "M":
        s = starts.astype("datetime64[ns]").astype("int64")
        e = ends.astype("datetime64[ns]").astype("int64")
        return (s + (e - s) // 2).astype("datetime64[ns]")
    return np.array([s + (e - s) / 2 for s, e in zip(starts, ends, strict=True)])


def durations_days(bounds: np.ndarray) -> np.ndarray:
    """Length of each (start, end) row in days."""
    starts, ends = bounds[:, 0], bounds[:, 1]
    if starts.dtype.kind == "M":
        return (ends - starts) / np.timedelta64(1, "D")
    return np.array([(e - s).total_seconds() / 86400 for s, e in zip(starts, ends, strict=True)])

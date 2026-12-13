"""Standalone calendar-aware temporal-frequency inference.

Deliberately dependency-free with respect to the rest of this package (no
`Contract`/`Predicate`/`Registry` import) - usable on its own to assess a
dataset's temporal quality, the same way `pycmor.core.infer_freq` is used
in practice, not only as part of a `Contract` (DESIGN.md §4 requirement 6).

Ported from real `esm-tools/pycmor` (`core/infer_freq.py`, PR #186, and its
companion blog post `blog/infer_frequency.md` on the `blog` branch), with
one deliberate fix. `xarray.infer_freq` (which in turn delegates to pandas)
fails on real climate data in three concrete ways:

1. Non-standard calendars - `cftime` objects (`360_day`, `noleap`, ...)
   aren't `datetime64` and can't be diffed the normal way. Note this
   module never *imports* `cftime` (it duck-types the objects it is
   handed, see `_to_ordinal_days`), which is why `cftime` is a test-only
   dependency of this project rather than a runtime one: a caller with
   non-standard-calendar data necessarily already has `cftime` installed,
   since xarray itself requires it to decode such a calendar in the first
   place.
2. Unanchored timestamps - a monthly mean stamped on the 6th or 16th of
   each month has ~30-day spacing but doesn't fall on a recognized anchor.
3. Missing steps or duplicates - a single missing month, or a duplicated
   timestamp from concatenating a file twice, is enough to make
   `xarray.infer_freq` give up and return `None`.

pycmor's fix: convert every timestamp to a comparable ordinal-day float,
take the *median* delta (robust to a handful of gaps/duplicates), and
match it against day/week/month/quarter/year step multiples.

**The fix ported here, that pycmor's own version doesn't have**: pycmor's
`_infer_frequency_core` matches a single aggregate statistic - the
*median* delta - against one frequency class. Verified this is a real,
still-live bug on both pycmor's `main` and `prep-release` branches:
pycmor's own PR #199 ("Fix frequency inference for monthly data with
missing months") documents `["2000-01-31", "2000-02-29", "2000-04-30"]`
(March missing) misclassifying as `"5W"` instead of `"M"`; the PR was
closed as "done in prep-release" rather than merged, but the bug
reproduces identically on both branches today.

The deeper problem isn't just pycmor's fixed class-iteration order (an
earlier draft of this port tried "search every class, keep the closest
match" and *that's still wrong* - verified below). With only two deltas
here (29 and 61 days - March is skipped entirely), their median is 45.0,
which is genuinely closer to 6 weeks (42 days, error 3) than to one month
(~30.4 days, error ~14.6). Matching one aggregate number to one class
can't recover "monthly with a gap" - it's mathematically ambiguous at
that point. The individual deltas aren't ambiguous, though: 29 ≈ 1×
month, 61 ≈ 2× month. `_match_all_deltas` below checks, coarsest class
first, whether *every* individual delta is close to *some* integer
multiple of that class's base length - which is what correctly resolves
this to `"M"` with a gap at the 2× step, flagged via the existing
`missing_steps` total-span check.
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
    """Convert cftime, `datetime64`, or plain `datetime` objects to
    comparable ordinal-day floats. Ported from pycmor's
    `_convert_times_to_ordinals`/`_convert_cftime_to_ordinals` - the part
    that actually matters is the cftime branch, since those objects have
    no shared epoch across calendars and can't be diffed as `datetime64`.
    """
    first = times_values[0]
    if hasattr(first, "calendar"):
        # cftime: difference from the series' own first timestamp, since
        # there's no calendar-independent epoch to convert to directly.
        return np.array(
            [
                (t - first).days + (t.hour / 24 + t.minute / 1440 + t.second / 86400)
                for t in times_values
            ]
        )
    if hasattr(first, "toordinal"):
        return np.array(
            [t.toordinal() + t.hour / 24 + t.minute / 1440 + t.second / 86400 for t in times_values]
        )

    # numpy datetime64 - the common case for xarray/pandas time coordinates.
    # Found via an external doc-writing review (agy): the original fallback
    # here was a per-element `pd.Timestamp(t).to_julian_date()` loop, which
    # is what datetime64 data actually falls through to (datetime64 scalars
    # have neither `.calendar` nor `.toordinal`) - so the "rare fallback"
    # was really the common path. Vectorized here instead: only the
    # *deltas* between ordinals are ever used downstream, and integer
    # nanoseconds-since-epoch preserves those deltas exactly, without an
    # arbitrary epoch mattering. Verified this produces identical
    # `np.diff(...)` results to the old per-element approach before
    # replacing it. Non-datetime64 input (e.g. plain numbers/strings)
    # keeps the original per-element `pd.Timestamp` path as a safety net.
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
    """Coarsest-class-first, check whether *every* individual (nonzero)
    delta is close to *some* integer multiple of that class's base
    length - see the module docstring for why this, and not matching one
    aggregate statistic (e.g. the median delta) to one class, is what
    correctly handles a gap. Coarsest-first matters: a class small enough
    relative to the deltas would trivially "fit" everything via rounding
    (e.g. hours explain almost any span), so the search must prefer the
    most natural (largest) unit that still explains all the spacing, not
    the smallest technically-compatible one.

    Duplicate timestamps (~zero delta) are excluded from the fit check -
    they're a different data-quality problem than a gap, and requiring a
    "0x" multiple to fit would make every class fail to match at all.

    `fallback_tol`, if given, is retried for *the same class* before
    moving on to the next (finer) one. This must happen per-class, not as
    a second, entirely separate top-level pass over every class (which is
    what an earlier version of this function's caller did, and which was
    a real bug: a fine-enough class like `"D"` always matches trivially
    for day-aligned timestamps at *any* tolerance, so a separate looser
    pass over all classes never got a chance to run - it was always
    preempted by `"D"` succeeding first, at the tight tolerance, before
    the coarser classes were ever given the looser one. Real calendar
    months (28-31 days against a ~30.4-day nominal figure, an 8%
    deviation for a non-leap February) need exactly this: `"M"` must be
    allowed a second, looser attempt *before* the search ever reaches
    `"W"` or `"D"`. See `tests/test_infer_freq.py`'s
    `test_infers_regular_monthly_data_across_a_non_leap_february` for the
    concrete repro this fixes.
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
    """Infer the observed frequency of a time coordinate, robust to gaps,
    duplicates, non-standard calendars, and unanchored timestamps.

    A frequency class matches only if *every* individual (nonzero) delta
    (not just a single aggregate statistic) is close to some integer
    multiple of that class's base length (see `_match_all_deltas`) -
    `step` is the smallest such multiple, i.e. the normal cadence.
    `strict=True` flips `status` from `"valid"` to `"missing_steps"` when
    the multiples aren't all equal - some delta spans more than one step
    of the matched, cleanly-fitting base unit, i.e. a timestamp was
    skipped - rather than reporting a superficially-plausible frequency
    for gappy data as if it were clean.

    A duplicate timestamp (~zero delta) always sets `status` to
    `"duplicate_timestamps"` and `is_exact` to `False`, regardless of
    `strict` - found via an external doc-writing review (`agy`): an
    earlier version filtered near-zero deltas out of the matching step
    (so a genuinely-clean run of duplicated timestamps didn't wrongly
    break frequency matching) but never flagged that it had done so,
    letting `["2000-01-01","2000-01-01","2000-02-01","2000-03-01"]`
    report `status="valid", is_exact=True` - silently accepting exactly
    the kind of file-concatenation artifact this module's own motivating
    example (duplicated timestamps from combining a file twice) exists to
    catch. Unlike `missing_steps` (only surfaced under `strict=True`,
    since a gap can be an expected feature of the data), a duplicate
    timestamp is never a legitimate outcome, so this isn't gated the same
    way.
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
    # All per-delta multiples equal -> every gap is exactly one base step,
    # i.e. genuinely regular. Any larger multiple present means a delta
    # spans more than one step of the same, cleanly-matched base unit -
    # that *is* a gap (a skipped timestamp), not mere jitter (jitter within
    # `tol` already collapses to the same multiple during matching).
    is_exact = bool(np.all(multiples == multiples[0])) and not has_duplicates
    if has_duplicates:
        status = "duplicate_timestamps"
    else:
        status = "valid" if is_exact else "irregular"
        if strict and not is_exact:
            status = "missing_steps"

    freq_str = f"{step}{freq}" if step > 1 else freq
    return FrequencyResult(freq_str, median_delta, step, is_exact, status)


def is_resolution_fine_enough(
    times,
    target_approx_interval: float,
    *,
    tolerance: float = 0.01,
    calendar: str = "standard",
) -> dict:
    """Is `times`'s actual temporal resolution fine enough (equal to or
    finer than `target_approx_interval` days) to be validly averaged into
    that target frequency - the "safeguard step prior to doing mean" this
    is ported for. Ported from pycmor's `is_resolution_fine_enough`
    (`core/infer_freq.py`), minus its console-logging (this prototype's
    own verbose output is `execution.py`'s `rich` table, not baked into
    the inference utility itself).

    `tolerance` is a tight absolute day-count tolerance, matching pycmor's
    own default (`0.01`) - correct for this function's real intended use
    (comparing genuinely *raw*, high-frequency source data against a
    resampling target) but *not* what `semantics._temporal_resolution_valid`
    uses: that predicate checks an already-reduced time axis (this
    prototype has no resampling step - `set_time_bounds` assumes its input
    is already at the target cadence) against the same target, where a
    tight day-count tolerance would reject perfectly normal data purely
    from calendar-month variation (28-31 days around a ~30-day nominal
    figure). See that predicate's docstring for the more lenient,
    relative-tolerance comparison it uses instead.
    """
    result = infer_frequency(times, strict=True, calendar=calendar)

    if result.delta_days is None:
        return {
            "inferred_interval": None,
            "comparison_status": result.status,
            "is_valid_for_resampling": False,
        }

    if not result.is_exact or result.status in ("irregular", "missing_steps"):
        comparison_status = result.status
        is_valid = False
    elif result.delta_days < target_approx_interval - tolerance:
        comparison_status, is_valid = "finer", True
    elif abs(result.delta_days - target_approx_interval) <= tolerance:
        comparison_status, is_valid = "equal", True
    else:
        comparison_status, is_valid = "coarser", False

    return {
        "inferred_interval": result.delta_days,
        "comparison_status": comparison_status,
        "is_valid_for_resampling": is_valid,
        "status": result.status,
    }

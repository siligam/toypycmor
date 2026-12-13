"""Standalone tests for `toypycmor.infer_freq` (see infer_freq.py's module
docstring, DESIGN.md §4 requirement 6) - no `Contract`/`Predicate`
dependency, so these don't belong under `tests/test_semantics.py` etc.

Previously untested despite real, previously-buggy logic (see the module
docstring's account of pycmor's still-live PR #199 bug, and this file's
own regression tests for the false starts that came up while fixing it) -
everything here was only ever verified via ad hoc scripts during
development. Written after the fact to lock all of that down permanently.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from toypycmor.infer_freq import (
    _to_ordinal_days,
    infer_frequency,
    is_resolution_fine_enough,
)


def test_infers_regular_monthly_data():
    times = pd.to_datetime(["2000-01-31", "2000-02-29", "2000-03-31"])
    result = infer_frequency(times, strict=True)
    assert result.frequency == "M"
    assert result.status == "valid"
    assert result.is_exact


def test_infers_regular_daily_data():
    times = pd.date_range("2000-01-01", periods=10, freq="D")
    result = infer_frequency(times, strict=True)
    assert result.frequency == "D"
    assert result.status == "valid"


def test_handles_a_missing_month_correctly():
    """The core fix this module exists for: pycmor's real PR #199 case.
    Median delta (45 days, since March is skipped) is genuinely closer to
    6 weeks than to one month - matching the aggregate delta to one class
    can't recover this; checking every individual delta against candidate
    base frequencies can (29≈1×month, 61≈2×month). Verified this exact
    case against real esm-tools/pycmor's main and prep-release branches:
    both still report '5W' today, despite PR #199 claiming a fix."""
    times = pd.to_datetime(["2000-01-31", "2000-02-29", "2000-04-30"])
    result = infer_frequency(times, strict=True)
    assert result.frequency == "M"
    assert result.status == "missing_steps"


def test_infers_regular_monthly_data_across_a_non_leap_february():
    """A real, previously-undiscovered bug found while building
    PARALLEL_WRITE_DESIGN.md: any real calendar-month series spanning a
    non-leap February (a 28-day month, an 8% deviation from the ~30.4-day
    nominal month) was misclassified. Root cause: `_match_all_deltas`'s
    coarsest-first loop stops at the first class that fits ALL deltas: at
    the default tol=0.05, `"M"` fails (28 vs ~30.4 exceeds 5%), so the
    loop falls through past `"W"` all the way to `"D"`, which always
    matches trivially for day-aligned timestamps regardless of tolerance
    - so `infer_frequency`'s intended `tol=0.5` retry
    (`_match_all_deltas(..., tol) or _match_all_deltas(..., tol=0.5)`)
    never actually runs, because the first attempt already "succeeds" via
    `"D"` before the `or`'s second branch is ever evaluated. 15 months
    starting 2000-01-01 is the minimal real repro: it's the first span
    that reaches a non-leap Feb->Mar transition (Feb 2001)."""
    times = pd.date_range("2000-01-01", periods=15, freq="MS")
    result = infer_frequency(times, strict=True)
    assert result.frequency == "M"
    assert result.status == "valid"
    assert result.is_exact


def test_handles_unanchored_timestamps():
    """Monthly means stamped on the 6th rather than a recognized anchor -
    one of the three concrete ways xarray.infer_freq fails on real
    climate data (see module docstring)."""
    times = pd.date_range("2000-01-01", periods=4, freq="MS") + pd.Timedelta(days=5)
    result = infer_frequency(times, strict=True)
    assert result.frequency == "M"
    assert result.status == "valid"


def test_handles_a_360_day_calendar():
    """Non-standard calendars - the other concrete failure mode
    xarray.infer_freq can't handle at all (cftime isn't datetime64)."""
    cftime = pytest.importorskip("cftime")
    times = [cftime.Datetime360Day(2000, m, 16) for m in range(1, 5)]
    result = infer_frequency(times, calendar="360_day", strict=True)
    assert result.frequency == "M"
    assert result.status == "valid"


def test_detects_a_gap_in_daily_data():
    times = pd.to_datetime(["2000-01-01", "2000-01-02", "2000-01-03", "2000-01-07", "2000-01-08"])
    result = infer_frequency(times, strict=True)
    assert result.frequency == "D"
    assert result.status == "missing_steps"


def test_missing_steps_only_flagged_under_strict():
    times = pd.to_datetime(["2000-01-31", "2000-02-29", "2000-04-30"])
    result = infer_frequency(times, strict=False)
    assert result.status == "irregular"  # not "missing_steps" without strict=True


def test_too_short_for_fewer_than_two_points():
    assert infer_frequency([pd.Timestamp("2000-01-01")]).status == "too_short"


def test_no_match_for_genuinely_unmatched_spacing():
    """Zero delta is excluded from matching (see duplicate-timestamp
    handling below) but a single, isolated non-duplicate point pair with
    no matching class at all should still report no_match."""
    result = infer_frequency([0.0, 1e9], calendar="standard")
    assert result.status in ("no_match", "irregular")  # never silently "valid"


def test_duplicate_timestamps_are_flagged_not_silently_valid():
    """Regression test for a real gap found via an external doc-writing
    review (agy): duplicate timestamps (~zero delta, e.g. from
    concatenating a file twice - one of the three things this module's
    own docstring says it exists to catch) were filtered out of the
    matching step but never flagged as a problem, so this case used to
    report status='valid', is_exact=True."""
    times = pd.to_datetime(["2000-01-01", "2000-01-01", "2000-02-01", "2000-03-01"])
    result = infer_frequency(times, strict=True)
    assert result.status == "duplicate_timestamps"
    assert result.is_exact is False


def test_duplicate_timestamps_flagged_regardless_of_strict():
    """Unlike missing_steps, duplicates are never a legitimate outcome -
    not gated behind strict=True."""
    times = pd.to_datetime(["2000-01-01", "2000-01-01", "2000-02-01", "2000-03-01"])
    result = infer_frequency(times, strict=False)
    assert result.status == "duplicate_timestamps"


def test_clean_data_unaffected_by_duplicate_detection():
    times = pd.date_range("2000-01-01", periods=3, freq="MS")
    result = infer_frequency(times, strict=True)
    assert result.status == "valid"


def test_to_ordinal_days_vectorized_path_matches_elementwise_deltas():
    """Regression test for the vectorized datetime64 conversion (found to
    be the *common* path, not a rare fallback, via the same external
    review): confirms the fast path produces identical deltas to the
    original per-element pd.Timestamp(...).to_julian_date() approach."""
    times = pd.date_range("2000-01-01", periods=6, freq="MS").values
    ordinals = _to_ordinal_days(times)
    expected_deltas = np.diff(
        np.array([pd.Timestamp(t).to_julian_date() for t in times])  # ty: ignore[missing-union-attribute]
    )
    np.testing.assert_allclose(np.diff(ordinals), expected_deltas)


def test_is_resolution_fine_enough_equal():
    times = pd.date_range("2000-01-01", periods=3, freq="MS")
    result = is_resolution_fine_enough(times, target_approx_interval=30.4375, tolerance=2.0)
    assert result["is_valid_for_resampling"]
    assert result["comparison_status"] == "equal"


def test_is_resolution_fine_enough_invalid_for_gappy_data():
    times = pd.to_datetime(["2000-01-31", "2000-02-29", "2000-04-30"])
    result = is_resolution_fine_enough(times, target_approx_interval=30.4375)
    assert not result["is_valid_for_resampling"]
    assert result["status"] == "missing_steps"


def test_nat_is_refused_not_turned_into_a_huge_delta():
    times = np.array(["2000-01-01", "NaT", "2000-03-01"], dtype="datetime64[ns]")
    with pytest.raises(ValueError, match="NaT"):
        _to_ordinal_days(times)

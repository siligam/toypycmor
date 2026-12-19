"""Chunk hints: read from the lazy graph, worked back from the output; never computes."""

import dask
import dask.array as da
import pytest
import xarray as xr
from test_steps import inputs, pipeline

from toypycmor import memory
from toypycmor.memory import chunk_hints
from toypycmor.run import run

MONTH = 8 * 16 * 4  # one time step of the 8 x 16 float32 test grid, in bytes
YEAR = 12 * MONTH


def lazy(ds, **chunks):
    return ds.chunk(chunks)


def never_compute(*args, **kwargs):
    raise AssertionError("the hints computed something")


@pytest.mark.usefixtures("awiesm3_steps")
def test_one_input_chunk_per_output_chunk(make_xios):
    raw = lazy(inputs("tas", make_xios), time_counter=12)
    out = run(pipeline("tas"), raw).dataset
    with dask.config.set(scheduler=never_compute):
        found = chunk_hints(raw, out, "tas")
    assert found is not None
    assert (found.output_chunks, found.inputs_per_chunk, found.fan_out) == (2, 1, 1)
    assert found.warnings == ()
    assert str(found) == (
        "chunks: each of 2 output chunks (up to 6.00 kiB) needs 1 input chunk (6.00 kiB); "
        "input chunks up to 6.00 kiB"
    )


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_combination_needs_a_chunk_of_each_input(make_xios):
    raw = lazy(inputs("rsut", make_xios), time_counter=12)
    found = chunk_hints(raw, run(pipeline("rsut"), raw).dataset, "rsut")
    assert found is not None
    assert (found.inputs_per_chunk, found.input_bytes_per_chunk) == (2, 2 * YEAR)
    assert found.warnings == ()


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_month_across_two_input_chunks(make_xios):
    # 366 days in two chunks of 183: July starts in the first and ends in the second.
    raw = lazy(inputs("tas_from_daily", make_xios), time_counter=183)
    found = chunk_hints(raw, run(pipeline("tas_from_daily"), raw).dataset, "tas")
    assert found is not None
    assert (found.output_chunks, found.inputs_per_chunk) == (12, 2)
    assert found.input_bytes_per_chunk == 2 * 183 * MONTH


def test_an_anomaly_needs_every_input_chunk_at_once(make_xios):
    """The classic Dask trap: every output chunk depends on the mean over all of time."""
    raw = lazy(make_xios({"tas": "K"}), time_counter=6)
    anomaly = raw.assign(tas=raw["tas"] - raw["tas"].mean("time_counter"))
    found = chunk_hints(raw, anomaly, "tas")
    assert found is not None and found.needs_all_input
    assert "needs all 4 input chunks" in str(found)
    assert found.warnings == (
        "every output chunk needs all 4 input chunks it depends on: Dask holds all of the "
        "input (12.00 kiB) at once",
    )


def test_an_anomaly_of_one_of_two_inputs(make_xios):
    """Regression (tutorial notebook): with tisr and tsr open, an anomaly of tisr needs both of
    its chunks but none of tsr's; that is all of its input, not fan-out."""
    raw = lazy(make_xios({"tisr": "J m-2", "tsr": "J m-2"}), time_counter=12)
    anomaly = raw.assign(tisr=raw["tisr"] - raw["tisr"].mean("time_counter"))
    found = chunk_hints(raw, anomaly, "tisr")
    assert found is not None
    assert (found.input_chunks, found.needed_input_chunks, found.inputs_per_chunk) == (4, 2, 2)
    assert found.needs_all_input and len(found.warnings) == 1
    assert found.warnings[0].startswith("every output chunk needs all 2 input chunks it depends on")


def test_one_chunk_for_all_of_time(make_xios, monkeypatch):
    raw = lazy(make_xios({"tas": "K"}), time_counter=6)
    found = chunk_hints(raw, raw.chunk({"time_counter": -1}), "tas")
    assert found is not None
    assert (found.output_chunks, found.inputs_per_chunk) == (1, 4)
    # 12 kiB in one chunk is how write stores a small output: no warning.
    assert found.small_single_chunk and found.warnings == ()
    monkeypatch.setattr(memory, "MIN_CHUNK_BYTES", 1024)  # as if 12 kiB were large
    assert found.warnings[0].startswith("every output chunk needs all 4 input chunks")


def test_an_output_a_step_computed(make_xios):
    raw = lazy(make_xios({"tas": "K"}), time_counter=6)
    found = chunk_hints(raw, raw.compute(), "tas")
    assert found is not None and found.computed
    assert str(found) == "chunks: the output (12.00 kiB) is in memory"
    assert found.warnings == (
        "the output is not lazy: a step computed it, so all of it (12.00 kiB) is in memory",
    )


def test_inputs_in_memory_stay_resident(make_xios):
    raw = make_xios({"tas": "K"})  # numpy, not Dask
    found = chunk_hints(raw, raw.assign(tas=raw["tas"].chunk({"time_counter": 12})), "tas")
    assert found is not None
    assert found.resident_bytes == 24 * MONTH
    assert found.warnings == ("12.00 kiB of input is not lazy and stays in memory for the run",)


def test_large_input_chunks():
    # 1.6 GB in one chunk, lazy: nothing is allocated.
    big = xr.Dataset(
        {"tas": (("time", "lat", "lon"), da.zeros((1, 20000, 20000), dtype="float32", chunks=-1))}
    )
    found = chunk_hints(big, big, "tas")
    assert found is not None
    assert found.warnings == (
        "input chunks up to 1.49 GiB, above Dask's guidance of 1 GB per chunk",
    )


def test_no_output_variable(make_xios):
    raw = make_xios({"tas": "K"})
    assert chunk_hints(raw, raw, "rsut") is None


@pytest.mark.usefixtures("awiesm3_steps")
def test_fan_out_is_a_warning(make_xios):
    # Half-year chunks of daily input, as coarse chunks give: each half feeds six months, which
    # workers of a cluster may each copy (Levante: 29 to 60 GB copied with yearly chunks).
    raw = lazy(inputs("tas_from_daily", make_xios), time_counter=(182, 184))  # Jan-Jun, Jul-Dec
    found = chunk_hints(raw, run(pipeline("tas_from_daily"), raw).dataset, "tas")
    assert found is not None
    assert (found.fan_out, found.inputs_per_chunk) == (6, 1)
    assert found.warnings == (
        "one input chunk feeds up to 6 output chunks: on a distributed cluster several "
        "workers may each copy it",
    )

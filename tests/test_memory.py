"""Memory estimate: an upper bound read from the lazy graph, worked back from the output; never
computes. A running task counts its input chunks 4 times (TASK_FACTOR)."""

import dask
import pytest
from test_steps import inputs, pipeline

from toypycmor.memory import TASK_FACTOR, estimate
from toypycmor.run import run

MONTH = 8 * 16 * 4  # one time step of the 8 x 16 float32 test grid, in bytes
YEAR = 12 * MONTH


def lazy(ds, **chunks):
    return ds.chunk(chunks)


def never_compute(*args, **kwargs):
    raise AssertionError("the estimate computed something")


@pytest.mark.usefixtures("awiesm3_steps")
def test_one_input_chunk_per_output_chunk(make_xios):
    raw = lazy(inputs("tas", make_xios), time_counter=12)
    out = run(pipeline("tas"), raw).dataset
    with dask.config.set(scheduler=never_compute):
        found = estimate(raw, out, "tas", threads=1)
    assert found is not None
    assert (found.output_chunks, found.inputs_per_chunk) == (2, 1)
    assert TASK_FACTOR == 4
    assert found.peak_bytes == 4 * YEAR + YEAR  # the input chunk, 4 times, and the output chunk
    assert str(found) == (
        "memory: up to 30.00 kiB at peak with 1 thread; each of 2 output chunks "
        "(up to 6.00 kiB) needs 1 input chunk (6.00 kiB), counted 4 times for reading, "
        "decoding and computing"
    )


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_combination_needs_a_chunk_of_each_input(make_xios):
    raw = lazy(inputs("rsut", make_xios), time_counter=12)
    found = estimate(raw, run(pipeline("rsut"), raw).dataset, "rsut", threads=1)
    assert found is not None
    assert found.inputs_per_chunk == 2
    assert found.peak_bytes == 4 * 2 * YEAR + YEAR


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_month_across_two_input_chunks(make_xios):
    # 366 days in two chunks of 183: July starts in the first and ends in the second.
    raw = lazy(inputs("tas_from_daily", make_xios), time_counter=183)
    found = estimate(raw, run(pipeline("tas_from_daily"), raw).dataset, "tas", threads=1)
    assert found is not None
    assert found.output_chunks == 12
    assert found.inputs_per_chunk == 2
    assert found.peak_bytes == 4 * 2 * 183 * MONTH + MONTH


@pytest.mark.usefixtures("awiesm3_steps")
def test_threads_multiply_up_to_the_number_of_output_chunks(make_xios):
    raw = lazy(inputs("tas", make_xios), time_counter=6)  # 4 output chunks
    out = run(pipeline("tas"), raw).dataset
    one = estimate(raw, out, "tas", threads=1)
    two, many = estimate(raw, out, "tas", threads=2), estimate(raw, out, "tas", threads=64)
    assert one is not None and two is not None and many is not None
    assert two.peak_bytes == 2 * one.peak_bytes
    assert many.peak_bytes == 4 * one.peak_bytes


def test_an_anomaly_needs_every_input_chunk_at_once(make_xios):
    """The classic Dask trap: every output chunk depends on the mean over all of time."""
    raw = lazy(make_xios({"tas": "K"}), time_counter=6)
    anomaly = raw.assign(tas=raw["tas"] - raw["tas"].mean("time_counter"))
    found = estimate(raw, anomaly, "tas", threads=1)
    assert found is not None
    assert found.inputs_per_chunk == found.input_chunks == 4
    assert "needs all 4 input chunks" in str(found)


def test_one_chunk_for_all_of_time(make_xios):
    raw = lazy(make_xios({"tas": "K"}), time_counter=6)
    found = estimate(raw, raw.chunk({"time_counter": -1}), "tas", threads=8)
    assert found is not None
    assert (found.output_chunks, found.inputs_per_chunk) == (1, 4)
    assert found.peak_bytes == 4 * 24 * MONTH + 24 * MONTH  # one thread can work on the one chunk


def test_an_output_a_step_computed(make_xios):
    raw = lazy(make_xios({"tas": "K"}), time_counter=6)
    found = estimate(raw, raw.compute(), "tas")
    assert found is not None and found.computed
    assert found.peak_bytes == 24 * MONTH
    assert "is not lazy: a step computed it, so all of it is in memory" in str(found)


def test_inputs_in_memory_stay_resident(make_xios):
    raw = make_xios({"tas": "K"})  # numpy, not Dask
    found = estimate(raw, raw.assign(tas=raw["tas"].chunk({"time_counter": 12})), "tas", threads=1)
    assert found is not None
    assert found.resident_bytes == 24 * MONTH
    assert "plus 12.00 kiB of input already in memory" in str(found)


def test_over_the_budget(make_xios):
    raw = lazy(make_xios({"tas": "K"}), time_counter=12)
    found = estimate(raw, raw, "tas", threads=1, budget_bytes=1000)
    assert found is not None and found.over_budget
    assert str(found).endswith("; over the memory budget of 0.98 kiB")
    roomy = estimate(raw, raw, "tas", threads=1, budget_bytes=10**6)
    assert roomy is not None and not roomy.over_budget


def test_no_output_variable(make_xios):
    raw = make_xios({"tas": "K"})
    assert estimate(raw, raw, "rsut") is None


@pytest.mark.usefixtures("awiesm3_steps")
def test_months_from_one_yearly_chunk_share_it(make_xios):
    # A leap year of daily data in two chunks of 183 days, 12 monthly output chunks: 8 threads
    # hold the two halves once, not two halves per thread.
    raw = lazy(inputs("tas_from_daily", make_xios), time_counter=183)
    found = estimate(raw, run(pipeline("tas_from_daily"), raw).dataset, "tas", threads=8)
    assert found is not None
    assert found.peak_bytes == 4 * 366 * MONTH + 8 * MONTH  # all input, and 8 monthly chunks


@pytest.mark.usefixtures("awiesm3_steps")
def test_fan_out_is_named_and_each_task_counts_its_inputs(make_xios):
    # Half-year chunks of daily input, as coarse chunks give: each half feeds six months, which
    # workers of a cluster may each copy. The bound counts every task's inputs anyway, so it
    # needs no extra term (Levante: 11.3 GiB bound per worker, 3.9 GiB measured).
    raw = lazy(inputs("tas_from_daily", make_xios), time_counter=(182, 184))  # Jan-Jun, Jul-Dec
    out = run(pipeline("tas_from_daily"), raw).dataset
    one_process = estimate(raw, out, "tas", threads=1)
    cluster = estimate(raw, out, "tas", threads=1, workers=4)
    assert one_process is not None and cluster is not None
    assert (cluster.fan_out, cluster.inputs_per_chunk) == (6, 1)
    assert one_process.peak_bytes == cluster.peak_bytes == 4 * 184 * MONTH + MONTH
    assert "which several workers of a distributed cluster may each copy" in str(one_process)
    assert "per worker (4 workers, 1 thread each)" in str(cluster)


def test_the_estimate_follows_an_active_distributed_client(make_xios):
    distributed = pytest.importorskip("distributed")
    raw = lazy(make_xios({"tas": "K"}), time_counter=6)
    with distributed.Client(
        n_workers=2, threads_per_worker=3, processes=False, dashboard_address=None
    ):
        found = estimate(raw, raw, "tas")
        own = estimate(raw, raw, "tas", budget_bytes=10**12)
    assert found is not None and (found.workers, found.threads) == (2, 3)
    # The workers' memory limit is the budget, an idle worker's memory the reserved part.
    assert found.budget_source == "worker memory limit" and found.budget_bytes
    assert found.reserved_bytes > 0 and "for the worker itself" in str(found)
    assert own is not None and own.budget_source == "memory budget"
    alone = estimate(raw, raw, "tas")
    assert alone is not None and alone.workers is None

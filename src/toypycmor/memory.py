"""Memory estimate: what a rule needs at its peak, read from the lazy graph before computing.

Worked out backwards from the output, as the write will compute it: chunk by chunk, up to
``threads`` chunks at once. For each chunk of the output variable, the Dask graph is followed back
to the input chunks it is computed from. Output chunks that need the same input chunks share
them (twelve months from one yearly file load that file once), so the peak is:

- input: ``threads`` (at most one per distinct set of needed input chunks) times the largest such
  set, but never more than all the input the output depends on;
- output: ``threads`` (at most one per output chunk) times the largest output chunk;
- plus inputs that are already in memory (not Dask-backed: they stay resident for the run).

An output that isn't Dask-backed was computed by a step: all of it is in memory.

On a distributed cluster the estimate is per worker, with the threads of one worker. Sharing an
input chunk then only works within a worker: when one input chunk feeds several output chunks
("fan-out"), the scheduler may put those on different workers, and each copies the chunk. Measured
with yearly input chunks and monthly outputs, every worker ended up holding every year. So with
fan-out the per-worker estimate counts all the input the output depends on. The input edge
avoids fan-out for the common case by chunking finer-than-output input by output period.

Nothing declares how a step touches the data; the graph shows it. An elementwise step keeps one
input chunk per output chunk. A step that rechunks along time, or subtracts the time mean, makes
every output chunk depend on every input chunk, and Dask then holds them all at once.

An upper bound in one way: a pure reduction (sum, mean) releases its input chunks as it goes, so
it needs less than the input chunks it depends on. A lower bound in another: Dask, NumPy and
the file library need some memory of their own (about 20 MB measured in the first iteration).
Good enough to say "this won't fit"; not a prediction of exact numbers.
"""

from collections import Counter
from dataclasses import dataclass

import numpy as np
import xarray as xr
from dask.core import get_dependencies
from dask.system import CPU_COUNT
from dask.typing import Key
from dask.utils import format_bytes


@dataclass(frozen=True)
class MemoryEstimate:
    threads: int
    peak_bytes: int
    """Input chunks in use, output chunks in use, and the resident inputs (module docstring)."""
    output_chunks: int
    output_chunk_bytes: int
    """The largest output chunk."""
    input_chunks: int
    """Input chunks in all, over every Dask-backed input variable."""
    input_chunk_bytes: int
    """The largest input chunk."""
    inputs_per_chunk: int
    """Input chunks the worst output chunk is computed from."""
    input_bytes_per_chunk: int
    """Their size together."""
    resident_bytes: int = 0
    """Inputs that are not Dask-backed: already in memory."""
    budget_bytes: int | None = None
    computed: bool = False
    """The output isn't lazy any more: a step computed it, and all of it is in memory."""
    workers: int | None = None
    """Distributed workers; the estimate is then per worker. ``None``: one process."""
    fan_out: int = 1
    """The most output chunks that need one input chunk."""

    @property
    def over_budget(self) -> bool:
        return self.budget_bytes is not None and self.peak_bytes > self.budget_bytes

    def __str__(self) -> str:
        if self.computed:
            text = (
                f"memory: about {format_bytes(self.peak_bytes)} at peak; the output "
                f"({format_bytes(self.output_chunk_bytes)}) is not lazy: a step computed it, "
                "so all of it is in memory"
            )
            return text + self._budget_text()
        if self.inputs_per_chunk == self.input_chunks and self.input_chunks > 1:
            needs = f"all {self.input_chunks} input chunks"
        else:
            needs = f"{self.inputs_per_chunk} input chunk{'s' * (self.inputs_per_chunk != 1)}"
        threads = f"{self.threads} thread{'s' * (self.threads != 1)}"
        where = (
            f"per worker ({self.workers} workers, {threads} each)"
            if self.workers
            else f"with {threads}"
        )
        text = (
            f"memory: about {format_bytes(self.peak_bytes)} at peak {where}; each of "
            f"{self.output_chunks} output chunks (up to {format_bytes(self.output_chunk_bytes)}) "
            f"needs {needs} ({format_bytes(self.input_bytes_per_chunk)})"
        )
        if self.resident_bytes:
            text += f", plus {format_bytes(self.resident_bytes)} of input already in memory"
        if self.fan_out > 1 and self.inputs_per_chunk < self.input_chunks:
            text += f"; one input chunk feeds up to {self.fan_out} output chunks, " + (
                "counted as every worker copying all it needs"
                if self.workers
                else "which a distributed cluster may copy to several workers"
            )
        return text + self._budget_text()

    def _budget_text(self) -> str:
        if not self.over_budget:
            return ""
        assert self.budget_bytes is not None
        return f"; over the memory budget of {format_bytes(self.budget_bytes)}"


def default_threads() -> int:
    """What Dask's threaded scheduler uses: ``num_workers`` from its config, else the CPU count."""
    import dask

    return int(dask.config.get("num_workers", None) or CPU_COUNT)


def current_cluster() -> tuple[int, int] | None:
    """(workers, threads of the largest worker) of the active distributed client, if any."""
    try:
        from distributed import get_client
    except ImportError:
        return None
    try:
        client = get_client()
    except ValueError:  # no client
        return None
    threads = client.nthreads()
    return (len(threads), max(threads.values())) if threads else None


def _chunk_bytes(shape: tuple[int, ...], itemsize: int) -> int:
    return int(np.prod(shape, dtype="int64")) * itemsize


def _chunk_keys(array) -> dict[Key, int]:
    """Every chunk key of a Dask array, with its size in bytes."""
    itemsize = array.dtype.itemsize
    sizes = {}
    for index in np.ndindex(*array.numblocks):
        shape = tuple(array.chunks[d][i] for d, i in enumerate(index))
        sizes[(array.name, *index)] = _chunk_bytes(shape, itemsize)
    return sizes


def estimate(
    inputs: xr.Dataset,
    result: xr.Dataset,
    name: str,
    *,
    threads: int | None = None,
    workers: int | None = None,
    budget_bytes: int | None = None,
) -> MemoryEstimate | None:
    """The estimate for writing ``result[name]``, computed from ``inputs``; ``None`` without it.

    ``inputs`` is the dataset the steps started from, ``result`` what they returned. Only the
    graph and the chunk shapes are read. ``workers`` makes it per worker, with ``threads`` per
    worker. Without either, an active distributed client sets both, else Dask's thread count.
    """
    if threads is None and workers is None and (cluster := current_cluster()) is not None:
        workers, threads = cluster
    threads = threads or default_threads()
    if name not in result:
        return None
    input_sizes: dict[Key, int] = {}
    resident = 0
    for var in inputs.data_vars.values():
        if var.chunks is None:
            resident += var.nbytes
        else:
            input_sizes.update(_chunk_keys(var.data))

    if result[name].chunks is None:
        size = result[name].nbytes
        return MemoryEstimate(
            threads=threads,
            peak_bytes=size + resident,
            output_chunks=1,
            output_chunk_bytes=size,
            input_chunks=len(input_sizes),
            input_chunk_bytes=max(input_sizes.values(), default=0),
            inputs_per_chunk=0,
            input_bytes_per_chunk=0,
            resident_bytes=resident,
            budget_bytes=budget_bytes,
            computed=True,
            workers=workers,
        )
    output = result[name].data
    graph = dict(output.__dask_graph__())

    reached: dict[Key, frozenset] = {}

    def inputs_of(key: Key) -> frozenset:
        """Input chunk keys that ``key`` is computed from. The recursion goes as deep as the
        number of operations on the data, not the number of chunks."""
        if key not in reached:
            if key in input_sizes:
                reached[key] = frozenset((key,))
            else:
                deps = sorted(get_dependencies(graph, key), key=str)
                reached[key] = frozenset().union(*(inputs_of(d) for d in deps))
        return reached[key]

    output_sizes = _chunk_keys(output)
    needs = {key: inputs_of(key) for key in sorted(output_sizes, key=str)}
    groups = set(needs.values())
    worst = max(groups, key=lambda g: (sum(input_sizes[k] for k in g), sorted(map(str, g))))
    worst_bytes = sum(input_sizes[k] for k in worst)
    all_needed = frozenset().union(*groups)
    all_bytes = sum(input_sizes[k] for k in all_needed)
    fan_out = max(Counter(k for g in needs.values() for k in g).values(), default=1)
    if workers and fan_out > 1:
        input_part = all_bytes  # a worker may copy every input chunk it needs
    else:
        input_part = min(min(threads, len(groups)) * worst_bytes, all_bytes)
    largest_output = max(output_sizes.values())
    output_part = min(threads, len(output_sizes)) * largest_output

    return MemoryEstimate(
        threads=threads,
        peak_bytes=input_part + output_part + resident,
        output_chunks=len(output_sizes),
        output_chunk_bytes=largest_output,
        input_chunks=len(input_sizes),
        input_chunk_bytes=max(input_sizes.values(), default=0),
        inputs_per_chunk=len(worst),
        input_bytes_per_chunk=worst_bytes,
        resident_bytes=resident,
        budget_bytes=budget_bytes,
        workers=workers,
        fan_out=fan_out,
    )

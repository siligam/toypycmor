"""Memory estimate: an upper bound for the write's peak, read from the lazy graph before computing.

Counted as Cubed counts a task (its user guide, "Memory"): a running task holds its input chunks
up to four times over (read, decompressed, worked on, the result being written), plus its output
chunk, plus what the Python process needs for itself. Dask budgets memory per thread (its default
worker memory limit is the node's memory times the worker's share of threads), so per worker:

    peak = tasks x (4 x the input chunks one output chunk needs + one output chunk)
           + the worker process itself + inputs already in memory

``tasks`` is the worker's threads, but no more than there are output chunks. For each output
chunk the Dask graph is followed back to the input chunks it is computed from; output chunks that
need the same input chunks share them, so the input part never counts more than all of the
input, four times. An output a step already computed (not lazy) is all in memory.

On a distributed cluster the bound is per worker; the active client gives the workers, their
threads, their memory limit (the budget, unless ``[compute] memory_budget`` sets one) and the
memory an idle worker already uses (the worker process itself). In one process the bound is on
top of what the process uses already.

An upper bound, not a prediction. On Levante (16 workers, 1 to 16 threads, monthly chunks of
123 MiB, 2026-12-14) the measured peak was 0.58 of it with one thread and 0.10 with sixteen:
Dask hands a worker only about as many input reads as it has threads, and those reads queue,
so fewer chunks are held than threads would allow. It still never fell below the measured peak,
so it is safe for saying "this won't fit".

Nothing declares how a step touches the data; the graph shows it. An elementwise step keeps one
input chunk per output chunk. A step that rechunks along time, or subtracts the time mean, makes
every output chunk depend on every input chunk. When one input chunk feeds several output chunks
("fan-out") on a cluster, workers computing them may each copy it; the bound counts each task's
inputs, copies or not. The input edge avoids fan-out for the common case by chunking
finer-than-output input by output period.
"""

from collections import Counter
from dataclasses import dataclass

import numpy as np
import xarray as xr
from dask.core import get_dependencies
from dask.system import CPU_COUNT
from dask.typing import Key
from dask.utils import format_bytes

TASK_FACTOR = 4
"""Copies of its input chunks a running task may hold: read, decompressed, worked on, written."""


@dataclass(frozen=True)
class MemoryEstimate:
    threads: int
    peak_bytes: int
    """The upper bound (module docstring)."""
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
    reserved_bytes: int = 0
    """The worker process itself (an idle worker's memory); 0 in one process."""
    budget_source: str = "memory budget"
    """What the budget is: ``[compute] memory_budget`` or the workers' memory limit."""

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
            f"memory: up to {format_bytes(self.peak_bytes)} at peak {where}; each of "
            f"{self.output_chunks} output chunks (up to {format_bytes(self.output_chunk_bytes)}) "
            f"needs {needs} ({format_bytes(self.input_bytes_per_chunk)}), counted "
            f"{TASK_FACTOR} times for reading, decoding and computing"
        )
        if self.reserved_bytes:
            text += f", plus {format_bytes(self.reserved_bytes)} for the worker itself"
        if self.resident_bytes:
            text += f", plus {format_bytes(self.resident_bytes)} of input already in memory"
        if self.fan_out > 1 and self.inputs_per_chunk < self.input_chunks:
            text += (
                f"; one input chunk feeds up to {self.fan_out} output chunks, which several "
                "workers of a distributed cluster may each copy"
            )
        return text + self._budget_text()

    def _budget_text(self) -> str:
        if not self.over_budget:
            return ""
        assert self.budget_bytes is not None
        return f"; over the {self.budget_source} of {format_bytes(self.budget_bytes)}"


def default_threads() -> int:
    """What Dask's threaded scheduler uses: ``num_workers`` from its config, else the CPU count."""
    import dask

    return int(dask.config.get("num_workers", None) or CPU_COUNT)


@dataclass(frozen=True)
class Cluster:
    workers: int
    threads: int
    """Of the largest worker."""
    memory_limit: int | None
    """The smallest worker memory limit; ``None`` if a worker has none."""
    reserved_bytes: int
    """The smallest memory an idle worker uses now: the worker process itself."""


def current_cluster() -> Cluster | None:
    """The active distributed client's workers, if there is one."""
    try:
        from distributed import get_client
    except ImportError:
        return None
    try:
        client = get_client()
    except ValueError:  # no client
        return None
    workers = client.scheduler_info(n_workers=-1)["workers"].values()
    if not workers:
        return None
    limits = [int(w.get("memory_limit") or 0) for w in workers]
    return Cluster(
        workers=len(workers),
        threads=max(w["nthreads"] for w in workers),
        memory_limit=min(limits) or None,  # 0: a worker without a limit
        reserved_bytes=min(int(w.get("metrics", {}).get("memory", 0)) for w in workers),
    )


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
    reserved_bytes: int = 0,
) -> MemoryEstimate | None:
    """The estimate for writing ``result[name]``, computed from ``inputs``; ``None`` without it.

    ``inputs`` is the dataset the steps started from, ``result`` what they returned. Only the
    graph and the chunk shapes are read. ``workers`` makes it per worker, with ``threads`` per
    worker. Without either, an active distributed client sets both, and, unless given, the
    budget (the workers' memory limit) and ``reserved_bytes`` (an idle worker's memory).
    Without a client: Dask's thread count, nothing reserved.
    """
    budget_source = "memory budget"
    if threads is None and workers is None and (cluster := current_cluster()) is not None:
        workers, threads = cluster.workers, cluster.threads
        reserved_bytes = reserved_bytes or cluster.reserved_bytes
        if budget_bytes is None and cluster.memory_limit is not None:
            budget_bytes, budget_source = cluster.memory_limit, "worker memory limit"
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
            peak_bytes=size + resident + reserved_bytes,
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
            reserved_bytes=reserved_bytes,
            budget_source=budget_source,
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
    tasks = min(threads, len(output_sizes))
    # Tasks that need the same input chunks share them, in one worker at least.
    input_part = TASK_FACTOR * min(min(tasks, len(groups)) * worst_bytes, all_bytes)
    largest_output = max(output_sizes.values())
    output_part = tasks * largest_output

    return MemoryEstimate(
        threads=threads,
        peak_bytes=input_part + output_part + resident + reserved_bytes,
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
        reserved_bytes=reserved_bytes,
        budget_source=budget_source,
    )

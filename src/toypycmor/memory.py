"""Chunk hints: what the lazy graph says about the write's memory, without a peak number.

For each chunk of the output variable, the Dask graph is followed back to the input chunks it is
computed from. That gives facts that don't depend on threads, workers or scheduling, and the
warnings that follow from them:

- every output chunk needs all of the input (a step subtracts the time mean, or rechunks along
  time): Dask holds all of it at once, the classic way to run out of memory;
- one input chunk feeds several output chunks ("fan-out"): on a distributed cluster several
  workers may each copy it (yearly chunks of daily input for monthly means did that);
- the output is not lazy: a step computed it, so all of it is in memory;
- input that is not lazy stays in memory for the run;
- input chunks above Dask's guidance of 1 GB.

There is deliberately no peak number. Measured on Levante (2026-12-14, 4 nodes, 1 to 16 threads
per worker), one running task took 2.3 times its input chunk, but memory grew far slower than
threads, because Dask hands a worker only about as many input reads as it has threads and the
reads queue. A bound counted as Cubed counts a task (4 times the input chunks per running task,
plus the worker itself) was never too low but 1.7 to 10 times too high, and warned about a 2 GiB
worker limit the run fitted in easily. How many reads run at once is up to the scheduler and the
file locks, not the graph.
"""

from collections import Counter
from dataclasses import dataclass

import numpy as np
import xarray as xr
from dask.core import get_dependencies
from dask.typing import Key
from dask.utils import format_bytes

from toypycmor.write import MIN_CHUNK_BYTES

LARGE_CHUNK = 2**30
"""Input chunks above this get a warning (Dask's guidance: 100 MB to 1 GB)."""


@dataclass(frozen=True)
class ChunkHints:
    output_chunks: int
    output_chunk_bytes: int
    """The largest output chunk (all of the output if it isn't lazy)."""
    input_chunks: int
    """Input chunks in all, over every Dask-backed input variable."""
    input_chunk_bytes: int
    """The largest input chunk."""
    inputs_per_chunk: int
    """Input chunks the worst output chunk is computed from."""
    input_bytes_per_chunk: int
    """Their size together."""
    needed_input_chunks: int = 0
    """Input chunks the output depends on at all (other input variables may add more)."""
    all_input_bytes: int = 0
    """Those chunks together."""
    resident_bytes: int = 0
    """Inputs that are not Dask-backed: already in memory."""
    computed: bool = False
    """The output isn't lazy any more: a step computed it, and all of it is in memory."""
    fan_out: int = 1
    """The most output chunks that need one input chunk."""

    @property
    def needs_all_input(self) -> bool:
        return self.needed_input_chunks > 1 and self.inputs_per_chunk == self.needed_input_chunks

    @property
    def small_single_chunk(self) -> bool:
        """One output chunk below 4 MiB: how ``write`` stores a small output. It needs all of
        its input by definition, and that's no warning."""
        return self.output_chunks == 1 and self.output_chunk_bytes < MIN_CHUNK_BYTES

    @property
    def warnings(self) -> tuple[str, ...]:
        found = []
        if self.computed:
            found.append(
                f"the output is not lazy: a step computed it, so all of it "
                f"({format_bytes(self.output_chunk_bytes)}) is in memory"
            )
        elif self.needs_all_input and not self.small_single_chunk:
            found.append(
                f"every output chunk needs all {self.needed_input_chunks} input chunks it depends "
                "on: Dask holds all "
                f"of the input ({format_bytes(self.all_input_bytes)}) at once"
            )
        elif self.fan_out > 1:
            found.append(
                f"one input chunk feeds up to {self.fan_out} output chunks: on a distributed "
                "cluster several workers may each copy it"
            )
        if self.resident_bytes:
            found.append(
                f"{format_bytes(self.resident_bytes)} of input is not lazy and stays in memory "
                "for the run"
            )
        if self.input_chunk_bytes > LARGE_CHUNK:
            found.append(
                f"input chunks up to {format_bytes(self.input_chunk_bytes)}, above Dask's "
                "guidance of 1 GB per chunk"
            )
        return tuple(found)

    def __str__(self) -> str:
        if self.computed:
            return f"chunks: the output ({format_bytes(self.output_chunk_bytes)}) is in memory"
        if self.needs_all_input:
            needs = f"all {self.needed_input_chunks} input chunks"
        else:
            needs = f"{self.inputs_per_chunk} input chunk{'s' * (self.inputs_per_chunk != 1)}"
        size = format_bytes(self.output_chunk_bytes)
        if self.output_chunks == 1:
            each = f"the one output chunk ({size})"
        else:
            each = f"each of {self.output_chunks} output chunks (up to {size})"
        return (
            f"chunks: {each} needs {needs} "
            f"({format_bytes(self.input_bytes_per_chunk)}); input chunks up to "
            f"{format_bytes(self.input_chunk_bytes)}"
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


def chunk_hints(inputs: xr.Dataset, result: xr.Dataset, name: str) -> ChunkHints | None:
    """The hints for writing ``result[name]``, computed from ``inputs``; ``None`` without it.

    ``inputs`` is the dataset the steps started from, ``result`` what they returned. Only the
    graph and the chunk shapes are read; nothing is computed.
    """
    if name not in result:
        return None
    input_sizes: dict[Key, int] = {}
    resident = 0
    for var in inputs.data_vars.values():
        if var.chunks is None:
            resident += var.nbytes
        else:
            input_sizes.update(_chunk_keys(var.data))
    largest_input = max(input_sizes.values(), default=0)

    if result[name].chunks is None:
        return ChunkHints(
            output_chunks=1,
            output_chunk_bytes=result[name].nbytes,
            input_chunks=len(input_sizes),
            input_chunk_bytes=largest_input,
            inputs_per_chunk=0,
            input_bytes_per_chunk=0,
            resident_bytes=resident,
            computed=True,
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
    worst = max(
        set(needs.values()), key=lambda g: (sum(input_sizes[k] for k in g), sorted(map(str, g)))
    )
    all_needed = frozenset().union(*needs.values())
    return ChunkHints(
        output_chunks=len(output_sizes),
        output_chunk_bytes=max(output_sizes.values()),
        input_chunks=len(input_sizes),
        input_chunk_bytes=largest_input,
        inputs_per_chunk=len(worst),
        input_bytes_per_chunk=sum(input_sizes[k] for k in worst),
        needed_input_chunks=len(all_needed),
        all_input_bytes=sum(input_sizes[k] for k in all_needed),
        resident_bytes=resident,
        fan_out=max(Counter(k for g in needs.values() for k in g).values(), default=1),
    )

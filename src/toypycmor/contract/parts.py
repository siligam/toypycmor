"""The smaller contract parts: who made the output, what goes in, the grid, processing choices."""

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType


@dataclass(frozen=True)
class ParentRun:
    """The run this one branched from, for the CMIP7 ``parent_*`` and ``branch_time_*``
    attributes. Required when the experiment has a parent (piControl branches from
    piControl-spinup); its activity, experiment and MIP era come from the vocabulary.
    """

    variant_label: str
    """The parent run's variant, ``r1i1p1f1``."""
    time_units: str
    """The parent run's time units, ``days since 1850-01-01``."""
    branch_time_in_parent: float
    """Where this run branched off, in ``time_units`` of the parent."""
    branch_time_in_child: float
    """The same moment in this run's own time units (``output.time_units``)."""
    source_id: str | None = None
    """The parent's model. Default: this run's ``source_id``."""
    experiment_id: str | None = None
    """Taken from the vocabulary; if given, it must agree."""
    activity_id: str | None = None
    """Taken from the vocabulary; if given, it must agree."""
    mip_era: str | None = None
    """Taken from the vocabulary; if given, it must agree."""


@dataclass(frozen=True)
class OutputIdentity:
    """Who and what made the output: shared by all rules of a run.

    Plain strings here; ``toypycmor.cv.check_contract`` checks them against the CMIP7
    controlled vocabularies (esgvoc), and writing refuses a contract that fails.
    """

    activity_id: str
    """The activity, ``CMIP``."""
    institution_id: str
    """The institution, ``AWI``."""
    source_id: str
    """The model, ``AWI-ESM3-5-2-cc-LR``."""
    experiment_id: str
    """The experiment, ``piControl``."""
    variant_label: str
    """Realization, initialization, physics and forcing indices, ``r1i1p1f1``."""
    mip_era: str = "CMIP7"
    """The MIP era."""
    nominal_resolution: str | None = None
    """The model's nominal resolution, ``100 km``. Optional to load, required to write."""
    license_id: str | None = None
    """The data license, ``CC-BY-4.0``. Optional to load, required to write."""
    parent: ParentRun | None = None
    """The run this one branched from. Required when the experiment has a parent."""


@dataclass(frozen=True)
class Input:
    """One named input of a rule.

    ``name`` is how steps and checks refer to it; ``variable`` is its name in the raw data
    (defaults to ``name``). ``units`` is what the rule expects the raw data to be in: a check,
    never a value to stamp over what the file says.
    """

    name: str
    variable: str = ""
    units: str | None = None
    pattern: str | None = None

    def __post_init__(self) -> None:
        if not self.variable:
            object.__setattr__(self, "variable", self.name)


class InputSpec(Mapping[str, Input]):
    """The named inputs of a rule, in the order given."""

    def __init__(self, inputs: Iterable[Input]) -> None:
        items: dict[str, Input] = {}
        for item in inputs:
            if item.name in items:
                raise ValueError(f"input {item.name!r} given twice")
            items[item.name] = item
        if not items:
            raise ValueError("a rule needs at least one input")
        self._items = MappingProxyType(items)

    def __getitem__(self, name: str) -> Input:
        return self._items[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def __repr__(self) -> str:
        return f"InputSpec({list(self._items.values())!r})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, InputSpec) and dict(self._items) == dict(other._items)

    def __hash__(self) -> int:
        return hash(tuple(self._items.values()))


GRID_TYPES = ("regular", "unstructured")


@dataclass(frozen=True)
class Grid:
    """The output grid: ``regular`` (1-D latitude and longitude dimensions) or ``unstructured``
    (one cell index dimension ``i``, with latitude, longitude and their cell vertices on it, as
    CMOR writes native grids such as OpenIFS's reduced Gaussian one).

    ``auxiliary`` keeps a place for files a step would need (mesh, weights, areacella), to be
    opened at the edge and handed to steps. Not used yet: nothing reads it.
    """

    label: str
    type: str = "regular"
    description: str = ""
    auxiliary: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        if self.type not in GRID_TYPES:
            raise ValueError(f"grid type {self.type!r}; known: {', '.join(GRID_TYPES)}")
        object.__setattr__(self, "auxiliary", MappingProxyType(dict(self.auxiliary)))

    def __hash__(self) -> int:
        return hash((self.label, self.type, self.description, tuple(self.auxiliary.items())))


@dataclass(frozen=True)
class ModelSetup:
    """Facts about how the model run wrote its output, shared by all rules of a run.

    ``accumulation_period``: how long accumulated fields (radiation, precipitation) accumulate
    before each output, as a duration (``"1 hour"``). Set by the model's time step and output
    frequency, not by the variable, so it lives in the run file, not in every rule.

    ``finished_config``: the run's esm-tools ``finished_config.yaml``, optional. Only used to
    compare ``accumulation_period`` with the model's time step and output frequency
    (``toypycmor.esmtools``); the run file's value is the one that counts.
    """

    accumulation_period: str | None = None
    finished_config: Path | None = None


@dataclass(frozen=True)
class Processing:
    """Processing choices with defaults.

    ``frequency_tolerance``: relative tolerance when comparing the time spacing with the
    frequency (15 %, so 28–31-day months all count as monthly).
    """

    frequency_tolerance: float = 0.15
    """Relative tolerance when comparing the time spacing with the frequency: 0.15 lets
    28-31-day months count as monthly."""
    output_dtype: str | None = None
    """The data type of the written variable. Default ``float32``."""

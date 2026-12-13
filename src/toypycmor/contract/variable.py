"""What the CMOR tables say about one variable: ``VariableSpec`` and its ``Axis`` entries."""

from dataclasses import dataclass
from typing import Any

from toypycmor.contract.compound import CompoundName
from toypycmor.data import CMOR_TABLES_TAG, cmor_table


class TableError(LookupError):
    """A compound name or dimension the vendored CMOR tables don't have."""


# Nominal spacing in days, for checking a time axis against the requested frequency.
APPROX_INTERVAL_DAYS: dict[str, float] = {
    "1hr": 1 / 24,
    "3hr": 3 / 24,
    "6hr": 6 / 24,
    "day": 1.0,
    "mon": 365.25 / 12,
    "yr": 365.25,
    "dec": 3652.5,
}


def _float_or_none(value: str) -> float | None:
    return float(value) if value not in ("", None) else None


@dataclass(frozen=True)
class Axis:
    """One dimension of a variable, from ``CMIP7_coordinate.json``.

    ``key`` is the table key (``height2m``, ``plev19``, ``time``); ``out_name`` is the name in the
    file (``height``, ``plev``, ``time``). A scalar axis has a ``value`` and no dimension in the
    file; an axis with ``requested`` values must have exactly those (``plev19``).
    """

    key: str
    out_name: str
    standard_name: str
    long_name: str
    units: str
    axis: str
    positive: str
    stored_direction: str
    must_have_bounds: bool
    value: float | None
    requested: tuple[float, ...]
    valid_min: float | None
    valid_max: float | None
    tolerance: float | None

    @classmethod
    def from_entry(cls, key: str, entry: dict[str, Any]) -> Axis:
        requested = entry.get("requested") or ()
        return cls(
            key=key,
            out_name=entry["out_name"],
            standard_name=entry["standard_name"],
            long_name=entry["long_name"],
            units=entry["units"],
            axis=entry["axis"],
            positive=entry["positive"],
            stored_direction=entry["stored_direction"],
            must_have_bounds=entry["must_have_bounds"] == "yes",
            value=_float_or_none(entry["value"]),
            requested=tuple(float(v) for v in requested),
            valid_min=_float_or_none(entry["valid_min"]),
            valid_max=_float_or_none(entry["valid_max"]),
            tolerance=_float_or_none(entry["tolerance"]),
        )

    @property
    def is_scalar(self) -> bool:
        return self.value is not None

    @property
    def is_time(self) -> bool:
        return self.axis == "T"


@dataclass(frozen=True)
class VariableSpec:
    """The output variable as the CMOR tables define it.

    Frequency and region come from the compound name; everything else from the vendored
    CMIP7 CMOR tables (tag in ``tables_tag``).
    """

    compound_name: CompoundName
    out_name: str
    units: str
    standard_name: str
    long_name: str
    cell_methods: str
    cell_measures: str
    positive: str
    realm: str
    missing_value: float
    axes: tuple[Axis, ...]
    tables_tag: str = CMOR_TABLES_TAG

    @classmethod
    def from_tables(cls, compound_name: str | CompoundName) -> VariableSpec:
        name = (
            compound_name
            if isinstance(compound_name, CompoundName)
            else CompoundName.parse(compound_name)
        )
        try:
            table = cmor_table(name.realm)
        except FileNotFoundError as err:
            raise TableError(f"{name}: {err}") from err
        entries = table["variable_entry"]
        entry = entries.get(name.branded_name)
        if entry is None:
            same_root = sorted(k for k in entries if k.split("_", 1)[0] == name.root)
            raise TableError(
                f"{name}: no {name.branded_name!r} in the {name.realm} table "
                f"({CMOR_TABLES_TAG}); entries for {name.root!r}: {same_root}"
            )
        axis_entries = cmor_table("coordinate")["axis_entry"]
        axes = []
        for key in entry["dimensions"]:
            if key not in axis_entries:
                raise TableError(f"{name}: dimension {key!r} not in the coordinate table")
            axes.append(Axis.from_entry(key, axis_entries[key]))
        return cls(
            compound_name=name,
            out_name=entry["out_name"],
            units=entry["units"],
            standard_name=entry["standard_name"],
            long_name=entry["long_name"],
            cell_methods=entry["cell_methods"],
            cell_measures=entry["cell_measures"],
            positive=entry["positive"],
            realm=entry["modeling_realm"],
            missing_value=float(table["Header"]["missing_value"]),
            axes=tuple(axes),
        )

    @property
    def frequency(self) -> str:
        return self.compound_name.frequency

    @property
    def region(self) -> str:
        return self.compound_name.region

    @property
    def approx_interval_days(self) -> float | None:
        """Nominal time spacing for the frequency, or ``None`` (``fx``, unknown)."""
        return APPROX_INTERVAL_DAYS.get(self.frequency)

    @property
    def dimension_axes(self) -> tuple[Axis, ...]:
        """Axes that are dimensions of the variable in the file, in CF order (T, Z, Y, X).

        The tables list dimensions X-first (``longitude, latitude, plev19, time``), so this is
        the reverse of the table order, without scalar axes.
        """
        return tuple(a for a in reversed(self.axes) if not a.is_scalar)

    @property
    def scalar_axes(self) -> tuple[Axis, ...]:
        return tuple(a for a in self.axes if a.is_scalar)

    @property
    def time_axis(self) -> Axis | None:
        return next((a for a in self.axes if a.is_time), None)

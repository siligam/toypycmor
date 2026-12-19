"""What a run's own esm-tools configuration says about how the model wrote its output.

esm-tools writes the fully resolved configuration of a run to
``config/<expid>_finished_config.yaml``. Its component sections hold the model time step
(``time_step``, seconds) and how often the model wrote output (``output_step_freq``, in
steps). Accumulated fields (radiation, precipitation) then span ``time_step *
output_step_freq`` seconds, which is the ``model.accumulation_period`` of the run file. The
run file's value stays the one that is used; this module only compares the two, so a period
copied from another setup is noticed.

The ``general`` section also holds the run's dates: ``initial_date`` (first day) and
``final_date`` (the day after the last). They give the run file's ``input.years`` when it
doesn't set them, and are compared with them when it does.

Checked against the AWI-ESM3 LR run ``awiesm3-v3.5.0-cc/pi``: ``oifs.time_step`` 3600 and
``oifs.output_step_freq`` 1, so one hour; ``general.initial_date`` 1850-01-01 and
``final_date`` 1851-01-01, so the year 1850. Nothing else is read from the file.
"""

import re
import warnings
from functools import lru_cache
from pathlib import Path

import yaml

from toypycmor.contract import ModelSetup
from toypycmor.units import UnitsError, duration_seconds

COMPONENT = "oifs"
"""The component section whose time step the accumulated fields follow (the atmosphere)."""


class ConfigMismatchWarning(UserWarning):
    """The run file's accumulation period and the run's esm-tools configuration disagree."""


_Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
"""libyaml's loader if there is one: a real file is 1 MB, seconds in pure Python."""


@lru_cache(maxsize=8)
def _parse(text: str) -> object:
    """Parsed once per text: reading the file is cheap, parsing it is not. Keyed by the text,
    not the modification time, which can be the same for two quick writes (coarse clocks)."""
    return yaml.load(text, Loader=_Loader)


def _config(path: Path) -> dict:
    try:
        data = _parse(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as err:
        raise ValueError(f"can't read {path}: {err}") from err
    return data if isinstance(data, dict) else {}  # then every section is missing


def run_years(path: Path) -> tuple[int, int]:
    """First and last year of the run: ``general.initial_date`` up to, not including,
    ``general.final_date`` (``1850-01-01`` .. ``1851-01-01`` is the year 1850).

    Raises ``ValueError`` saying what is missing or unreadable.
    """
    general = _config(path).get("general")
    dates = []
    for key in ("initial_date", "final_date"):
        value = general.get(key) if isinstance(general, dict) else None
        match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}):(\d{2}))?", str(value))
        if value is None or match is None:
            raise ValueError(f"{path}: general.{key} is {value!r}, expected a date")
        dates.append([int(g or 0) for g in match.groups()])
    first, final = dates
    starts_a_year = final[1:3] == [1, 1] and not any(final[3:])
    last = final[0] - 1 if starts_a_year else final[0]
    if last < first[0]:
        raise ValueError(f"{path}: general.final_date is not after initial_date")
    return first[0], last


def years_mismatch(model: ModelSetup, years: tuple[int, int] | None) -> str | None:
    """A sentence when ``input.years`` reach outside the run's dates, else ``None``."""
    if model.finished_config is None or years is None:
        return None
    try:
        first, last = run_years(model.finished_config)
    except ValueError as err:
        return f"input.years not checked: {err}"
    if years[0] < first or years[1] > last:
        return (
            f"input.years {list(years)} reach outside the run: {model.finished_config.name} "
            f"says {first}..{last} (general.initial_date .. final_date)"
        )
    return None


def mismatches(model: ModelSetup, years: tuple[int, int] | None = None) -> list[str]:
    """Every way the run file and the esm-tools configuration disagree."""
    found = [accumulation_mismatch(model), years_mismatch(model, years)]
    return [m for m in found if m is not None]


def accumulation_seconds(path: Path, component: str = COMPONENT) -> float:
    """``time_step * output_step_freq`` of ``component`` in a finished_config.yaml, in seconds.

    Raises ``ValueError`` saying what is missing or unreadable.
    """
    section = _config(path).get(component)
    if not isinstance(section, dict):
        raise ValueError(f"{path} has no section {component!r}")
    values = []
    for key in ("time_step", "output_step_freq"):
        value = section.get(key)
        if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
            raise ValueError(f"{path}: {component}.{key} is {value!r}, expected a positive number")
        values.append(value)
    return float(values[0] * values[1])


def accumulation_mismatch(model: ModelSetup) -> str | None:
    """A sentence when the run file and the esm-tools configuration disagree, else ``None``.

    ``None`` too when the run file names no configuration. A configuration that can't be read
    or lacks the two numbers also gives a sentence: the check is then not done, and that is said.
    """
    if model.finished_config is None:
        return None
    try:
        expected = accumulation_seconds(model.finished_config)
    except ValueError as err:
        return f"accumulation period not checked: {err}"
    given = model.accumulation_period
    if given is None:
        return (
            f"model.accumulation_period is not set; {model.finished_config.name} says "
            f"{expected:g} s ({COMPONENT}.time_step * {COMPONENT}.output_step_freq)"
        )
    try:
        seconds = duration_seconds(given)
    except UnitsError:
        return None  # the run file loader already refused it
    if abs(seconds - expected) > 1e-9 * expected:
        return (
            f"model.accumulation_period is {given!r} ({seconds:g} s) but "
            f"{model.finished_config.name} says {expected:g} s "
            f"({COMPONENT}.time_step * {COMPONENT}.output_step_freq): "
            "deaccumulate would divide by the wrong period"
        )
    return None


def warn_on_mismatch(model: ModelSetup, years: tuple[int, int] | None = None) -> None:
    """Raise a ``ConfigMismatchWarning`` for each of ``mismatches``."""
    for message in mismatches(model, years):
        warnings.warn(message, ConfigMismatchWarning, stacklevel=2)

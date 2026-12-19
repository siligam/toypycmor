"""What a run's own esm-tools configuration says about how the model wrote its output.

esm-tools writes the fully resolved configuration of a run to
``config/<expid>_finished_config.yaml``. Its component sections hold the model time step
(``time_step``, seconds) and how often the model wrote output (``output_step_freq``, in
steps). Accumulated fields (radiation, precipitation) then span ``time_step *
output_step_freq`` seconds, which is the ``model.accumulation_period`` of the run file. The
run file's value stays the one that is used; this module only compares the two, so a period
copied from another setup is noticed.

Checked against the AWI-ESM3 LR run ``awiesm3-v3.5.0-cc/pi``: ``oifs.time_step`` 3600 and
``oifs.output_step_freq`` 1, so one hour. Nothing else is read from the file.
"""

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


def accumulation_seconds(path: Path, component: str = COMPONENT) -> float:
    """``time_step * output_step_freq`` of ``component`` in a finished_config.yaml, in seconds.

    Raises ``ValueError`` saying what is missing or unreadable.
    """
    try:
        data = _parse(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as err:
        raise ValueError(f"can't read {path}: {err}") from err
    section = data.get(component) if isinstance(data, dict) else None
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


def warn_on_mismatch(model: ModelSetup) -> None:
    """Raise a ``ConfigMismatchWarning`` for ``accumulation_mismatch``, if there is one."""
    message = accumulation_mismatch(model)
    if message is not None:
        warnings.warn(message, ConfigMismatchWarning, stacklevel=2)

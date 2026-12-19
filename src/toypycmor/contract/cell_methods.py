"""The time part of a CF ``cell_methods`` string: how the values were taken over time.

``area: time: mean`` says the values are means over each time cell; ``time: point`` that they
are instantaneous; ``area: mean time: maximum`` that they are maxima. XIOS writes the same
attribute on its output (``time: mean (interval: 6 h)``), so input and table can be compared.

Only the method word is compared (``mean``, ``point``, ``maximum``, ...). ``where`` qualifiers
(``mean where air``) describe a mask over the area and are not checked. Climatological and
diurnal methods (``time: maximum within days time: mean over days``) are not supported: no
step makes them, so they are refused instead of being written on trust.
"""

import re

# XIOS writes online_operation as well; a fallback when there is no cell_methods.
XIOS_OPERATIONS = {
    "average": "mean",
    "instant": "point",
    "maximum": "maximum",
    "minimum": "minimum",
    "accumulate": "sum",
}


class CellMethodsError(ValueError):
    """A ``cell_methods`` time part toypycmor doesn't handle."""


def time_methods(text: str) -> list[str]:
    """The methods applied over ``time``, in order, without comments in parentheses.

    ``area: time: mean where air`` -> ``["mean where air"]``;
    ``area: mean time: maximum within days time: mean over days`` ->
    ``["maximum within days", "mean over days"]``.
    """
    plain = re.sub(r"\([^)]*\)", " ", text)
    parts = re.split(r"([A-Za-z_]+):", plain)
    found, names = [], []
    for name, method in zip(parts[1::2], parts[2::2], strict=True):
        names.append(name)
        method = " ".join(method.split())
        if method:
            if "time" in names:
                found.append(method)
            names = []
    return found


def time_method(text: str) -> str | None:
    """The method word over time (``mean``), ``None`` if ``text`` says nothing about time."""
    methods = time_methods(text)
    if not methods:
        return None
    words = methods[0].split()
    if len(methods) > 1 or "within" in words or "over" in words:
        raise CellMethodsError(f"{text!r}: climatological and diurnal methods are not supported")
    return words[0]


def input_time_method(attrs: dict) -> tuple[str | None, str]:
    """The method word from a variable's attributes, and what it was read from."""
    if "cell_methods" in attrs:
        text = str(attrs["cell_methods"])
        return time_method(text), f"cell_methods {text!r}"
    operation = attrs.get("online_operation")
    if operation is not None and str(operation) in XIOS_OPERATIONS:
        return XIOS_OPERATIONS[str(operation)], f"online_operation {operation!r}"
    return None, "no cell_methods attribute"

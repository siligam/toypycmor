"""Units by meaning, with CF spellings (``W m-2``, ``degrees_north``).

Uses cf_xarray's pint registry, which understands the CF/UDUNITS spellings the CMOR tables use.
"""

import math
import warnings
from functools import cache

import pint

with warnings.catch_warnings():
    # cf_xarray warns once at import when matplotlib is absent; we never plot units.
    warnings.filterwarnings("ignore", message=r"Import\(s\) unavailable to set up matplotlib")
    from cf_xarray.units import units as _registry


class UnitsError(ValueError):
    """A units string that can't be parsed."""


@cache
def _unit(text: str) -> pint.Unit:
    try:
        return _registry.Unit(text)
    except Exception as err:  # pint raises several unrelated types for bad input
        raise UnitsError(f"can't parse units {text!r}: {err}") from err


def parse_units(text: str) -> None:
    """Raise ``UnitsError`` if ``text`` isn't a units string we understand."""
    _unit(text)


def same_units(a: str, b: str) -> bool:
    """True if ``a`` and ``b`` are the same unit, however spelled.

    Same means: convertible, with factor 1 and no offset. ``K`` = ``kelvin`` and
    ``J m-2`` = ``W s m-2``, but ``degC`` != ``K`` and ``hPa`` != ``Pa``.
    Raises ``UnitsError`` if either can't be parsed.
    """
    if a == b:
        return True
    ua, ub = _unit(a), _unit(b)
    if not ua.is_compatible_with(ub):
        return False
    one = _registry.Quantity(1.0, ua).to(ub).magnitude
    zero = _registry.Quantity(0.0, ua).to(ub).magnitude
    return math.isclose(one, 1.0, rel_tol=1e-12) and math.isclose(zero, 0.0, abs_tol=1e-12)


def conversion(source: str, target: str) -> tuple[float, float]:
    """``(scale, offset)`` with ``target_value = scale * source_value + offset``.

    ``degC`` -> ``K`` is ``(1, 273.15)``; ``hPa`` -> ``Pa`` is ``(100, 0)``. Raises ``UnitsError``
    if either can't be parsed or they measure different things.
    """
    us, ut = _unit(source), _unit(target)
    if not us.is_compatible_with(ut):
        raise UnitsError(f"can't convert {source!r} to {target!r}: different dimensions")
    zero = _registry.Quantity(0.0, us).to(ut).magnitude
    scale = _registry.Quantity(1.0, us).to(ut).magnitude - zero
    if math.isclose(scale, 1.0, rel_tol=1e-12):
        scale = 1.0
    if math.isclose(zero, 0.0, abs_tol=1e-12):
        zero = 0.0
    return float(scale), float(zero)

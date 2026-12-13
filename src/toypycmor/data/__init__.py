"""Vendored reference data. See README.md in this folder for sources and versions."""

import json
from functools import cache
from importlib.resources import files
from typing import Any

CMOR_TABLES_TAG = "DR-1.2.2.6-v1.0.1"


@cache
def cmor_table(name: str) -> dict[str, Any]:
    """Return a vendored CMIP7 CMOR table, e.g. ``cmor_table("atmos")`` or ``"coordinate"``.

    Raises ``FileNotFoundError`` naming the vendored tables if ``name`` isn't one of them.
    """
    path = files(__name__).joinpath("cmip7_cmor_tables", f"CMIP7_{name}.json")
    if not path.is_file():
        available = sorted(
            p.name.removeprefix("CMIP7_").removesuffix(".json")
            for p in files(__name__).joinpath("cmip7_cmor_tables").iterdir()
            if p.name.endswith(".json")
        )
        raise FileNotFoundError(f"no vendored CMOR table {name!r}; available: {available}")
    return json.loads(path.read_text(encoding="utf-8"))

"""Read YAML the strict way: what a rule or run file means must not depend on YAML's guesses.

PyYAML follows YAML 1.1, where ``no`` and ``off`` are booleans, ``1:30`` is a number, ``010`` is
octal and ``2000-01-01`` is a date. This loader follows the YAML 1.2 core schema instead: only
``true`` and ``false`` are booleans, only ``12`` and ``1.5`` and ``1e3`` are numbers, and nothing
becomes a date; everything else stays text. A repeated key is an error, not a silent overwrite.
Every field of a rule or run file has a declared type, so a value that reads as the wrong type
(``units: 1``) is refused with a hint to quote it.
"""

import re
from pathlib import Path
from typing import Any

import yaml
from yaml.constructor import ConstructorError

_TAG = "tag:yaml.org,2002:"
_REPLACED = {_TAG + name for name in ("bool", "int", "float", "timestamp")}


class StrictLoader(yaml.SafeLoader):
    """``yaml.SafeLoader`` with YAML 1.2 core scalars and no duplicate keys."""

    yaml_implicit_resolvers = {  # noqa: RUF012  (a class-level registry, as in PyYAML)
        first: [(tag, regex) for tag, regex in resolvers if tag not in _REPLACED]
        for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: set[Any] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=True)
            if key in seen:
                raise ConstructorError(None, None, f"duplicate key {key!r}", key_node.start_mark)
            seen.add(key)
        return super().construct_mapping(node, deep)


StrictLoader.add_implicit_resolver(
    _TAG + "bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF")
)
StrictLoader.add_implicit_resolver(
    _TAG + "int", re.compile(r"^[-+]?(?:0|[1-9][0-9]*)$"), list("-+0123456789")
)
StrictLoader.add_implicit_resolver(
    _TAG + "float",
    re.compile(r"^[-+]?(?:(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?|[0-9]+[eE][-+]?[0-9]+)$"),
    list("-+0123456789."),
)


def read_yaml(path: Path) -> Any:
    """The parsed file. Raises ``OSError`` or ``yaml.YAMLError`` (which names the line)."""
    with path.open(encoding="utf-8") as f:
        return yaml.load(f, Loader=StrictLoader)

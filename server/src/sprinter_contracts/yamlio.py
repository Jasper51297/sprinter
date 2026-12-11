"""YAML loading for hand-written files (cases, station overrides), without YAML 1.1 surprises.

PyYAML implements YAML 1.1, where an unquoted ``14:31`` is a base-60 integer (871) and ``no``
is ``False``. Hand-written cases are full of clock times, so this loader only recognises plain
decimal integers and floats, ``true``/``false``, ``null`` and ISO dates. Everything else stays a
string, so ``depart_after: 14:31`` means what you meant.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml


class CaseLoader(yaml.SafeLoader):
    """SafeLoader with YAML 1.2-ish core scalars (no sexagesimal numbers, no yes/no booleans)."""


# Drop every implicit resolver, then add back only the unsurprising ones.
CaseLoader.yaml_implicit_resolvers = {}
CaseLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF")
)
CaseLoader.add_implicit_resolver(
    "tag:yaml.org,2002:null", re.compile(r"^(?:~|null|Null|NULL|)$"), ["~", "n", "N", ""]
)
CaseLoader.add_implicit_resolver(
    "tag:yaml.org,2002:int", re.compile(r"^[-+]?(?:0|[1-9][0-9]*)$"), list("-+0123456789")
)
CaseLoader.add_implicit_resolver(
    "tag:yaml.org,2002:float",
    re.compile(r"^[-+]?(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?$"),
    list("-+0123456789."),
)
CaseLoader.add_implicit_resolver(
    "tag:yaml.org,2002:timestamp", re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"), list("0123456789")
)


def load_yaml(text: str) -> Any:
    return yaml.load(text, Loader=CaseLoader)  # noqa: S506 - CaseLoader derives from SafeLoader


def load_yaml_file(path: Path) -> Any:
    return load_yaml(path.read_text(encoding="utf-8"))

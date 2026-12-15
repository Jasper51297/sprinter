"""Platform reference parsing and GTFS platform_code <-> OSM ``ref`` matching.

In GTFS-NL, ``5``, ``5a`` and ``5b`` are separate stops; combined codes like ``1-2`` exist.
In OSM an island platform carries both track numbers (``ref=6;7``, sometimes ``6/7`` or
``6-7``) and sections appear either as their own refs (``5a;5b``) or not at all (``ref=5``).
"""

from __future__ import annotations

import re

_SPLIT = re.compile(r"\s*(?:;|/|,|\ben\b|\band\b|&|\+)\s*", re.IGNORECASE)
_RANGE = re.compile(r"^(\d+)([a-z]?)-(\d+)([a-z]?)$")
_CODE = re.compile(r"^(\d+)([a-z]*)$")
_PREFIX = re.compile(r"^(?:spoor|perron|platform|track|gleis)\s*", re.IGNORECASE)


def ref_tokens(raw: str | None) -> tuple[str, ...]:
    """'6;7' -> ('6', '7'); '5a/5b' -> ('5a', '5b'); '1-2' -> ('1-2', '1', '2')."""
    if not raw:
        return ()
    out: list[str] = []
    for part in _SPLIT.split(raw.strip()):
        tok = _PREFIX.sub("", part.strip()).casefold().replace(" ", "")
        if not tok:
            continue
        out.append(tok)
        m = _RANGE.match(tok)
        if m:
            a, sa, b, sb = m.groups()
            out.extend([a + sa, b + sb])
    return tuple(dict.fromkeys(out))


def base_number(code: str) -> str | None:
    """'5a' -> '5'; '14' -> '14'; '1-2' -> None (not a single platform)."""
    m = _CODE.match(code.casefold())
    return m.group(1) if m else None


def match_quality(gtfs_code: str, tokens: tuple[str, ...]) -> int:
    """How well an OSM platform's ref tokens name a GTFS platform code.

    3: exact token ('14' in '14;15'); 2: the OSM platform is part of it: a section ('5' vs
    '5a;5b') or one track of a GTFS platform for two ('1-2' vs '1'); 1: the GTFS code is a
    section of the OSM platform ('5a' vs ref '5'); 0: no match.
    """
    code = gtfs_code.casefold()
    if code in tokens:
        return 3
    ends = ref_tokens(code)[1:]  # a GTFS range 'a-b' names the platform of tracks a and b
    if ends and any(e in tokens for e in ends):
        return 2
    base = base_number(code)
    if base is None:
        return 0
    if base == code and any(base_number(t) == base for t in tokens):
        return 2
    if base != code and base in tokens:
        return 1
    return 0

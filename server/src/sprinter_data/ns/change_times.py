"""NS's standard change time per station: the committed file ``data/official/ns-change-times.csv``
(decision D28).

The file is UTF-8 text with ``\\n`` line ends:

- ``#`` comment lines first. They name the source, the IFF validity and version, the retrieval
  time, the zip's sha256, the HTTP validators of the download and the licence. A
  ``# Licence: CC0 1.0`` line is required. Comment lines hold no comma, semicolon or tab, so a
  spreadsheet that opens the file keeps each of them in its first cell, whichever of those it
  splits on (Excel in Dutch and other European locales splits on ``;``).
- Then the header ``code,name,change_s``, then one row per station, sorted by code.
  ``code`` is the NS/IFF station code (``ut``), ``name`` the IFF name, ``change_s`` the change
  time in whole minutes, as seconds (120-900).
- A name starts with a letter or an apostrophe, holds only letters (including Latin-1 ones
  such as ``â`` and ``ø``), digits, spaces and ``' . ( ) / -``, and does not end with a space.
  No cell can start with ``=``, ``+``, ``-`` or ``@``, so a spreadsheet never reads one as a
  formula.

``load_change_times`` refuses any file that breaks one of these rules, so the snapshot builder
never reads a half-written or hand-mangled file. ``sprinter_data.ns.iff`` writes the file with
``render_change_times``, which applies the same rules.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

IFF_CODE: Final = re.compile(r"^[a-z0-9]{1,8}$")
"""An NS/IFF station code as GTFS-NL (``stop_code`` of a rail stop area) and IFF write it."""

HEADER: Final = ("code", "name", "change_s")
LICENCE: Final = "Licence: CC0 1.0"
MIN_CHANGE_S: Final = 120
MAX_CHANGE_S: Final = 900
MIN_STATIONS: Final = 300
"""Fewer rows than this means a truncated or wrong source; NS lists about 400 such stations."""
MAX_FILE_BYTES: Final = 1024 * 1024
MAX_NAME_CHARS: Final = 64
_DIGITS: Final = re.compile(r"^[0-9]{1,4}$")
_NAME: Final = re.compile(r"^['A-Za-zÀ-ÿ][A-Za-zÀ-ÿ0-9 '.()/-]*$")


class ChangeTimesError(ValueError):
    """The change-times file (or rows meant for it) breaks the format above."""


@dataclass(frozen=True)
class ChangeTime:
    code: str
    name: str
    change_s: int


@dataclass(frozen=True)
class ChangeTimes:
    """A validated change-times file: its rows (sorted by code), its comment lines (without the
    leading ``#``, stripped) and the sha256 of its bytes."""

    rows: tuple[ChangeTime, ...]
    sha256: str
    comments: tuple[str, ...] = ()

    def seconds_by_code(self) -> dict[str, int]:
        return {r.code: r.change_s for r in self.rows}

    def comment_value(self, key: str) -> str | None:
        """The value of a ``# Key: value`` comment line, or None."""
        prefix = f"{key}:"
        for line in self.comments:
            if line.startswith(prefix):
                return line[len(prefix) :].strip()
        return None


@dataclass(frozen=True)
class ChangeTimesDiff:
    added: list[ChangeTime] = field(default_factory=list)
    removed: list[ChangeTime] = field(default_factory=list)
    changed: list[tuple[ChangeTime, ChangeTime]] = field(default_factory=list)
    """(old, new) pairs whose ``change_s`` differs."""
    renamed: list[tuple[ChangeTime, ChangeTime]] = field(default_factory=list)
    """(old, new) pairs with the same ``change_s`` and another name."""

    @property
    def empty(self) -> bool:
        return not (self.added or self.removed or self.changed or self.renamed)


def check_rows(rows: Sequence[ChangeTime], *, where: Sequence[str] | None = None) -> None:
    """Raise ChangeTimesError unless ``rows`` are valid, sorted by code and unique.

    ``where`` names each row's origin for the messages (e.g. ``line 12``)."""
    previous: str | None = None
    for i, row in enumerate(rows):
        at = where[i] if where is not None else f"row {i + 1}"
        if not IFF_CODE.fullmatch(row.code):
            raise ChangeTimesError(f"{at}: station code {row.code!r} is not 1-8 of a-z 0-9")
        if (
            len(row.name) > MAX_NAME_CHARS
            or not _NAME.fullmatch(row.name)
            or row.name != row.name.strip()
        ):
            raise ChangeTimesError(
                f"{at}: station name of {row.code!r} is empty, too long or holds characters "
                "other than letters, digits, spaces and ' . ( ) / -, or does not start with a "
                "letter or '"
            )
        if not (MIN_CHANGE_S <= row.change_s <= MAX_CHANGE_S) or row.change_s % 60:
            raise ChangeTimesError(
                f"{at}: change_s of {row.code!r} is {row.change_s}; it must be whole minutes "
                f"from {MIN_CHANGE_S} to {MAX_CHANGE_S} s"
            )
        if previous is not None and row.code <= previous:
            what = "duplicate" if row.code == previous else "not sorted by code"
            raise ChangeTimesError(f"{at}: station code {row.code!r} is {what}")
        previous = row.code
    if len(rows) < MIN_STATIONS:
        raise ChangeTimesError(f"only {len(rows)} stations; at least {MIN_STATIONS} are expected")


_SEPARATORS: Final = frozenset(",;\t")


def check_comment(line: str) -> None:
    """A comment line's text (without ``# ``): one line of printable text without a comma,
    semicolon or tab, the characters spreadsheets split CSV cells on."""
    if not line.isprintable() or _SEPARATORS.intersection(line):
        raise ChangeTimesError(
            f"comment line {line[:40]!r} is not one line of text without , ; or tab"
        )


def parse_change_times(data: bytes) -> ChangeTimes:
    """Validate and parse the bytes of a change-times file."""
    if len(data) > MAX_FILE_BYTES:
        raise ChangeTimesError(f"file is larger than {MAX_FILE_BYTES} bytes")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ChangeTimesError(f"not UTF-8 (byte {exc.start})") from exc
    if "\r" in text:
        raise ChangeTimesError("line ends must be \\n")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    comments: list[str] = []
    n = 0
    while n < len(lines) and lines[n].startswith("#"):
        comments.append(lines[n][1:].strip())
        try:
            check_comment(comments[-1])
        except ChangeTimesError as exc:
            raise ChangeTimesError(f"line {n + 1}: {exc}") from exc
        n += 1
    if not any(c.startswith(LICENCE) for c in comments):
        raise ChangeTimesError(f"the comment line '# {LICENCE}' is missing")
    if n >= len(lines) or lines[n] != ",".join(HEADER):
        raise ChangeTimesError(f"line {n + 1}: expected the header {','.join(HEADER)!r}")
    rows: list[ChangeTime] = []
    where: list[str] = []
    for number, line in enumerate(lines[n + 1 :], start=n + 2):
        if not line or line.startswith("#"):
            raise ChangeTimesError(f"line {number}: blank or comment line after the header")
        try:
            fields = next(csv.reader([line], strict=True))
        except csv.Error as exc:
            raise ChangeTimesError(f"line {number}: {exc}") from exc
        if len(fields) != len(HEADER):
            raise ChangeTimesError(f"line {number}: expected {len(HEADER)} fields")
        code, name, seconds = fields
        if not _DIGITS.fullmatch(seconds):
            raise ChangeTimesError(f"line {number}: change_s {seconds[:8]!r} is not a number")
        rows.append(ChangeTime(code, name, int(seconds)))
        where.append(f"line {number}")
    check_rows(rows, where=where)
    return ChangeTimes(tuple(rows), hashlib.sha256(data).hexdigest(), tuple(comments))


def load_change_times(path: Path) -> ChangeTimes:
    """Read and validate the change-times file at ``path``.

    Raises ChangeTimesError (with the path) when it is invalid, OSError when it can't be read."""
    with path.open("rb") as fh:
        data = fh.read(MAX_FILE_BYTES + 1)
    try:
        return parse_change_times(data)
    except ChangeTimesError as exc:
        raise ChangeTimesError(f"{path}: {exc}") from exc


def render_change_times(rows: Iterable[ChangeTime], comments: Sequence[str]) -> bytes:
    """The file's bytes: ``comments`` as ``# `` lines (one must start with ``Licence: CC0 1.0``),
    the header and ``rows`` sorted by code. Raises ChangeTimesError on invalid input."""
    ordered = sorted(rows, key=lambda r: r.code)
    check_rows(ordered)
    out = io.StringIO()
    for line in comments:
        check_comment(line)
        out.write(f"# {line}\n")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(HEADER)
    for r in ordered:
        writer.writerow((r.code, r.name, r.change_s))
    data = out.getvalue().encode("utf-8")
    parse_change_times(data)  # what is written must load
    return data


def diff_change_times(old: Sequence[ChangeTime], new: Sequence[ChangeTime]) -> ChangeTimesDiff:
    before: Mapping[str, ChangeTime] = {r.code: r for r in old}
    after: Mapping[str, ChangeTime] = {r.code: r for r in new}
    diff = ChangeTimesDiff(
        added=[after[c] for c in sorted(after.keys() - before.keys())],
        removed=[before[c] for c in sorted(before.keys() - after.keys())],
    )
    for code in sorted(before.keys() & after.keys()):
        a, b = before[code], after[code]
        if a.change_s != b.change_s:
            diff.changed.append((a, b))
        elif a.name != b.name:
            diff.renamed.append((a, b))
    return diff

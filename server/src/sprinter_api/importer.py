"""Outcome imports parsed record by record (``POST /api/outcomes/import``).

An import file is an ``OutcomeExport`` of up to ``MAX_RECORDS`` records (26 MiB at most). The
file is never parsed into contract objects as a whole:

1. **Structure.** A scan of the bytes (JSON strings skipped whole) finds the top-level
   ``records`` array and the byte span of each element. A file whose structure cannot be read
   is a 422 on ``body``; a second top-level ``records`` key is too.
2. **Header.** The file without its records (the array replaced by ``[]``) is checked against
   ``OutcomeExport``: format version, export time, app version, no unknown keys.
3. **Check.** Each element is checked against ``OutcomeRecord`` on its own (the same JSON
   checks as the whole file would get) and dropped; failures name their places
   (``body.records.<i>.<field>``, at most ``MAX_PROBLEMS`` of them), as a 422.
4. **Write.** The elements are parsed again in chunks of ``IMPORT_CHUNK`` and handed to
   ``OutcomeStore.import_chunks``, which writes each chunk in its own transaction.

So at most one chunk of records exists as objects at a time, next to the request body.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from sprinter_contracts.outcome import MAX_RECORDS, ImportResult, OutcomeExport, OutcomeRecord

from .outcomes import IMPORT_CHUNK, OutcomeStore

_TOKEN = re.compile(rb'"(?:[^"\\]|\\.)*"|[{}\[\],:]', re.DOTALL)
_SPACE = b" \t\r\n"
MAX_PROBLEMS = 1000
"""The most record problems one answer names (the first ones in the file)."""


class Unreadable(Exception):
    """The file's structure could not be read."""


@dataclass(frozen=True, slots=True)
class Layout:
    """Where the records array and each of its elements lie in the file."""

    array: tuple[int, int]
    """From ``[`` to just past ``]``."""
    elements: list[tuple[int, int]]


def layout(raw: bytes) -> Layout:
    """The records array of a top-level JSON object; ``Unreadable`` when there is none, more
    than one, or the structure does not balance."""
    depth = 0
    key: bytes | None = None
    expect_key = False
    array: tuple[int, int] | None = None
    start = -1
    elements: list[tuple[int, int]] = []
    element_start = -1
    found = 0
    last = None
    for match in _TOKEN.finditer(raw):
        token = match.group()
        pos = match.start()
        if token[0:1] == b'"':
            if depth == 1 and expect_key:
                key = token
                expect_key = False
            last = token
            continue
        if token == b":":
            last = token
            continue
        if token in (b"{", b"["):
            if depth == 1 and last == b":" and key == b'"records"' and token == b"[":
                found += 1
                if found > 1:
                    raise Unreadable
                start = pos
                element_start = pos + 1
            if depth == 0 and token == b"{":
                expect_key = True
            depth += 1
        elif token in (b"}", b"]"):
            depth -= 1
            if depth < 0:
                raise Unreadable
            if depth == 1 and start >= 0 and array is None and token == b"]":
                elements.append((element_start, pos))
                array = (start, pos + 1)
        elif token == b",":
            if depth == 1:
                expect_key = True
            elif depth == 2 and start >= 0 and array is None:
                elements.append((element_start, pos))
                element_start = pos + 1
        last = token
    if depth != 0 or array is None:
        raise Unreadable
    if len(elements) == 1 and not raw[elements[0][0] : elements[0][1]].strip(_SPACE):
        elements = []  # an empty array
    return Layout(array, elements)


def _invalid(errors: Sequence[Any], prefix: tuple[Any, ...]) -> RequestValidationError:
    return RequestValidationError([{**e, "loc": (*prefix, *e["loc"])} for e in errors])


def _errors(exc: ValidationError) -> list[Any]:
    return list(exc.errors(include_url=False, include_context=False, include_input=False))


def check(raw: bytes) -> tuple[Layout, list[str]]:
    """The file's layout and its record ids in file order; ``RequestValidationError`` (fields
    only, never values) when the file is not an ``OutcomeExport``."""
    try:
        found = layout(raw)
    except Unreadable:
        raise RequestValidationError(
            [{"type": "json_invalid", "loc": ("body",), "msg": "not an export file"}]
        ) from None
    a, b = found.array
    try:
        OutcomeExport.model_validate_json(raw[:a] + b"[]" + raw[b:])
    except ValidationError as exc:
        raise _invalid(_errors(exc), ("body",)) from None
    if len(found.elements) > MAX_RECORDS:
        raise RequestValidationError(
            [{"type": "too_long", "loc": ("body", "records"), "msg": "too many records"}]
        )
    ids = []
    problems: list[Any] = []
    for i, (start, end) in enumerate(found.elements):
        try:
            ids.append(OutcomeRecord.model_validate_json(raw[start:end]).id)
        except ValidationError as exc:
            problems.extend({**e, "loc": ("body", "records", i, *e["loc"])} for e in _errors(exc))
            if len(problems) >= MAX_PROBLEMS:
                break
    if problems:
        raise RequestValidationError(problems)
    return found, ids


def chunks(raw: bytes, found: Layout) -> Iterator[list[OutcomeRecord]]:
    elements = found.elements
    for i in range(0, len(elements), IMPORT_CHUNK):
        yield [
            OutcomeRecord.model_validate_json(raw[start:end])
            for start, end in elements[i : i + IMPORT_CHUNK]
        ]


def import_file(store: OutcomeStore, account_id: str, raw: bytes) -> ImportResult:
    found, ids = check(raw)
    return store.import_chunks(account_id, ids, chunks(raw, found))

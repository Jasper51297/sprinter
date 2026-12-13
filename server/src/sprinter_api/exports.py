"""Exports streamed page by page: ``GET /api/outcomes/export`` and ``GET /api/account/export``.

The outcome log is read in pages of ``EXPORT_PAGE`` rows (the store's lock held for each page
only); each stored record is checked against its contract and written out, then dropped, so an
export of 20,000 records never holds them all as objects. The answer is the same JSON the
contract would write in one piece. One export runs at a time on the server (``Services
.export_slot``); the slot is given back when the answer ends, also when the client goes away.
A database failure after the answer began cuts the answer short (logged by class only).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import AsyncIterator, Callable, Iterator

from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from sprinter_contracts.outcome import OutcomeDisplay, OutcomeRecord, StoredOutcome

from .outcomes import OutcomeStore

log = logging.getLogger("sprinter.api")
EXPORT_PAGE = 500


def split(whole: str, empty_list: str) -> tuple[bytes, bytes]:
    """``whole`` (a contract's JSON with an empty list at ``empty_list``) as the text before
    and after that list's items."""
    at = whole.index(empty_list) + len(empty_list) - 1
    return whole[:at].encode(), whole[at:].encode()


def record_json(raw: str, display: str | None) -> str | None:
    try:
        return OutcomeRecord.model_validate_json(raw).model_dump_json()
    except ValidationError:
        return None


def stored_json(raw: str, display: str | None) -> str | None:
    try:
        item = StoredOutcome(
            record=OutcomeRecord.model_validate_json(raw),
            display=None if display is None else OutcomeDisplay.model_validate_json(display),
        )
    except ValidationError:
        return None
    return item.model_dump_json()


async def stream(
    store: OutcomeStore,
    account_id: str,
    head: bytes,
    tail: bytes,
    render: Callable[[str, str | None], str | None],
    slot: threading.Lock,
) -> AsyncIterator[bytes]:
    """``head``, the account's records newest first, ``tail``; releases ``slot`` at the end."""
    pages: Iterator[list[tuple[str, str | None]]] = store.record_pages(
        account_id, page=EXPORT_PAGE, newest_first=True
    )

    def next_page() -> bytes | None:
        page = next(pages, None)
        if page is None:
            return None
        items = [text for raw, display in page if (text := render(raw, display)) is not None]
        return ",".join(items).encode()

    try:
        yield head
        first = True
        while True:
            try:
                chunk = await run_in_threadpool(next_page)
            except Exception as exc:  # the answer has begun: it ends here, short
                log.error("export cut short (%s)", type(exc).__name__)
                return
            if chunk is None:
                break
            if chunk:
                yield chunk if first else b"," + chunk
                first = False
        yield tail
    finally:
        slot.release()

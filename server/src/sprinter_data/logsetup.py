"""Logging for the server processes: technical events only (CLAUDE.md rule 9).

httpx and httpx2 log every request URL *including the query string* at INFO. For NS that would
put train numbers and dates (i.e. journeys) in the logs, and uvicorn's access log records query
strings too, so the ``httpx``, ``httpcore``, ``httpx2``, ``httpcore2`` and ``uvicorn.access``
loggers are capped at WARNING. httpx2 is the client of Starlette's test client; the server's
own upstream calls use httpx.
"""

from __future__ import annotations

import logging

QUIET_LOGGERS = ("httpx", "httpcore", "httpx2", "httpcore2", "uvicorn.access")


def quiet_third_party() -> None:
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


def configure_logging(level: int = logging.INFO) -> None:
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    quiet_third_party()

"""Logging for the server processes: technical events only (CLAUDE.md rule 9).

httpx logs every request URL *including the query string* at INFO. For NS that would put train
numbers and dates (i.e. journeys) in the logs, and uvicorn's access log records query strings
too, so the ``httpx``, ``httpcore`` and ``uvicorn.access`` loggers are capped at WARNING.
"""

from __future__ import annotations

import logging

QUIET_LOGGERS = ("httpx", "httpcore", "uvicorn.access")


def quiet_third_party() -> None:
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


def configure_logging(level: int = logging.INFO) -> None:
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    quiet_third_party()

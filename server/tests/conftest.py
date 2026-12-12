"""Shared test setup.

The API answers every unhandled exception with a contentless 500 and logs one ERROR line on the
``sprinter.api`` logger, of the form "... failed (ExceptionClass)". A test that ignores the
status code would not notice such a crash, so every test fails when that logger records such a
line, unless the test is marked ``allows_server_errors`` because the error is what it checks.
Other ERROR lines (for example a missing token hash) are expected behaviour and are not counted.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest


class _ErrorRecorder(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.ERROR)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        if "failed (%s)" in str(record.msg):
            self.messages.append(record.getMessage())


@pytest.fixture(autouse=True)
def _fail_on_server_errors(request: pytest.FixtureRequest) -> Iterator[None]:
    recorder = _ErrorRecorder()
    logger = logging.getLogger("sprinter.api")
    logger.addHandler(recorder)
    try:
        yield
    finally:
        logger.removeHandler(recorder)
    if recorder.messages and request.node.get_closest_marker("allows_server_errors") is None:
        pytest.fail(f"the API logged unhandled errors: {recorder.messages}")

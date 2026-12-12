"""Error answers of the API: an ``ApiError`` body (``sprinter_contracts.search``) with a status.

Messages name what is wrong, never the submitted values (station ids, trips, outcome contents).
"""

from __future__ import annotations

from typing import Any

from fastapi.responses import JSONResponse

from sprinter_contracts.search import ErrorCode


class ApiProblem(Exception):
    """Raised by route code; the app turns it into a JSON error answer."""

    def __init__(
        self, status: int, code: ErrorCode, detail: str, *, retry_after_s: int | None = None
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.retry_after_s = retry_after_s


def error_response(
    status: int,
    detail: str,
    *,
    code: ErrorCode | None = None,
    fields: list[str] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {"detail": detail}
    if code is not None:
        body["code"] = code
    if fields is not None:
        body["fields"] = fields
    return JSONResponse(body, status_code=status, headers=headers)


def problem_response(problem: ApiProblem) -> JSONResponse:
    headers = None if problem.retry_after_s is None else {"Retry-After": str(problem.retry_after_s)}
    return error_response(problem.status, problem.detail, code=problem.code, headers=headers)

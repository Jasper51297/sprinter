"""Error answers of the API: an ``ApiError`` body (``sprinter_contracts.search``) with a status.

Messages name what is wrong, never the submitted values (station ids, trips, outcome contents).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from fastapi.responses import JSONResponse
from pydantic import BaseModel

from sprinter_contracts.search import ErrorCode


class ApiProblem(Exception):
    """Raised by route code; the app turns it into a JSON error answer."""

    def __init__(
        self,
        status: int,
        code: ErrorCode,
        detail: str,
        *,
        retry_after_s: int | None = None,
        fields: list[str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.retry_after_s = retry_after_s
        self.fields = fields
        """The request fields the refusal names (``ApiError.fields``), never their values."""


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
    return error_response(
        problem.status, problem.detail, code=problem.code, fields=problem.fields, headers=headers
    )


LOCATIONS = frozenset({"body", "path", "query", "header"})


def schema_names(models: Iterable[type[BaseModel]], params: Iterable[str] = ()) -> frozenset[str]:
    """Every property name (and alias) the models' JSON Schemas declare, plus ``params``: the
    path segments a validation error may report."""
    names: set[str] = set(LOCATIONS) | set(params)

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            properties = node.get("properties")
            if isinstance(properties, dict):
                names.update(str(k) for k in properties)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    for model in models:
        for by_alias in (True, False):
            walk(model.model_json_schema(by_alias=by_alias))
    return frozenset(names)


def field_path(loc: Sequence[Any], known: frozenset[str]) -> str:
    """A validation error's location as ``a.b.0.c``, cut at the first segment that is neither a
    list index nor a name from the schema: a dictionary key or an unknown field chosen by the
    caller is never echoed."""
    parts: list[str] = []
    for segment in loc:
        if isinstance(segment, int) and not isinstance(segment, bool):
            parts.append(str(segment))
        elif isinstance(segment, str) and segment in known:
            parts.append(segment)
        else:
            break
    return ".".join(parts) or "body"

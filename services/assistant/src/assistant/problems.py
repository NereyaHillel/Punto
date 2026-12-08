"""RFC 9457 problem details: every assistant error is application/problem+json.

Body: {type, title, status, detail, instance, code}; validation adds `errors`.
`code` is the stable value clients switch on (CLAUDE.md, spec §4 "Errors").
"""

import logging
from http import HTTPStatus
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_MEDIA_TYPE = "application/problem+json"

type ProblemCode = Literal["VALIDATION", "NOT_FOUND", "UNAVAILABLE", "INTERNAL"]

log = logging.getLogger(__name__)


class ProblemBody(BaseModel):
    """The error body, as published in the OpenAPI contract (components.schemas.Problem)."""

    type: str
    title: str
    status: int
    detail: str | None
    instance: str
    code: ProblemCode
    errors: list[dict[str, Any]] | None = None


def _problem_response_doc(description: str) -> dict[str, Any]:
    schema = {"$ref": "#/components/schemas/Problem"}
    return {"description": description, "content": {PROBLEM_MEDIA_TYPE: {"schema": schema}}}


# Declared on every /v1 router, so the contract shows problem+json (not FastAPI's
# default HTTPValidationError) for the errors every endpoint can return.
PROBLEM_RESPONSES: dict[int | str, dict[str, Any]] = {
    422: _problem_response_doc("Invalid request (code VALIDATION)"),
    503: _problem_response_doc("A service it needs is unavailable (code UNAVAILABLE)"),
}
NOT_FOUND_RESPONSE: dict[int | str, dict[str, Any]] = {
    404: _problem_response_doc("No such resource (code NOT_FOUND)")
}


class Problem(Exception):
    def __init__(self, code: ProblemCode, status: int, detail: str | None = None) -> None:
        super().__init__(detail or code)
        self.code = code
        self.status = status
        self.detail = detail


def problem_response(
    request: Request,
    code: ProblemCode,
    status: int,
    detail: str | None = None,
    **extra: Any,
) -> JSONResponse:
    body = {
        "type": "about:blank",
        "title": HTTPStatus(status).phrase,
        "status": status,
        "detail": detail,
        "instance": request.url.path,
        "code": code,
        **extra,
    }
    return JSONResponse(body, status_code=status, media_type=PROBLEM_MEDIA_TYPE)


def _code_for_status(status: int) -> ProblemCode:
    if status == 404:
        return "NOT_FOUND"
    if status == 503:
        return "UNAVAILABLE"
    return "VALIDATION" if status < 500 else "INTERNAL"


async def _on_problem(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, Problem)
    return problem_response(request, exc.code, exc.status, exc.detail)


async def _on_validation(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    errors = [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]
    return problem_response(request, "VALIDATION", 422, "Request is not valid", errors=errors)


async def _on_http(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    response = problem_response(request, _code_for_status(exc.status_code), exc.status_code)
    if exc.headers:
        response.headers.update(exc.headers)
    return response


async def _on_unexpected(request: Request, exc: Exception) -> JSONResponse:
    log.exception("Unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
    return problem_response(request, "INTERNAL", 500, "Internal error")


def install_problem_schema(app: FastAPI) -> None:
    """Add the Problem schema that PROBLEM_RESPONSES refers to to the app's OpenAPI."""
    generate = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            schema = generate()
            schemas = schema.setdefault("components", {}).setdefault("schemas", {})
            schemas["Problem"] = ProblemBody.model_json_schema()
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]


def install_problem_handlers(app: FastAPI) -> None:
    app.add_exception_handler(Problem, _on_problem)
    app.add_exception_handler(RequestValidationError, _on_validation)
    app.add_exception_handler(StarletteHTTPException, _on_http)
    app.add_exception_handler(Exception, _on_unexpected)

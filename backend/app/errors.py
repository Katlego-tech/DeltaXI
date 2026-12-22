"""One body for every error, whoever raised it."""

import logging
from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import InterfaceError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.schemas import ErrorDetail, ErrorResponse

logger = logging.getLogger(__name__)

# What SQLAlchemy raises when the database cannot be reached or drops the connection.
DATABASE_UNREACHABLE = (OperationalError, InterfaceError)


class ApiJSONResponse(JSONResponse):
    media_type = "application/json; charset=utf-8"


class ApiError(Exception):
    """An error an endpoint answers with on purpose."""

    def __init__(
        self,
        code: str,
        status: int,
        message: str,
        details: dict[str, Any],
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message
        self.details = details
        self.headers = headers


def error_response(
    code: str,
    status: int,
    message: str,
    details: dict[str, Any],
    headers: Mapping[str, str] | None = None,
) -> Response:
    body = ErrorResponse(error=ErrorDetail(code=code, message=message, details=details))
    return ApiJSONResponse(body.model_dump(mode="json"), status_code=status, headers=headers)


async def _handle_unexpected(request: Request, call_next: RequestResponseEndpoint) -> Response:
    """Answer an unhandled exception from inside the CORS layer, so a browser can read the body."""
    try:
        return await call_next(request)
    except Exception:
        logger.exception("unhandled exception on %s %s", request.method, request.url.path)
        return error_response("internal_error", 500, "unexpected server error", {})


def install_error_handling(app: FastAPI) -> None:
    """Call before adding the CORS middleware: the last middleware added is the outermost."""
    app.add_middleware(BaseHTTPMiddleware, dispatch=_handle_unexpected)

    @app.exception_handler(ApiError)
    async def handle_api_error(request: Request, exc: ApiError) -> Response:
        return error_response(exc.code, exc.status, exc.message, exc.details, exc.headers)

    @app.exception_handler(HTTPException)
    @app.exception_handler(StarletteHTTPException)
    async def handle_routing_error(request: Request, exc: StarletteHTTPException) -> Response:
        path = request.url.path
        if exc.status_code == 404:
            return error_response("not_found", 404, f"no such route: {path}", {"path": path})
        if exc.status_code == 405:
            message = f"{request.method} is not allowed, only GET"
            details = {"allowed": ["GET"]}
            return error_response("method_not_allowed", 405, message, details, exc.headers)
        raise exc  # endpoints raise ApiError, so anything else is a bug: internal_error

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> Response:
        problems = [
            {"param": str(error["loc"][-1]), "location": error["loc"][0], "message": error["msg"]}
            for error in exc.errors()
        ]
        message = "; ".join(f"{problem['param']}: {problem['message']}" for problem in problems)
        return error_response("validation_error", 422, message, {"errors": problems})

    @app.exception_handler(OperationalError)
    @app.exception_handler(InterfaceError)
    async def handle_database_error(request: Request, exc: Exception) -> Response:
        logger.warning("database unavailable: %s", exc)
        return error_response("db_unavailable", 503, "the database cannot be reached", {})

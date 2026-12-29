from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import (
    DisconnectionError,
    IntegrityError,
    InterfaceError,
    OperationalError,
    SQLAlchemyError,
    TimeoutError as SATimeoutError,
)

logger = logging.getLogger(__name__)

_TRANSIENT_DB_ERRORS = (OperationalError, InterfaceError, DisconnectionError, SATimeoutError)


class AppError(Exception):
    """Domain or validation error surfaced as structured JSON."""

    def __init__(self, code: str, message: str, *, status_code: int = 400, detail: object = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.detail = detail


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def register_exception_handlers(app: FastAPI) -> None:
    """Attach uniform error handlers to the FastAPI instance."""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": exc.message, "detail": exc.detail,
                     "request_id": _request_id(request)},
        )

    @app.exception_handler(ValueError)
    async def handle_value_error(request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"code": "VALIDATION_ERROR", "message": str(exc), "detail": None,
                     "request_id": _request_id(request)},
        )

    @app.exception_handler(IntegrityError)
    async def handle_integrity_error(request: Request, exc: IntegrityError) -> JSONResponse:
        # A constraint violation is the caller's problem, not an outage. Mapping
        # it to 503 makes clients retry a request that can never succeed and
        # hides the real cause from the operator.
        logger.warning("Constraint violation on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=409,
            content={"code": "DATA_CONFLICT", "message": "数据已存在或与现有记录冲突，请刷新后重试", "detail": None,
                     "request_id": _request_id(request)},
        )

    @app.exception_handler(SQLAlchemyError)
    async def handle_database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        # Never leak SQL text, parameters or connection details to a public client.
        # Only transient connection/pool failures warrant 503 (which triggers client GET retry).
        # SQL/schema/data bugs (ProgrammingError, DataError, etc.) must return 500 so clients
        # do not blindly retry broken queries and operators immediately see the real failure class.
        if isinstance(exc, _TRANSIENT_DB_ERRORS):
            logger.exception("Database unavailable on %s %s", request.method, request.url.path)
            return JSONResponse(
                status_code=503,
                content={"code": "DATABASE_UNAVAILABLE", "message": "数据库连接异常，请稍后重试", "detail": None,
                         "request_id": _request_id(request)},
            )
        logger.exception("Database query error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"code": "INTERNAL_ERROR", "message": "服务内部查询异常，请稍后重试或联系管理员", "detail": None,
                     "request_id": _request_id(request)},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        # Last-resort guard: an unhandled error must still return structured JSON
        # instead of Starlette's plain-text 500.
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"code": "INTERNAL_ERROR", "message": "服务内部错误，请稍后重试或联系管理员", "detail": None,
                     "request_id": _request_id(request)},
        )

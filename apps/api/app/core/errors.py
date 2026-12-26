"""Uniform error model so the frontend never has to guess at a response shape."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.licensing import LicenseError
from app.core.security import TokenError, WeakPasswordError


class AppError(Exception):
    """Base application error carrying an HTTP status and a stable machine code."""

    status_code: int = status.HTTP_400_BAD_REQUEST
    code: str = "app_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        detail: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if status_code:
            self.status_code = status_code
        self.detail = detail


class NotFound(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"


class BadRequest(AppError):
    """Malformed client input.

    Distinct from :class:`TenantRequired`, which means "no tenant was selected". Conflating the two
    produced a genuinely misleading response: a caller who supplied ``X-Tenant-Id`` with a
    non-existent tenant was told to "select a tenant with the X-Tenant-Id header", which they had
    already done.
    """

    status_code = status.HTTP_400_BAD_REQUEST
    code = "bad_request"


class Conflict(AppError):
    status_code = status.HTTP_409_CONFLICT
    code = "conflict"


class Forbidden(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "forbidden"


class Unauthorized(AppError):
    status_code = status.HTTP_401_UNAUTHORIZED
    code = "unauthorized"


class TenantRequired(AppError):
    status_code = status.HTTP_400_BAD_REQUEST
    code = "tenant_required"


class QuotaExceeded(AppError):
    status_code = status.HTTP_402_PAYMENT_REQUIRED
    code = "quota_exceeded"


class HardwareInsufficient(AppError):
    """The requested model/feature does not fit this machine (ADR-008)."""

    status_code = status.HTTP_409_CONFLICT
    code = "hardware_insufficient"


class ComplianceBlocked(AppError):
    """A compliance policy refused the action — e.g. calling hours or DNC (spec §36)."""

    status_code = status.HTTP_403_FORBIDDEN
    code = "compliance_blocked"


def _payload(code: str, message: str, detail: Any = None, request_id: str | None = None) -> dict:
    body: dict[str, Any] = {"error": {"code": code, "message": message}}
    if detail is not None:
        body["error"]["detail"] = detail
    if request_id:
        body["error"]["request_id"] = request_id
    return body


def register_exception_handlers(app: FastAPI) -> None:
    from app.core.logging import request_id_var

    @app.exception_handler(AppError)
    async def _app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_payload(exc.code, exc.message, exc.detail, request_id_var.get()),
        )

    @app.exception_handler(LicenseError)
    async def _license_error(_request: Request, exc: LicenseError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_451_UNAVAILABLE_FOR_LEGAL_REASONS,
            content=_payload("license_blocked", str(exc), request_id=request_id_var.get()),
        )

    @app.exception_handler(WeakPasswordError)
    async def _weak_password(_request: Request, exc: WeakPasswordError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=_payload("weak_password", str(exc), request_id=request_id_var.get()),
        )

    @app.exception_handler(TokenError)
    async def _token_error(_request: Request, exc: TokenError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content=_payload("invalid_token", str(exc), request_id=request_id_var.get()),
        )

    @app.exception_handler(RequestValidationError)
    async def _validation(_request: Request, exc: RequestValidationError) -> JSONResponse:
        # ``ctx`` values raised from validators can be exception OBJECTS; they
        # must be strings before this payload reaches JSONResponse.
        errors = exc.errors()
        for error in errors:
            ctx = error.get("ctx")
            if isinstance(ctx, dict):
                for key, value in list(ctx.items()):
                    if not isinstance(value, (str, int, float, bool, type(None))):
                        ctx[key] = str(value)
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=_payload(
                "validation_error",
                "request validation failed",
                detail=errors,
                request_id=request_id_var.get(),
            ),
        )

    @app.exception_handler(IntegrityError)
    async def _integrity(_request: Request, exc: IntegrityError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content=_payload(
                "integrity_error",
                "a unique or foreign-key constraint was violated",
                detail=str(exc.orig) if exc.orig else None,
                request_id=request_id_var.get(),
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_payload(
                f"http_{exc.status_code}", str(exc.detail), request_id=request_id_var.get()
            ),
        )

"""FastAPI application factory.

Startup order matters and is deliberate:

1. Configure logging first so every later step is observable.
2. Refuse to boot on an unsafe production configuration (weak secret, missing encryption key).
3. Create the schema. On SQLite this is ``create_all``; on PostgreSQL the operator runs Alembic.
4. Seed reference data (plans, model catalogue, voices, feature flags) — idempotent.
5. Log the capability summary, so the operator sees immediately what this machine can and cannot
   do rather than discovering it when a call fails.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.router import api_router
from app.core.config import settings
from app.core.errors import register_exception_handlers
from app.core.hardware import detect_hardware, summary_line
from app.core.logging import configure_logging, get_logger, request_id_var
from app.db.session import check_database, dispose_engine, init_models

logger = get_logger(__name__)

VERSION = "0.1.0"


def _assert_safe_configuration() -> None:
    """Refuse to start in a configuration that would be unsafe in production."""
    problems: list[str] = []

    if settings.environment == "production":
        if not settings.secret_key or len(settings.secret_key) < 32:
            problems.append(
                "SECRET_KEY must be set to at least 32 characters in production "
                "(it signs JWTs and webhook HMACs)"
            )
        if not settings.secrets_encryption_key:
            problems.append(
                "SECRETS_ENCRYPTION_KEY must be set in production "
                "(it encrypts provider credentials at rest)"
            )
        if settings.development_mode and settings.commercial_mode:
            problems.append(
                "DEVELOPMENT_MODE and COMMERCIAL_MODE cannot both be true: non-commercial "
                "components must never be reachable in a commercial deployment"
            )
        if "*" in settings.cors_origins:
            problems.append("CORS must not allow '*' in production")

    if problems:
        for problem in problems:
            logger.error("unsafe configuration", extra={"problem": problem})
        raise RuntimeError(
            "refusing to start with an unsafe configuration:\n  - " + "\n  - ".join(problems)
        )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    logger.info(
        "starting",
        extra={
            "version": VERSION,
            "environment": settings.environment,
            "profile": settings.deploy_profile,
            "development_mode": settings.development_mode,
            "commercial_mode": settings.commercial_mode,
        },
    )

    _assert_safe_configuration()

    hardware = detect_hardware()
    logger.info(
        "hardware detected", extra={"summary": summary_line(), "profile": hardware.profile.value}
    )

    try:
        await init_models()
        ok, detail = await check_database()
        logger.info("database ready", extra={"ok": ok, "detail": detail})
    except Exception as exc:
        logger.error("database initialisation failed", extra={"error": str(exc)})
        raise

    try:
        from app.db.session import session_scope
        from app.services.seed import seed_all

        async with session_scope() as db:
            created = await seed_all(db)
        logger.info("reference data ready", extra=created)
    except Exception as exc:
        # Seeding failing must not stop the API: a read-only or partially migrated database should
        # still serve health and diagnostics.
        logger.warning("seeding failed", extra={"error": str(exc)})

    try:
        from app.services.channel_config import overlay_whatsapp_settings

        async with session_scope() as db:
            loaded = await overlay_whatsapp_settings(db)
        if loaded:
            logger.info("whatsapp channel settings overlaid from saved configuration")
    except Exception as exc:
        logger.warning("whatsapp channel overlay failed", extra={"error": str(exc)})

    try:
        from app.services.tool_catalogue import get_tool_registry

        stats = get_tool_registry().stats()
        logger.info("tool registry ready", extra=stats)
    except Exception as exc:
        logger.error("tool registry failed to load", extra={"error": str(exc)})

    for reason in hardware.warnings:
        logger.warning("capability limitation", extra={"reason": reason})
    if not settings.livekit_enabled:
        logger.warning(
            "voice transport unavailable",
            extra={
                "reason": (
                    "LIVEKIT_ENABLED is false: browser and SIP audio are disabled. Text-mode agent "
                    "testing, knowledge, campaigns, compliance and evaluations all remain available."
                )
            },
        )

    logger.info("startup complete", extra={"docs": "/docs", "api": "/api/v1"})
    yield

    logger.info("shutting down")
    # Stop the persistent Piper worker (opt-in mode) before tearing down the engine:
    # kill the child process and remove its private temp WAVs. Never fails shutdown.
    try:
        from provider_sdk.builtin.piper_worker import shutdown_piper_workers

        await shutdown_piper_workers()
    except Exception as exc:
        logger.warning("piper worker shutdown failed", extra={"error": str(exc)})
    await dispose_engine()


def create_app() -> FastAPI:
    app = FastAPI(
        title="AI Call Agent Platform",
        description=(
            "Self-hosted, multi-tenant, multilingual AI call agent platform. "
            "German, Albanian and English. Zero paid AI APIs by default."
        ),
        version=VERSION,
        lifespan=lifespan,
        # Was `"/docs" if environment != "production" else "/docs"` — both branches identical, so
        # docs were always served. The intent was clearly to hide them in production; this
        # implements that (see Settings.expose_api_docs).
        docs_url="/docs" if settings.expose_api_docs else None,
        redoc_url="/redoc" if settings.expose_api_docs else None,
        openapi_url="/openapi.json" if settings.expose_api_docs else None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["X-Request-Id", "X-Process-Time-Ms"],
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        """Attach a request id and timing to every request, and echo them back."""
        request_id = request.headers.get("X-Request-Id") or uuid.uuid4().hex
        request_id_var.set(request_id)
        started = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - started) * 1000
        response.headers["X-Request-Id"] = request_id
        response.headers["X-Process-Time-Ms"] = f"{elapsed_ms:.1f}"
        if elapsed_ms > 2000:
            logger.warning(
                "slow request",
                extra={
                    "path": request.url.path,
                    "method": request.method,
                    "elapsed_ms": round(elapsed_ms, 1),
                },
            )
        return response

    register_exception_handlers(app)

    app.include_router(api_router, prefix="/api/v1")

    @app.get("/", tags=["meta"])
    async def root() -> dict[str, object]:
        """Landing payload. Points at the real endpoints rather than duplicating them."""
        return {
            "name": "AI Call Agent Platform",
            "version": VERSION,
            "environment": settings.environment,
            "profile": settings.deploy_profile,
            "docs": "/docs",
            "openapi": "/openapi.json",
            "health": "/api/v1/system/health",
            "capabilities": "/api/v1/system/capabilities",
            "hardware": "/api/v1/system/hardware",
            "note": (
                "Endpoints under /api/v1 require authentication. Run GET /api/v1/auth/setup-status "
                "to see whether the first administrator has been created yet."
            ),
        }

    @app.get("/healthz", tags=["meta"])
    async def healthz() -> JSONResponse:
        """Kubernetes-style liveness probe. No authentication, no database access."""
        return JSONResponse({"status": "ok", "version": VERSION})

    @app.get("/readyz", tags=["meta"])
    async def readyz() -> JSONResponse:
        """Readiness probe. Checks the database, because that is the only hard dependency."""
        ok, detail = await check_database()
        return JSONResponse(
            {"status": "ready" if ok else "not_ready", "database": detail},
            status_code=200 if ok else 503,
        )

    return app


app = create_app()

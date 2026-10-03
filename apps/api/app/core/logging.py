"""Structured logging with correlation IDs (spec §34).

Every log line carries ``request_id``, and — when available — ``tenant_id`` and ``call_id``, so a
support engineer can reconstruct exactly what happened on one call across the API and the worker.
"""

from __future__ import annotations

import contextvars
import logging
import sys
import uuid
from typing import Any

import structlog

from app.core.config import settings

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
tenant_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("tenant_id", default="-")
call_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("call_id", default="-")
user_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("user_id", default="-")


def new_request_id() -> str:
    rid = uuid.uuid4().hex[:16]
    request_id_var.set(rid)
    return rid


def _inject_context(_logger: Any, _method: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    event_dict.setdefault("request_id", request_id_var.get())
    for key, var in (
        ("tenant_id", tenant_id_var),
        ("call_id", call_id_var),
        ("user_id", user_id_var),
    ):
        value = var.get()
        if value and value != "-":
            event_dict.setdefault(key, value)
    return event_dict


def _add_logger_name(_logger: Any, _method: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    """Attach the logger name without assuming the logger object has a ``.name``.

    ``structlog.stdlib.add_logger_name`` requires a stdlib logger. We use
    ``PrintLoggerFactory``, whose loggers have no ``name`` attribute, so that processor raises.
    This version checks both the stdlib record and the logger object, and uses ``setdefault`` so an
    explicitly bound name (from :func:`get_logger`) always wins.
    """
    record = event_dict.get("_record")
    if record is not None and getattr(record, "name", None):
        event_dict.setdefault("logger", record.name)
    else:
        name = getattr(_logger, "name", None)
        if name:
            event_dict.setdefault("logger", name)
    return event_dict


def configure_logging() -> None:
    level = getattr(logging, settings.log_level.upper(), logging.INFO)

    shared_processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        _add_logger_name,
        _inject_context,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    renderer: Any = (
        structlog.processors.JSONRenderer()
        if settings.log_json
        else structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty())
    )

    structlog.configure(
        processors=[*shared_processors, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )

    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=level,
        force=True,
    )
    # Quiet the noisy ones.
    for noisy in ("uvicorn.access", "httpx", "httpcore", "multipart"):
        logging.getLogger(noisy).setLevel(max(level, logging.WARNING))


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    """Return a bound logger.

    The name is attached as an explicit ``logger`` key rather than relying on the logger factory to
    carry it, so the name survives regardless of which factory is configured.
    """
    logger = structlog.get_logger()
    if name:
        logger = logger.bind(logger=name)
    return logger

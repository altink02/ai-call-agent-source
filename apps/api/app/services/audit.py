"""Audit logging helper (spec §22, §24, §44)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import request_id_var
from app.core.security import mask_secret
from app.models.audit import AuditAction, AuditLog

#: Field names whose values are never written to the audit log in the clear.
SECRET_FIELDS: frozenset[str] = frozenset(
    {
        "password",
        "new_password",
        "current_password",
        "api_key",
        "key",
        "secret",
        "encrypted_value",
        "auth_password",
        "auth_password_encrypted",
        "secret_encrypted",
        "totp_secret",
        "totp_secret_encrypted",
        "access_token",
        "refresh_token",
        "token",
        "credential",
        "client_secret",
        "private_key",
    }
)


def scrub(payload: dict[str, Any] | None) -> dict[str, Any]:
    """Replace secret-looking values with a mask before persisting a diff."""
    if not payload:
        return {}
    cleaned: dict[str, Any] = {}
    for key, value in payload.items():
        lowered = key.lower()
        if any(fragment in lowered for fragment in SECRET_FIELDS):
            cleaned[key] = mask_secret(str(value)) if value else ""
        elif isinstance(value, dict):
            cleaned[key] = scrub(value)
        elif isinstance(value, uuid.UUID):
            cleaned[key] = str(value)
        elif isinstance(value, (str, int, float, bool, type(None), list)):
            cleaned[key] = value
        else:
            cleaned[key] = str(value)
    return cleaned


def diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Field-level diff, secrets already masked."""
    changes: dict[str, dict[str, Any]] = {}
    for key, new_value in after.items():
        old_value = before.get(key)
        if old_value != new_value:
            changes[key] = {
                "from": scrub({key: old_value})[key],
                "to": scrub({key: new_value})[key],
            }
    return changes


async def record(
    db: AsyncSession,
    *,
    action: AuditAction,
    resource_type: str,
    resource_id: str | uuid.UUID | None = None,
    tenant_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID | None = None,
    actor_email: str | None = None,
    actor_type: str = "user",
    description: str = "",
    changes: dict[str, Any] | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
    success: bool = True,
) -> AuditLog:
    """Append an audit row. Callers should not commit; the request scope does."""
    entry = AuditLog(
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        actor_email=actor_email,
        actor_type=actor_type,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id) if resource_id else None,
        description=description,
        changes=scrub(changes),
        ip_address=ip_address,
        user_agent=(user_agent or "")[:400] or None,
        request_id=request_id_var.get(),
        success=success,
    )
    db.add(entry)
    return entry

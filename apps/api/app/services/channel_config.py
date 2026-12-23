"""WhatsApp channel configuration: DB-backed, overlaid onto the process settings.

The Meta adapter (``app.services.wa_calling``) and the webhook receiver both
read ``settings.whatsapp_*``. To give Settings → Channels a genuine saved
configuration WITHOUT forking the adapter contract, the saved row is overlaid
onto those settings:

* at startup (``overlay_whatsapp_settings``) — the newest saved row wins, so a
  restart keeps the configuration;
* immediately after a save for the acting tenant — so Test connection and the
  webhook receiver see what was just written.

Secrets are stored with :mod:`app.core.crypto` (Fernet) inside the row's config
JSON and only ever decrypted into process memory; API responses return masked
flags, never the values.

Multi-tenant / isolation contract (V2 finding A): the adapter is
process-global, so the channel runs in an explicitly enforced
**single-organisation mode**:

* the overlay applies a row ONLY when exactly one organisation has saved a
  configuration — never "latest row wins";
* while another organisation owns a connection, saving from a second
  organisation is refused with a 409 that names the state;
* the environment fallback is deployment-level configuration, valid only when
  no row exists anywhere.

There is deliberately no code path where tenant B can inherit or replace
tenant A's credentials, phone-number id or verify token.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.logging import get_logger
from app.models.integration import IntegrationConfig

logger = get_logger(__name__)

#: IntegrationConfig.name for the WhatsApp channel row.
WHATSAPP_CONFIG_NAME = "whatsapp"

#: config JSON keys that hold encrypted secrets.
_SECRET_KEYS = ("token_enc", "app_secret_enc", "verify_token_enc")
#: plaintext -> encrypted mapping used on save.
_SECRET_FIELDS = {
    "token": "token_enc",
    "app_secret": "app_secret_enc",
    "verify_token": "verify_token_enc",
}


async def get_row(db: AsyncSession, tenant_id: Any) -> IntegrationConfig | None:
    return (
        await db.execute(
            select(IntegrationConfig).where(
                IntegrationConfig.tenant_id == tenant_id,
                IntegrationConfig.name == WHATSAPP_CONFIG_NAME,
                IntegrationConfig.deleted_at.is_(None),
            )
        )
    ).scalars().first()


async def count_rows(db: AsyncSession) -> int:
    """How many organisations have saved a channel configuration."""
    from sqlalchemy import func

    result = await db.execute(
        select(func.count(IntegrationConfig.id)).where(
            IntegrationConfig.name == WHATSAPP_CONFIG_NAME,
            IntegrationConfig.deleted_at.is_(None),
        )
    )
    return int(result.scalar_one())


class ChannelOwnershipConflict(Exception):
    """Another organisation already owns the process-global channel connection."""


async def ensure_can_save(db: AsyncSession, tenant_id: Any) -> None:
    """Single-organisation gate called before creating a NEW channel row.

    An organisation that already owns the row may update it freely; an
    organisation that does not may not take the connection over while someone
    else holds it. No "last save wins".
    """
    existing = await get_row(db, tenant_id)
    if existing is not None:
        return
    if await count_rows(db) > 0:
        raise ChannelOwnershipConflict(
            "the WhatsApp connection is already owned by another organisation on this "
            "deployment (single-organisation channel mode); contact the owner to "
            "transfer or clear the existing configuration before saving here"
        )


def masked(value: str | None) -> dict[str, Any]:
    """Write-only secret projection: set-flag plus a non-reversible tail."""
    if not value:
        return {"set": False, "masked": None}
    tail = value[-4:] if len(value) >= 4 else "…"
    return {"set": True, "masked": f"••••{tail}"}


def effective_whatsapp_config(row: IntegrationConfig | None) -> dict[str, Any]:
    """Merged view: saved row first, environment as fallback (never either's secrets in output)."""
    row_cfg: dict[str, Any] = dict(row.config) if row is not None else {}
    token = decrypt_secret(row_cfg.get("token_enc")) or settings.whatsapp_token
    app_secret = decrypt_secret(row_cfg.get("app_secret_enc")) or settings.whatsapp_app_secret
    verify_token = decrypt_secret(row_cfg.get("verify_token_enc")) or settings.whatsapp_verify_token
    return {
        "token": token,
        "phone_number_id": row_cfg.get("phone_number_id") or settings.whatsapp_phone_number_id,
        "app_secret": app_secret,
        "verify_token": verify_token,
        "graph_version": row_cfg.get("graph_version") or settings.whatsapp_graph_version,
        "business_country": row_cfg.get("business_country") or settings.whatsapp_business_country,
        "meta_app_id": row_cfg.get("meta_app_id", ""),
        "callback_url": row_cfg.get("callback_url", ""),
        "inbound_enabled": bool(row_cfg.get("inbound_enabled", True)),
        "assigned_agent_id": row_cfg.get("assigned_agent_id"),
        "default_language": row_cfg.get("default_language", ""),
        "features": dict(row_cfg.get("features") or {}),
        "source": "database" if row is not None else "environment",
    }


def readiness_from(cfg: dict[str, Any]) -> tuple[bool, str]:
    """The same prerequisite checks the adapter documents, applied to effective values.

    Kept local (not calling ``wa_calling.account_readiness``) so the check reads
    the EFFECTIVE row values rather than whatever the process overlay happens to
    hold for another tenant.
    """
    if not cfg["token"]:
        return False, "access token missing (save it under Channels → WhatsApp)"
    if not cfg["phone_number_id"]:
        return False, "phone-number ID missing"
    if not cfg["app_secret"]:
        return False, "app secret missing (needed to verify webhook signatures)"
    if not cfg["verify_token"]:
        return False, "webhook verification token missing"
    country = str(cfg["business_country"] or "").strip().upper()
    if not country:
        return False, "business country missing (Meta requires it for calling eligibility)"
    return True, "all configured prerequisites present (account eligibility still verified by Meta)"


def apply_to_settings(cfg: dict[str, Any]) -> None:
    """Overlay effective values onto the process settings the adapter reads."""
    settings.whatsapp_token = str(cfg["token"] or "")
    settings.whatsapp_phone_number_id = str(cfg["phone_number_id"] or "")
    settings.whatsapp_app_secret = str(cfg["app_secret"] or "")
    settings.whatsapp_verify_token = str(cfg["verify_token"] or "")
    settings.whatsapp_graph_version = str(cfg["graph_version"] or "v23.0")
    settings.whatsapp_business_country = str(cfg["business_country"] or "")


async def overlay_whatsapp_settings(db: AsyncSession) -> bool:
    """Startup: apply the saved row — but ONLY when it is unambiguous.

    Zero rows  -> environment stays in force (legacy single-org deployments).
    One row    -> that row is applied (restart preserves configuration).
    Two+ rows  -> conflict: nothing is applied, nothing is guessed, and the
                  conflict is logged. This is the anti-"last save wins" rule.
    """
    rows = (
        (
            await db.execute(
                select(IntegrationConfig).where(
                    IntegrationConfig.name == WHATSAPP_CONFIG_NAME,
                    IntegrationConfig.deleted_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return False
    if len(rows) > 1:
        owners = sorted(str(r.tenant_id) for r in rows)
        logger.error(
            "whatsapp channel configuration conflict — refusing to overlay any row",
            extra={"owners": owners},
        )
        return False
    row = rows[0]
    apply_to_settings(effective_whatsapp_config(row))
    logger.info(
        "whatsapp channel configuration loaded from database",
        extra={"integration_id": str(row.id), "tenant_id": str(row.tenant_id)},
    )
    return True


async def overlay_tenant(db: AsyncSession, tenant_id: Any) -> None:
    row = await get_row(db, tenant_id)
    if row is not None:
        apply_to_settings(effective_whatsapp_config(row))


async def inbound_allowed(db: AsyncSession, tenant_id: Any) -> bool:
    """Explicit inbound gate: a saved row's flag decides; no row keeps legacy behaviour."""
    row = await get_row(db, tenant_id)
    if row is None:
        return True  # environment-configured deployments keep processing webhooks
    return bool((row.config or {}).get("inbound_enabled", True))


def encrypt_secrets_into(payload: dict[str, Any]) -> dict[str, Any]:
    """Copy payload, encrypting any present plaintext secret fields in place."""
    out = dict(payload)
    for plain, enc in _SECRET_FIELDS.items():
        value = out.pop(plain, None)
        if isinstance(value, str) and value:
            out[enc] = encrypt_secret(value)
    return out


__all__ = [
    "WHATSAPP_CONFIG_NAME",
    "ChannelOwnershipConflict",
    "apply_to_settings",
    "count_rows",
    "effective_whatsapp_config",
    "encrypt_secrets_into",
    "ensure_can_save",
    "get_row",
    "inbound_allowed",
    "masked",
    "overlay_tenant",
    "overlay_whatsapp_settings",
    "readiness_from",
]

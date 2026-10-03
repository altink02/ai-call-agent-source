"""Envelope encryption for provider credentials (spec §24, §66, D-009).

Fernet (AES-128-CBC + HMAC-SHA256, from ``cryptography``) with a key derived from
``SECRETS_ENCRYPTION_KEY``. Ciphertext is stored with a ``v1:`` version prefix so the scheme can
be rotated later without a flag day.

In development, if ``SECRETS_ENCRYPTION_KEY`` is unset we derive a deterministic key from
``SECRET_KEY`` and log a warning — that keeps `make dev-lite` frictionless while making
production misconfiguration impossible (``Settings`` refuses to boot without an explicit key).
"""

from __future__ import annotations

import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings

logger = logging.getLogger(__name__)

_PREFIX = "v1:"


class SecretsError(RuntimeError):
    pass


def _derive_key() -> bytes:
    material = settings.secrets_encryption_key
    if not material:
        logger.warning(
            "SECRETS_ENCRYPTION_KEY is not set — deriving a development key from SECRET_KEY. "
            "Rotating SECRET_KEY will make stored provider credentials undecryptable."
        )
        material = "derived:" + settings.secret_key
    digest = hashlib.sha256(material.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


_fernet: Fernet | None = None


def _cipher() -> Fernet:
    global _fernet
    if _fernet is None:
        _fernet = Fernet(_derive_key())
    return _fernet


def encrypt_secret(plaintext: str | None) -> str | None:
    if plaintext is None or plaintext == "":
        return None
    token = _cipher().encrypt(plaintext.encode("utf-8")).decode("ascii")
    return _PREFIX + token


def decrypt_secret(ciphertext: str | None) -> str | None:
    if not ciphertext:
        return None
    if not ciphertext.startswith(_PREFIX):
        # Tolerate a legacy/plain value rather than losing it, but make the problem visible.
        logger.error("stored secret is not envelope-encrypted; treating as plaintext")
        return ciphertext
    try:
        return _cipher().decrypt(ciphertext[len(_PREFIX) :].encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise SecretsError(
            "could not decrypt a stored secret — SECRETS_ENCRYPTION_KEY changed or the value "
            "was tampered with"
        ) from exc


def is_encrypted(value: str | None) -> bool:
    # `value is not None` rather than `bool(value)`: the two behave identically at runtime, but
    # only the first narrows the type, so the `.startswith` below is provably safe.
    return value is not None and value.startswith(_PREFIX)

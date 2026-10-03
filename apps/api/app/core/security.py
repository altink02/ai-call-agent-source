"""Password hashing, JWT issuing/verification and API-key handling.

Password hashing uses **argon2-cffi directly** rather than passlib: Python 3.13 removed the
stdlib ``crypt`` module that passlib 1.7.4 still imports, so passlib is a liability on our
target interpreter (D-001). argon2-cffi is the reference implementation and is actively
maintained.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from typing import Any, Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import settings

# --------------------------------------------------------------------------------------
# Passwords
# --------------------------------------------------------------------------------------

#: Tuned for interactive login on modest hardware (~50-100 ms on this laptop's i3).
_hasher = PasswordHasher(
    time_cost=2,
    memory_cost=64 * 1024,  # 64 MiB — deliberately modest: this box has 8 GB total
    parallelism=2,
    hash_len=32,
    salt_len=16,
)

COMMON_PASSWORDS: frozenset[str] = frozenset(
    {
        "password",
        "password1",
        "password123",
        "12345678",
        "123456789",
        "1234567890",
        "qwertyuiop",
        "admin1234",
        "administrator",
        "letmein123",
        "welcome123",
        "passwort",
        "passwort1",
        "passwort123",
        "hallo1234",
        "willkommen",
        "fjalekalim",
        "fjalekalimi",
        "adminadmin",
    }
)


class WeakPasswordError(ValueError):
    pass


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return _hasher.verify(hashed, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(hashed: str) -> bool:
    try:
        return _hasher.check_needs_rehash(hashed)
    except InvalidHashError:
        return True


def validate_password_strength(password: str, *, email: str | None = None) -> None:
    """Raise :class:`WeakPasswordError` with a human-readable German/English reason."""
    min_len = settings.password_min_length
    if len(password) < min_len:
        raise WeakPasswordError(f"password must be at least {min_len} characters")
    if password.lower() in COMMON_PASSWORDS:
        raise WeakPasswordError("password is too common")
    if email and email.split("@")[0].lower() in password.lower():
        raise WeakPasswordError("password must not contain your email name")
    classes = sum(
        [
            any(c.islower() for c in password),
            any(c.isupper() for c in password),
            any(c.isdigit() for c in password),
            any(not c.isalnum() for c in password),
        ]
    )
    if classes < 3:
        raise WeakPasswordError(
            "password must combine at least three of: lowercase, uppercase, digits, symbols"
        )


# --------------------------------------------------------------------------------------
# JWT
# --------------------------------------------------------------------------------------

TokenType = Literal["access", "refresh", "setup", "invite", "reset"]


@dataclass(slots=True)
class TokenPayload:
    sub: str
    tenant_id: str | None
    role: str
    token_type: TokenType
    jti: str
    exp: int
    iat: int
    extra: dict[str, Any]


def create_token(
    *,
    subject: str,
    token_type: TokenType = "access",
    tenant_id: str | None = None,
    role: str = "viewer",
    ttl_seconds: int | None = None,
    extra: dict[str, Any] | None = None,
) -> str:
    now = int(time.time())
    if ttl_seconds is None:
        ttl_seconds = (
            settings.access_token_ttl_minutes * 60
            if token_type == "access"
            else settings.refresh_token_ttl_days * 86400
        )
    payload: dict[str, Any] = {
        "sub": subject,
        "tenant_id": tenant_id,
        "role": role,
        "typ": token_type,
        "jti": secrets.token_urlsafe(16),
        "iat": now,
        "exp": now + ttl_seconds,
        "iss": "ai-call-agent-platform",
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm)


class TokenError(Exception):
    pass


def decode_token(token: str, *, expected_type: TokenType | None = None) -> TokenPayload:
    try:
        raw = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[settings.jwt_algorithm],
            issuer="ai-call-agent-platform",
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenError("token expired") from exc
    except jwt.InvalidTokenError as exc:
        raise TokenError(f"invalid token: {exc}") from exc

    token_type = raw.get("typ", "access")
    if expected_type and token_type != expected_type:
        raise TokenError(f"expected {expected_type} token, got {token_type}")

    reserved = {"sub", "tenant_id", "role", "typ", "jti", "iat", "exp", "iss"}
    return TokenPayload(
        sub=raw["sub"],
        tenant_id=raw.get("tenant_id"),
        role=raw.get("role", "viewer"),
        token_type=token_type,
        jti=raw.get("jti", ""),
        exp=raw["exp"],
        iat=raw["iat"],
        extra={k: v for k, v in raw.items() if k not in reserved},
    )


# --------------------------------------------------------------------------------------
# API keys
# --------------------------------------------------------------------------------------

API_KEY_PREFIX = "aca_"


def generate_api_key() -> tuple[str, str, str]:
    """Return ``(full_key, prefix, hash)``.

    The full key is shown exactly once at creation time; only the hash is stored (spec §24).
    """
    raw = secrets.token_urlsafe(32)
    full = f"{API_KEY_PREFIX}{raw}"
    prefix = full[:12]
    return full, prefix, hash_api_key(full)


def hash_api_key(full_key: str) -> str:
    # HMAC with the app secret rather than a bare SHA-256: a leaked DB alone does not let an
    # attacker precompute hashes for guessed keys.
    return hmac.new(settings.secret_key.encode(), full_key.encode(), hashlib.sha256).hexdigest()


def constant_time_compare(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


# --------------------------------------------------------------------------------------
# Misc
# --------------------------------------------------------------------------------------


def random_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def hash_token(token: str) -> str:
    """Keyed hash for one-time tokens (invites, password resets, e-mail verification).

    Keyed with ``secret_key`` rather than a plain SHA-256 so that a leaked database alone is not
    enough to forge a token — an attacker would also need the application secret. The raw token is
    never stored, which is why an invite link can only ever be shown once.
    """
    return hmac.new(settings.secret_key.encode(), token.encode(), hashlib.sha256).hexdigest()


def mask_secret(value: str | None, *, keep: int = 4) -> str:
    """Mask a credential for display. Never returns the original (spec §24, §66)."""
    if not value:
        return ""
    if len(value) <= keep * 2:
        return "*" * len(value)
    return f"{value[:keep]}{'*' * 8}{value[-keep:]}"

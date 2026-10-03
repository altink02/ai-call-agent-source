"""Authentication, first-run setup, invites and API keys (spec §22, §24, §50)."""

from __future__ import annotations

import datetime as dt
import re
import secrets
import uuid

from fastapi import APIRouter, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentPrincipal, CurrentUser, DbSession, TenantPrincipal
from app.core.config import settings
from app.core.errors import Conflict, Forbidden, NotFound, Unauthorized
from app.core.hardware import detect_hardware, summary_line
from app.core.logging import get_logger
from app.core.security import (
    TokenError,
    create_token,
    decode_token,
    generate_api_key,
    hash_password,
    hash_token,
    validate_password_strength,
    verify_password,
)
from app.db.types import utcnow
from app.models.audit import AuditAction
from app.models.tenant import Plan, Role, Tenant, TenantMembership, TenantStatus
from app.models.user import ApiKey, InviteStatus, SessionToken, TenantInvite, User
from app.schemas.auth import (
    ApiKeyCreated,
    ApiKeyCreateRequest,
    ApiKeyPublic,
    ChangePasswordRequest,
    FirstAdminRequest,
    InviteAcceptRequest,
    InviteCreateRequest,
    LoginRequest,
    MembershipPublic,
    MeResponse,
    SetupStatusResponse,
    TokenResponse,
    UserPublic,
)
from app.services import audit

router = APIRouter(prefix="/auth", tags=["auth"])
logger = get_logger(__name__)

MAX_FAILED_LOGINS = 8
LOCKOUT_MINUTES = 15
SLUG_RE = re.compile(r"[^a-z0-9]+")


# --------------------------------------------------------------------------------------
# First-run setup
# --------------------------------------------------------------------------------------


@router.get("/setup-status", response_model=SetupStatusResponse)
async def setup_status(db: DbSession) -> SetupStatusResponse:
    """Drives the first-run wizard. Public by design — it exposes no tenant data."""
    user_count = (await db.execute(select(func.count()).select_from(User))).scalar_one()
    tenant_count = (await db.execute(select(func.count()).select_from(Tenant))).scalar_one()
    admin_count = (
        await db.execute(select(func.count()).select_from(User).where(User.is_superadmin.is_(True)))
    ).scalar_one()

    hardware = detect_hardware()
    needs_setup = user_count == 0 or tenant_count == 0

    if needs_setup:
        next_step = "create_first_admin"
    elif admin_count == 0:
        next_step = "no_superadmin"
    else:
        next_step = "login"

    return SetupStatusResponse(
        needs_setup=needs_setup,
        has_users=user_count > 0,
        has_tenants=tenant_count > 0,
        has_admin=admin_count > 0,
        hardware_profile=hardware.profile.value,
        hardware_summary=summary_line(),
        warnings=hardware.warnings,
        next_step=next_step,
    )


@router.post("/setup", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def create_first_admin(
    payload: FirstAdminRequest, db: DbSession, request: Request, response: Response
) -> TokenResponse:
    """Create the first organisation and its owner (spec §50). Only possible once."""
    existing = (await db.execute(select(func.count()).select_from(User))).scalar_one()
    if existing > 0:
        raise Conflict("setup has already been completed; use the login endpoint")

    validate_password_strength(payload.password, email=payload.email)

    slug = payload.organization_slug or SLUG_RE.sub("-", payload.organization_name.lower()).strip(
        "-"
    )
    slug = slug[:80] or f"org-{secrets.token_hex(4)}"

    if (await db.execute(select(Tenant).where(Tenant.slug == slug))).scalar_one_or_none():
        slug = f"{slug}-{secrets.token_hex(2)}"

    hardware = detect_hardware()

    tenant = Tenant(
        name=payload.organization_name,
        slug=slug,
        status=TenantStatus.ACTIVE,
        country_code=payload.country_code.upper(),
        timezone=payload.timezone,
        default_locale=payload.default_locale,
        # Seed quotas from what this machine can actually do (ADR-008) rather than a fantasy.
        max_concurrent_calls=hardware.recommended_concurrent_calls,
        disclosure_required=settings.default_disclosure_required,
        recording_enabled=settings.default_recording_enabled,
        recording_retention_days=settings.default_retention_days,
        pii_redaction_enabled=settings.pii_redaction_enabled,
    )
    db.add(tenant)
    await db.flush()

    user = User(
        email=payload.email.lower(),
        full_name=payload.full_name,
        password_hash=hash_password(payload.password),
        is_active=True,
        # The first user is the platform operator; they can also be a tenant owner.
        is_superadmin=True,
        email_verified_at=utcnow(),
        locale=payload.default_locale,
        timezone=payload.timezone,
    )
    db.add(user)
    await db.flush()

    db.add(
        TenantMembership(
            tenant_id=tenant.id,
            user_id=user.id,
            role=Role.OWNER,
            is_default=True,
            accepted_at=utcnow(),
        )
    )

    # A free "local" plan so quota logic has something to read.
    if not (await db.execute(select(Plan).where(Plan.key == "local"))).scalar_one_or_none():
        db.add(
            Plan(
                key="local",
                name="Local / Self-hosted",
                description="Everything runs on your own hardware. No per-minute fees.",
                price_cents=0,
                max_agents=10,
                max_concurrent_calls=hardware.recommended_concurrent_calls,
                monthly_minutes=100_000,
                storage_mb=51_200,
                features={"local_models": True, "external_providers": True},
            )
        )

    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="tenant",
        resource_id=tenant.id,
        tenant_id=tenant.id,
        actor_user_id=user.id,
        actor_email=user.email,
        description=f"first-run setup: created tenant '{tenant.name}' and owner account",
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )

    await db.commit()

    return _issue_tokens(response, user=user, tenant_id=tenant.id, role=Role.OWNER.value)


# --------------------------------------------------------------------------------------
# Login / refresh / logout
# --------------------------------------------------------------------------------------


def _issue_tokens(
    response: Response, *, user: User, tenant_id: uuid.UUID | None, role: str
) -> TokenResponse:
    access = create_token(
        subject=str(user.id),
        token_type="access",
        tenant_id=str(tenant_id) if tenant_id else None,
        role=role,
    )
    refresh = create_token(
        subject=str(user.id),
        token_type="refresh",
        tenant_id=str(tenant_id) if tenant_id else None,
        role=role,
    )
    response.set_cookie(
        key=settings.cookie_name,
        value=refresh,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=settings.refresh_token_ttl_days * 86400,
        path="/api/v1/auth",
    )
    return TokenResponse(
        access_token=access,
        expires_in=settings.access_token_ttl_minutes * 60,
        tenant_id=tenant_id,
        role=role,
    )


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest, db: DbSession, request: Request, response: Response
) -> TokenResponse:
    user = (
        await db.execute(select(User).where(User.email == payload.email.lower()))
    ).scalar_one_or_none()

    ip = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")

    # Constant-ish work whether or not the user exists, so timing does not leak existence.
    stored_hash = user.password_hash if user else "$argon2id$v=19$m=65536,t=2,p=2$invalid"
    password_ok = verify_password(payload.password, stored_hash)

    if user is None or not password_ok or not user.is_active or user.is_deleted:
        if user is not None:
            user.failed_login_count += 1
            if user.failed_login_count >= MAX_FAILED_LOGINS:
                user.locked_until = utcnow() + dt.timedelta(minutes=LOCKOUT_MINUTES)
        await audit.record(
            db,
            action=AuditAction.LOGIN_FAILED,
            resource_type="user",
            resource_id=user.id if user else None,
            actor_email=payload.email,
            description="failed login attempt",
            ip_address=ip,
            user_agent=user_agent,
            success=False,
        )
        await db.commit()
        raise Unauthorized("invalid e-mail or password")

    if user.is_locked:
        raise Unauthorized("account is temporarily locked after repeated failed logins")

    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = utcnow()

    memberships = (
        (
            await db.execute(
                select(TenantMembership)
                .where(TenantMembership.user_id == user.id)
                .order_by(TenantMembership.is_default.desc(), TenantMembership.created_at)
            )
        )
        .scalars()
        .all()
    )

    if not memberships:
        raise Forbidden("your account is not a member of any organisation")

    membership = memberships[0]
    refresh_token = create_token(
        subject=str(user.id),
        token_type="refresh",
        tenant_id=str(membership.tenant_id),
        role=membership.role.value,
    )
    db.add(
        SessionToken(
            user_id=user.id,
            token_hash=hash_token(refresh_token),
            user_agent=(user_agent or "")[:400] or None,
            ip_address=ip,
            expires_at=utcnow() + dt.timedelta(days=settings.refresh_token_ttl_days),
            last_used_at=utcnow(),
        )
    )

    await audit.record(
        db,
        action=AuditAction.LOGIN,
        resource_type="user",
        resource_id=user.id,
        tenant_id=membership.tenant_id,
        actor_user_id=user.id,
        actor_email=user.email,
        description="login",
        ip_address=ip,
        user_agent=user_agent,
    )
    await db.commit()

    response.set_cookie(
        key=settings.cookie_name,
        value=refresh_token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=settings.refresh_token_ttl_days * 86400,
        path="/api/v1/auth",
    )
    return TokenResponse(
        access_token=create_token(
            subject=str(user.id),
            token_type="access",
            tenant_id=str(membership.tenant_id),
            role=membership.role.value,
        ),
        expires_in=settings.access_token_ttl_minutes * 60,
        tenant_id=membership.tenant_id,
        role=membership.role.value,
        requires_tenant_selection=len(memberships) > 1,
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(request: Request, response: Response, db: DbSession) -> TokenResponse:
    raw = request.cookies.get(settings.cookie_name)
    if not raw:
        raise Unauthorized("no refresh cookie present")

    try:
        payload = decode_token(raw, expected_type="refresh")
    except TokenError as exc:
        raise Unauthorized(str(exc)) from exc

    stored = (
        await db.execute(select(SessionToken).where(SessionToken.token_hash == hash_token(raw)))
    ).scalar_one_or_none()

    if stored is None or stored.revoked_at is not None:
        # A token that validates cryptographically but is not in the store is a strong signal of
        # refresh-token replay; revoke everything for that user.
        if stored is not None:
            await _revoke_all_sessions(db, stored.user_id)
            await db.commit()
        raise Unauthorized("refresh token is not valid; please sign in again")

    if stored.expires_at <= utcnow():
        raise Unauthorized("refresh token has expired")

    user = (await db.execute(select(User).where(User.id == stored.user_id))).scalar_one_or_none()
    if user is None or not user.is_active or user.is_deleted:
        raise Unauthorized("user is inactive")

    # Rotate: revoke the old token, issue a new one.
    stored.revoked_at = utcnow()
    stored.last_used_at = utcnow()

    new_refresh = create_token(
        subject=str(user.id),
        token_type="refresh",
        tenant_id=payload.tenant_id,
        role=payload.role,
    )
    db.add(
        SessionToken(
            user_id=user.id,
            token_hash=hash_token(new_refresh),
            user_agent=request.headers.get("user-agent", "")[:400] or None,
            ip_address=request.client.host if request.client else None,
            expires_at=utcnow() + dt.timedelta(days=settings.refresh_token_ttl_days),
            last_used_at=utcnow(),
        )
    )
    await db.commit()

    response.set_cookie(
        key=settings.cookie_name,
        value=new_refresh,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=settings.refresh_token_ttl_days * 86400,
        path="/api/v1/auth",
    )
    return TokenResponse(
        access_token=create_token(
            subject=str(user.id),
            token_type="access",
            tenant_id=payload.tenant_id,
            role=payload.role,
        ),
        expires_in=settings.access_token_ttl_minutes * 60,
        tenant_id=uuid.UUID(payload.tenant_id) if payload.tenant_id else None,
        role=payload.role,
    )


async def _revoke_all_sessions(db: DbSession, user_id: uuid.UUID) -> None:
    sessions = (
        (
            await db.execute(
                select(SessionToken).where(
                    SessionToken.user_id == user_id, SessionToken.revoked_at.is_(None)
                )
            )
        )
        .scalars()
        .all()
    )
    for session in sessions:
        session.revoked_at = utcnow()


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, response: Response, db: DbSession) -> Response:
    raw = request.cookies.get(settings.cookie_name)
    if raw:
        stored = (
            await db.execute(select(SessionToken).where(SessionToken.token_hash == hash_token(raw)))
        ).scalar_one_or_none()
        if stored is not None:
            stored.revoked_at = utcnow()
            await db.commit()
    response.delete_cookie(settings.cookie_name, path="/api/v1/auth")
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/me", response_model=MeResponse)
async def me(principal: CurrentPrincipal, db: DbSession) -> MeResponse:
    if principal.user is None:
        raise Forbidden("this endpoint requires a user session")

    rows = (
        (
            await db.execute(
                select(TenantMembership)
                .where(TenantMembership.user_id == principal.user.id)
                .order_by(TenantMembership.is_default.desc(), TenantMembership.created_at)
            )
        )
        .scalars()
        .all()
    )

    return MeResponse(
        user=UserPublic.model_validate(principal.user),
        memberships=[
            MembershipPublic(
                id=row.id, tenant_id=row.tenant_id, role=row.role.value, is_default=row.is_default
            )
            for row in rows
        ],
        active_tenant_id=principal.tenant_id,
        role=principal.role.value,
        permissions=sorted(principal.permissions),
    )


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(payload: ChangePasswordRequest, user: CurrentUser, db: DbSession) -> None:
    if not verify_password(payload.current_password, user.password_hash):
        raise Unauthorized("current password is incorrect")
    validate_password_strength(payload.new_password, email=user.email)
    user.password_hash = hash_password(payload.new_password)
    await _revoke_all_sessions(db, user.id)
    await audit.record(
        db,
        action=AuditAction.UPDATE,
        resource_type="user",
        resource_id=user.id,
        actor_user_id=user.id,
        actor_email=user.email,
        description="password changed; all sessions revoked",
    )


# --------------------------------------------------------------------------------------
# API keys
# --------------------------------------------------------------------------------------


@router.get("/api-keys", response_model=list[ApiKeyPublic])
async def list_api_keys(principal: TenantPrincipal, db: DbSession) -> list[ApiKeyPublic]:
    if not principal.can("tenant:read"):
        raise Forbidden("missing permission tenant:read")
    rows = (
        (
            await db.execute(
                select(ApiKey)
                .where(ApiKey.tenant_id == principal.tenant_id)
                .order_by(ApiKey.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [ApiKeyPublic.model_validate(row) for row in rows]


@router.post("/api-keys", response_model=ApiKeyCreated, status_code=status.HTTP_201_CREATED)
async def create_api_key(
    payload: ApiKeyCreateRequest, principal: TenantPrincipal, db: DbSession, request: Request
) -> ApiKeyCreated:
    if not principal.can("tenant:write"):
        raise Forbidden("missing permission tenant:write")

    full_key, prefix, key_hash = generate_api_key()
    expires_at = (
        utcnow() + dt.timedelta(days=payload.expires_in_days) if payload.expires_in_days else None
    )
    record = ApiKey(
        tenant_id=principal.tenant_id,
        name=payload.name,
        key_prefix=prefix,
        key_hash=key_hash,
        scopes=payload.scopes,
        created_by_id=principal.user_id,
        expires_at=expires_at,
        rate_limit_per_minute=payload.rate_limit_per_minute,
        allowed_ips=payload.allowed_ips,
    )
    db.add(record)
    await db.flush()
    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="api_key",
        resource_id=record.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_email=principal.user.email if principal.user else None,
        description=f"created API key '{payload.name}'",
        changes={"scopes": payload.scopes, "expires_at": str(expires_at)},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()

    # The plaintext key is returned exactly once and never stored.
    return ApiKeyCreated(
        id=record.id,
        name=record.name,
        key=full_key,
        key_prefix=prefix,
        scopes=record.scopes,
        expires_at=expires_at,
    )


@router.delete("/api-keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_api_key(key_id: uuid.UUID, principal: TenantPrincipal, db: DbSession) -> None:
    if not principal.can("tenant:write"):
        raise Forbidden("missing permission tenant:write")
    record = (
        await db.execute(
            select(ApiKey).where(ApiKey.id == key_id, ApiKey.tenant_id == principal.tenant_id)
        )
    ).scalar_one_or_none()
    if record is None:
        raise NotFound("API key not found")
    record.revoked_at = utcnow()
    await audit.record(
        db,
        action=AuditAction.DELETE,
        resource_type="api_key",
        resource_id=record.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"revoked API key '{record.name}'",
    )


# --------------------------------------------------------------------------------------
# Invites
# --------------------------------------------------------------------------------------


@router.post("/invites", status_code=status.HTTP_201_CREATED)
async def create_invite(
    payload: InviteCreateRequest, principal: TenantPrincipal, db: DbSession
) -> dict[str, str]:
    if not principal.can("user:write"):
        raise Forbidden("missing permission user:write")

    role = payload.role if payload.role in {r.value for r in Role} else Role.VIEWER.value
    token = secrets.token_urlsafe(32)

    invite = TenantInvite(
        tenant_id=principal.tenant_id,
        email=payload.email.lower(),
        role=role,
        token_hash=hash_token(token),
        status=InviteStatus.PENDING,
        invited_by_id=principal.user_id,
        expires_at=utcnow() + dt.timedelta(days=7),
    )
    db.add(invite)
    try:
        await db.flush()
    except IntegrityError as exc:
        raise Conflict("an invite for this e-mail already exists in this organisation") from exc

    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="tenant_invite",
        resource_id=invite.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"invited {payload.email} as {role}",
    )
    await db.commit()

    # The raw token is only ever returned here; in production it would be e-mailed instead.
    return {
        "invite_id": str(invite.id),
        "email": invite.email,
        "role": invite.role,
        "expires_at": invite.expires_at.isoformat(),
        "accept_url": f"/accept-invite?token={token}",
    }


@router.post("/invites/accept", response_model=TokenResponse)
async def accept_invite(
    payload: InviteAcceptRequest, db: DbSession, response: Response
) -> TokenResponse:
    invite = (
        await db.execute(
            select(TenantInvite).where(TenantInvite.token_hash == hash_token(payload.token))
        )
    ).scalar_one_or_none()

    if invite is None or invite.status is not InviteStatus.PENDING:
        raise NotFound("invite not found or already used")
    if invite.expires_at <= utcnow():
        invite.status = InviteStatus.EXPIRED
        await db.commit()
        raise Forbidden("invite has expired")

    validate_password_strength(payload.password, email=invite.email)

    user = (await db.execute(select(User).where(User.email == invite.email))).scalar_one_or_none()
    if user is None:
        user = User(
            email=invite.email,
            full_name=payload.full_name,
            password_hash=hash_password(payload.password),
            is_active=True,
            email_verified_at=utcnow(),
        )
        db.add(user)
        await db.flush()

    if not (
        await db.execute(
            select(TenantMembership).where(
                TenantMembership.tenant_id == invite.tenant_id,
                TenantMembership.user_id == user.id,
            )
        )
    ).scalar_one_or_none():
        db.add(
            TenantMembership(
                tenant_id=invite.tenant_id,
                user_id=user.id,
                role=Role(invite.role),
                accepted_at=utcnow(),
            )
        )

    invite.status = InviteStatus.ACCEPTED
    invite.accepted_at = utcnow()
    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="tenant_membership",
        tenant_id=invite.tenant_id,
        actor_user_id=user.id,
        actor_email=user.email,
        description=f"accepted invite as {invite.role}",
    )
    await db.commit()

    return _issue_tokens(response, user=user, tenant_id=invite.tenant_id, role=invite.role)

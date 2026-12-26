"""FastAPI dependencies: database session, authentication, tenant context, authorisation.

Tenant isolation lives here as well as in the repository layer (D-008): a request that has not
resolved a tenant cannot reach a tenant-scoped route.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Annotated, cast

from fastapi import Depends, Header, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequest, Forbidden, NotFound, TenantRequired, Unauthorized
from app.core.logging import tenant_id_var, user_id_var
from app.core.security import TokenError, decode_token, hash_api_key
from app.db.session import get_db
from app.models.tenant import ROLE_PERMISSIONS, Role, Tenant, TenantMembership, TenantStatus
from app.models.user import ApiKey, User

DbSession = Annotated[AsyncSession, Depends(get_db)]


def _scopes_allow(scopes: list[str], permission: str) -> bool:
    """True when an API key's scope list grants ``permission``.

    Mirrors the role-permission wildcard rule: ``contact:*`` grants
    ``contact:read``; ``*`` grants everything. Exact matches always count.
    """
    for scope in scopes:
        if scope == "*" or scope == permission:
            return True
        if scope.endswith(":*") and permission.startswith(scope[:-1]):
            return True
    return False


@dataclass(slots=True)
class Principal:
    """The authenticated actor for the current request."""

    user: User | None
    tenant: Tenant | None
    membership: TenantMembership | None
    api_key: ApiKey | None = None

    @property
    def user_id(self) -> uuid.UUID | None:
        return self.user.id if self.user else None

    @property
    def tenant_id(self) -> uuid.UUID | None:
        return self.tenant.id if self.tenant else None

    @property
    def role(self) -> Role:
        if self.api_key is not None:
            return Role.ADMIN  # API keys are tenant-scoped service credentials
        if self.membership is not None:
            return self.membership.role
        if self.user is not None and self.user.is_superadmin:
            return Role.SUPERADMIN
        return Role.VIEWER

    @property
    def is_superadmin(self) -> bool:
        return bool(self.user and self.user.is_superadmin)

    @property
    def permissions(self) -> frozenset[str]:
        if self.is_superadmin:
            return frozenset({"*"})
        return ROLE_PERMISSIONS.get(self.role, frozenset())

    def can(self, permission: str) -> bool:
        # API keys carry their own scope list (Phase 1: it was stored and echoed but
        # never checked — a contact:read key silently got full ADMIN). Empty scopes
        # mean "no restriction beyond the tenant role": every key created before this
        # fix has an empty list, and breaking them would be a silent access change.
        if (
            self.api_key is not None
            and self.api_key.scopes
            and not _scopes_allow(self.api_key.scopes, permission)
        ):
            return False
        perms = self.permissions
        if "*" in perms or permission in perms:
            return True
        # Support wildcards such as "agent:*" granting "agent:write".
        prefix = permission.split(":", 1)[0]
        return f"{prefix}:*" in perms


async def _principal_from_bearer(token: str, db: AsyncSession) -> Principal:
    try:
        payload = decode_token(token, expected_type="access")
    except TokenError as exc:
        raise Unauthorized(str(exc)) from exc

    user = (
        await db.execute(select(User).where(User.id == uuid.UUID(payload.sub)))
    ).scalar_one_or_none()
    if user is None or not user.is_active or user.is_deleted:
        raise Unauthorized("user is inactive or does not exist")
    if user.is_locked:
        raise Unauthorized("account is temporarily locked")

    user_id_var.set(str(user.id))
    return Principal(user=user, tenant=None, membership=None)


async def _principal_from_api_key(raw_key: str, db: AsyncSession) -> Principal:
    key = (
        await db.execute(select(ApiKey).where(ApiKey.key_hash == hash_api_key(raw_key)))
    ).scalar_one_or_none()
    if key is None or not key.is_active:
        raise Unauthorized("invalid or revoked API key")

    tenant = (
        await db.execute(select(Tenant).where(Tenant.id == key.tenant_id))
    ).scalar_one_or_none()
    if tenant is None or tenant.deleted_at is not None:
        raise Unauthorized("API key tenant no longer exists")
    if tenant.status in (TenantStatus.SUSPENDED, TenantStatus.CANCELLED):
        raise Forbidden(f"tenant is {tenant.status.value}")

    tenant_id_var.set(str(tenant.id))
    return Principal(user=None, tenant=tenant, membership=None, api_key=key)


async def get_principal(
    request: Request,
    db: DbSession,
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> Principal:
    """Resolve the caller from a Bearer JWT or a tenant API key.

    An optional ``X-Tenant-Id`` header selects which tenant the request operates on; membership
    is verified before it is honoured.
    """
    principal: Principal | None = None

    if x_api_key:
        principal = await _principal_from_api_key(x_api_key, db)
    elif authorization and authorization.lower().startswith("bearer "):
        principal = await _principal_from_bearer(authorization.split(" ", 1)[1].strip(), db)
    else:
        raise Unauthorized("authentication required")

    requested_tenant = request.headers.get("X-Tenant-Id")
    if principal.user is not None:
        if requested_tenant:
            # Unguarded, this raised ValueError for a malformed header and the request died with an
            # unhandled exception. Client input must never do that.
            try:
                tenant_id: uuid.UUID | None = uuid.UUID(requested_tenant)
            except ValueError as exc:
                raise BadRequest(
                    "X-Tenant-Id must be a UUID (for example 4f1c9a7e-...); the value supplied "
                    "could not be parsed"
                ) from exc
        else:
            memberships = (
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
            tenant_id = memberships[0].tenant_id if memberships else None

        if tenant_id is not None:
            membership = (
                await db.execute(
                    select(TenantMembership).where(
                        TenantMembership.user_id == principal.user.id,
                        TenantMembership.tenant_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            tenant = (
                await db.execute(select(Tenant).where(Tenant.id == tenant_id))
            ).scalar_one_or_none()

            if tenant is not None and tenant.deleted_at is not None:
                raise Forbidden("tenant no longer exists")

            # The caller explicitly named a tenant that does not exist. Saying so is far more useful
            # than falling through to "select a tenant with the X-Tenant-Id header", which the
            # caller had already done.
            if requested_tenant and tenant is None:
                raise NotFound(f"no tenant with id {requested_tenant}")
            if (
                tenant is not None
                and tenant.status
                in (
                    TenantStatus.SUSPENDED,
                    TenantStatus.CANCELLED,
                )
                and not principal.user.is_superadmin
            ):
                raise Forbidden(f"tenant is {tenant.status.value}")

            # Superadmins may operate inside any tenant, but that access must be auditable
            # (spec §44) — the audit hook is written by the route layer.
            if membership is None and not principal.user.is_superadmin:
                raise Forbidden("you are not a member of this tenant")

            principal.membership = membership
            principal.tenant = tenant

    if principal.tenant is not None:
        tenant_id_var.set(str(principal.tenant.id))
    return principal


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


async def get_current_user(principal: CurrentPrincipal) -> User:
    if principal.user is None:
        raise Unauthorized("this endpoint requires a user session, not an API key")
    return principal.user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def require_tenant(principal: CurrentPrincipal) -> TenantScoped:
    if principal.tenant is None:
        raise TenantRequired("select a tenant with the X-Tenant-Id header")
    return cast("TenantScoped", principal)


class TenantScoped(Principal):
    """A `Principal` that has passed `require_tenant`, so a tenant is guaranteed to be present.

    This is a **typing device, not a wrapper**: `require_tenant` returns the very instance it was
    given, so there is no second object and no copy. It exists because `Principal.tenant_id` must
    stay `UUID | None` — a principal genuinely exists *before* a tenant has been selected, which is
    what `get_principal` returns — while every handler annotated `TenantPrincipal` runs only after
    `require_tenant` has already refused the request if no tenant was present.

    Without this, ~60 call sites pass `principal.tenant_id` into helpers that require a real
    `uuid.UUID`, and each one would need a cast to express a guarantee the dependency already
    enforces. The single `cast` in `require_tenant` replaces all of them, and it is safe: the only
    difference between the two classes is the declared type. Both properties below re-check at
    runtime, so a mistake here surfaces as a clear `TenantRequired` rather than an `AttributeError`.
    """

    # Narrowing override. `mypy` accepts these because the subclass is only ever obtained from
    # `require_tenant`, which has already established the invariant.
    tenant: Tenant  # type: ignore[assignment]

    @property
    def tenant_id(self) -> uuid.UUID:  # type: ignore[override]
        if self.tenant is None:  # pragma: no cover - defensive; require_tenant prevents this
            raise TenantRequired("no tenant in context")
        return self.tenant.id


TenantPrincipal = Annotated[TenantScoped, Depends(require_tenant)]


def require_permission(permission: str):
    """Dependency factory enforcing a single capability."""

    async def _checker(principal: TenantPrincipal) -> Principal:
        if not principal.can(permission):
            raise Forbidden(f"role '{principal.role.value}' lacks permission '{permission}'")
        return principal

    return _checker


def require_superadmin(principal: CurrentPrincipal) -> Principal:
    if not principal.is_superadmin:
        raise Forbidden("superadmin access required")
    return principal


SuperadminPrincipal = Annotated[Principal, Depends(require_superadmin)]


class Pagination:
    def __init__(
        self,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> None:
        self.limit = limit
        self.offset = offset


PaginationParams = Annotated[Pagination, Depends(Pagination)]

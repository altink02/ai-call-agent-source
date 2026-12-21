"""Contacts, consent records, the do-not-call list and the CRM-lite pipeline (spec §26, §27, §37).

Compliance is enforced in two places on purpose: the API refuses to *store* a contact whose
marketing consent is explicitly revoked, and the call service refuses to *dial* one. Belt and
braces, because the cost of getting this wrong is a regulatory fine.

Route ordering note: every static path (``/dnc``, ``/import``, ``/phone/...``, ``/leads/...``) is
declared **before** ``/{contact_id}``. FastAPI matches in registration order, so a static segment
declared after a parameterised one would be parsed as a UUID and fail.
"""

from __future__ import annotations

import csv
import io
import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request, status
from sqlalchemy import func, or_, select

from app.api.deps import DbSession, PaginationParams, TenantPrincipal
from app.core.errors import Conflict, Forbidden, NotFound
from app.core.logging import get_logger
from app.db.types import utcnow
from app.models.audit import AuditAction
from app.models.contact import (
    Callback,
    CallPermission,
    Contact,
    ContactConsent,
    ContactTag,
    DncReason,
    DoNotCallEntry,
    Lead,
    LeadStatus,
    SupportTicket,
)
from app.schemas.common import Message, Page
from app.schemas.contact import (
    CallbackPublic,
    ConsentCreate,
    ContactCreate,
    ContactDetail,
    ContactImportRequest,
    ContactImportResult,
    ContactPublic,
    ContactTagPublic,
    ContactUpdate,
    DncCheckResponse,
    DncCreate,
    DncPublic,
    LeadCreate,
    LeadPublic,
    LeadUpdate,
    PhoneNormalizeRequest,
    PhoneNormalizeResponse,
    SupportTicketPublic,
)
from app.services import audit, call_service, wa_calling
from app.services.phone import mask, normalize

router = APIRouter(prefix="/contacts", tags=["contacts"])
logger = get_logger(__name__)

#: Fields a CSV column may map onto. Anything else is rejected rather than silently dropped.
IMPORTABLE_FIELDS = {
    "first_name",
    "last_name",
    "company",
    "phone",
    "phone_alt",
    "email",
    "language",
    "timezone",
    "notes",
    "source",
    "external_id",
}


async def _load_contact(db: DbSession, tenant_id: uuid.UUID, contact_id: uuid.UUID) -> Contact:
    contact = (
        await db.execute(
            select(Contact).where(
                Contact.id == contact_id,
                Contact.tenant_id == tenant_id,
                Contact.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if contact is None:
        raise NotFound("contact not found")
    return contact


def _region(principal: TenantPrincipal) -> str:
    return (principal.tenant.country_code if principal.tenant else "DE") or "DE"


async def _contact_detail(db: DbSession, tenant_id: uuid.UUID, contact: Contact) -> ContactDetail:
    """Build the full `ContactDetail` for a contact, including its related rows.

    **The contact must have been loaded from the database, or have `tags` refreshed.** `tags` is a
    ``lazy="selectin"`` relationship: it is populated automatically when the object comes out of a
    query, but *not* when the object was constructed in Python and flushed. Reading an unloaded
    relationship on an async session raises ``MissingGreenlet`` — the lazy loader tries to emit SQL
    outside the greenlet context — and because that happens during response serialisation, it
    surfaces as a 500 **after** the write has already been committed.

    That was a real bug: ``POST /api/v1/contacts`` created the contact and then returned 500, so a
    client that retried got a confusing "already exists" rather than its new contact.

    This helper exists so the three handlers that return a `ContactDetail` cannot drift apart.
    ``PATCH`` previously returned a detail with no tags, consents or DNC flag while ``GET`` returned
    all three, so the same resource had two different shapes depending on how you asked for it.
    """
    detail = ContactDetail.model_validate(contact)

    tags = (
        (await db.execute(select(ContactTag).where(ContactTag.contact_id == contact.id)))
        .scalars()
        .all()
    )
    detail.tags = [ContactTagPublic.model_validate(tag) for tag in tags]

    consents = (
        (
            await db.execute(
                select(ContactConsent)
                .where(ContactConsent.contact_id == contact.id)
                .order_by(ContactConsent.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    detail.consents = [
        {
            "consent_type": row.consent_type.value,
            "granted": row.granted,
            "granted_at": row.granted_at.isoformat() if row.granted_at else None,
            "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
            "source": row.source,
        }
        for row in consents
    ]

    detail.is_on_dnc = await call_service.check_dnc(db, tenant_id, contact.phone) is not None
    return detail


# ======================================================================================
# Static paths first — see the route-ordering note in the module docstring
# ======================================================================================


@router.get("/dnc", response_model=Page[DncPublic])
async def list_dnc(
    principal: TenantPrincipal, db: DbSession, pagination: PaginationParams
) -> Page[DncPublic]:
    if not principal.can("contact:read"):
        raise Forbidden("missing permission contact:read")

    conditions = [DoNotCallEntry.tenant_id == principal.tenant_id]
    total = (
        await db.execute(select(func.count()).select_from(DoNotCallEntry).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(DoNotCallEntry)
                .where(*conditions)
                .order_by(DoNotCallEntry.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[DncPublic](
        items=[DncPublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("/dnc", response_model=DncPublic, status_code=status.HTTP_201_CREATED)
async def add_dnc(
    payload: DncCreate, principal: TenantPrincipal, db: DbSession, request: Request
) -> DncPublic:
    if not principal.can("contact:write"):
        raise Forbidden("missing permission contact:write")

    normalized = normalize(payload.phone, default_region=_region(principal))
    if not normalized.valid or not normalized.e164:
        raise Conflict(f"invalid phone number: {normalized.detail}")

    entry = DoNotCallEntry(
        tenant_id=principal.tenant_id,
        phone=normalized.e164,
        reason=payload.reason,
        scope=payload.scope,
        note=payload.note,
        added_by_id=principal.user_id,
        expires_at=payload.expires_at,
    )
    db.add(entry)
    await db.flush()

    await audit.record(
        db,
        action=AuditAction.OPT_OUT,
        resource_type="do_not_call",
        resource_id=entry.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"added {mask(normalized.e164)} to the do-not-call list ({payload.reason.value})",
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return DncPublic.model_validate(entry)


@router.delete("/dnc/{entry_id}", response_model=Message)
async def remove_dnc(entry_id: uuid.UUID, principal: TenantPrincipal, db: DbSession) -> Message:
    if not principal.can("contact:write"):
        raise Forbidden("missing permission contact:write")

    entry = (
        await db.execute(
            select(DoNotCallEntry).where(
                DoNotCallEntry.id == entry_id, DoNotCallEntry.tenant_id == principal.tenant_id
            )
        )
    ).scalar_one_or_none()
    if entry is None:
        raise NotFound("entry not found")

    await db.delete(entry)
    await audit.record(
        db,
        action=AuditAction.DELETE,
        resource_type="do_not_call",
        resource_id=entry_id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"removed {mask(entry.phone)} from the do-not-call list",
    )
    await db.commit()
    return Message(message="removed from do-not-call list")


@router.post("/dnc/check", response_model=DncCheckResponse)
async def check_dnc_endpoint(
    payload: PhoneNormalizeRequest, principal: TenantPrincipal, db: DbSession
) -> DncCheckResponse:
    """Ask before dialling. The UI calls this so an operator sees the block before a campaign."""
    if not principal.can("contact:read"):
        raise Forbidden("missing permission contact:read")

    normalized = normalize(payload.phone, default_region=_region(principal))
    if not normalized.e164:
        return DncCheckResponse(
            phone=payload.phone, blocked=False, reason="number could not be parsed"
        )

    entry = await call_service.check_dnc(db, principal.tenant_id, normalized.e164)
    return DncCheckResponse(
        phone=normalized.e164,
        blocked=entry is not None,
        reason=entry.reason.value if entry else None,
        scope=entry.scope if entry else None,
        expires_at=entry.expires_at if entry else None,
    )


@router.post("/phone/normalize", response_model=PhoneNormalizeResponse)
async def normalize_phone_endpoint(
    payload: PhoneNormalizeRequest, principal: TenantPrincipal
) -> PhoneNormalizeResponse:
    result = normalize(payload.phone, default_region=payload.default_region)
    return PhoneNormalizeResponse(
        input=result.input,
        e164=result.e164,
        valid=result.valid,
        region=result.region,
        country_code=result.country_code,
        national=result.national,
        detail=result.detail,
    )


@router.post("/import", response_model=ContactImportResult)
async def import_contacts(
    payload: ContactImportRequest, principal: TenantPrincipal, db: DbSession, request: Request
) -> ContactImportResult:
    """Import contacts from CSV.

    Defaults to ``dry_run=True`` on purpose: an import is the easiest way to pollute a CRM and the
    hardest thing to undo. The caller must explicitly ask for the write.
    """
    if not principal.can("contact:write"):
        raise Forbidden("missing permission contact:write")

    reader = csv.reader(io.StringIO(payload.csv_text))
    rows = list(reader)
    if not rows:
        return ContactImportResult(
            total_rows=0, imported=0, skipped=0, failed=0, dry_run=payload.dry_run
        )

    if payload.has_header:
        header = [h.strip().lower() for h in rows[0]]
        body = rows[1:]
    else:
        header = []
        body = rows

    column_map = {k.strip().lower(): v for k, v in payload.column_map.items()}
    unknown_targets = set(column_map.values()) - IMPORTABLE_FIELDS
    if unknown_targets:
        raise Conflict(f"column_map targets unknown fields: {sorted(unknown_targets)}")

    region = _region(principal)
    imported = skipped = failed = 0
    errors: list[str] = []
    preview: list[dict] = []
    seen_phones: set[str] = set()

    for index, raw_row in enumerate(body, start=2 if payload.has_header else 1):
        record: dict[str, str] = {}
        for position, value in enumerate(raw_row):
            if position >= len(header):
                continue
            key = column_map.get(header[position])
            if key is None and header[position] in IMPORTABLE_FIELDS:
                key = header[position]
            if key:
                record[key] = value.strip()

        raw_phone = record.get("phone", "")
        if not raw_phone:
            failed += 1
            errors.append(f"row {index}: no phone number")
            continue

        normalized = normalize(raw_phone, default_region=region)
        if not normalized.valid or not normalized.e164:
            failed += 1
            errors.append(f"row {index}: {normalized.detail}")
            continue

        if normalized.e164 in seen_phones:
            skipped += 1
            continue
        seen_phones.add(normalized.e164)

        if payload.skip_dnc and await call_service.check_dnc(
            db, principal.tenant_id, normalized.e164
        ):
            skipped += 1
            errors.append(f"row {index}: {mask(normalized.e164)} is on the do-not-call list")
            continue

        existing = (
            await db.execute(
                select(Contact.id).where(
                    Contact.tenant_id == principal.tenant_id,
                    Contact.phone == normalized.e164,
                    Contact.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            skipped += 1
            continue

        entry = {
            "first_name": record.get("first_name", ""),
            "last_name": record.get("last_name", ""),
            "company": record.get("company") or None,
            "phone": normalized.e164,
            "email": record.get("email") or None,
            "language": record.get("language") or payload.default_language,
            "notes": record.get("notes", ""),
            "source": record.get("source") or "csv_import",
        }

        if len(preview) < 10:
            # `normalized.e164` rather than `entry["phone"]`: same value, but the dict is
            # untyped, so looking it up loses the knowledge that it is a non-empty string.
            preview.append({**entry, "phone": mask(normalized.e164)})

        if payload.dry_run:
            imported += 1
            continue

        db.add(Contact(tenant_id=principal.tenant_id, **entry))
        imported += 1

    if not payload.dry_run and imported:
        await audit.record(
            db,
            action=AuditAction.IMPORT,
            resource_type="contact",
            resource_id=None,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            description=f"imported {imported} contacts from CSV",
            changes={"imported": imported, "skipped": skipped, "failed": failed},
            ip_address=request.client.host if request.client else None,
        )
        await db.commit()

    return ContactImportResult(
        total_rows=len(body),
        imported=imported,
        skipped=skipped,
        failed=failed,
        errors=errors[:50],
        dry_run=payload.dry_run,
        preview=preview,
    )


@router.get("/leads/list", response_model=Page[LeadPublic])
async def list_leads(
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
    lead_status: LeadStatus | None = Query(default=None, alias="status"),
) -> Page[LeadPublic]:
    if not principal.can("contact:read"):
        raise Forbidden("missing permission contact:read")

    conditions = [Lead.tenant_id == principal.tenant_id, Lead.deleted_at.is_(None)]
    if lead_status is not None:
        conditions.append(Lead.status == lead_status)

    total = (
        await db.execute(select(func.count()).select_from(Lead).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(Lead)
                .where(*conditions)
                .order_by(Lead.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[LeadPublic](
        items=[LeadPublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("/leads/list", response_model=LeadPublic, status_code=status.HTTP_201_CREATED)
async def create_lead(payload: LeadCreate, principal: TenantPrincipal, db: DbSession) -> LeadPublic:
    if not principal.can("contact:write"):
        raise Forbidden("missing permission contact:write")
    lead = Lead(tenant_id=principal.tenant_id, **payload.model_dump())
    db.add(lead)
    await db.commit()
    return LeadPublic.model_validate(lead)


@router.patch("/leads/{lead_id}", response_model=LeadPublic)
async def update_lead(
    lead_id: uuid.UUID, payload: LeadUpdate, principal: TenantPrincipal, db: DbSession
) -> LeadPublic:
    if not principal.can("contact:write"):
        raise Forbidden("missing permission contact:write")
    lead = (
        await db.execute(
            select(Lead).where(Lead.id == lead_id, Lead.tenant_id == principal.tenant_id)
        )
    ).scalar_one_or_none()
    if lead is None:
        raise NotFound("lead not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(lead, key, value)
    await db.commit()
    return LeadPublic.model_validate(lead)


@router.get("/tickets/list", response_model=Page[SupportTicketPublic])
async def list_tickets(
    principal: TenantPrincipal, db: DbSession, pagination: PaginationParams
) -> Page[SupportTicketPublic]:
    if not principal.can("contact:read"):
        raise Forbidden("missing permission contact:read")
    total = (
        await db.execute(
            select(func.count())
            .select_from(SupportTicket)
            .where(SupportTicket.tenant_id == principal.tenant_id)
        )
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(SupportTicket)
                .where(SupportTicket.tenant_id == principal.tenant_id)
                .order_by(SupportTicket.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[SupportTicketPublic](
        items=[SupportTicketPublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get("/callbacks/list", response_model=Page[CallbackPublic])
async def list_callbacks(
    principal: TenantPrincipal, db: DbSession, pagination: PaginationParams
) -> Page[CallbackPublic]:
    if not principal.can("contact:read"):
        raise Forbidden("missing permission contact:read")
    total = (
        await db.execute(
            select(func.count())
            .select_from(Callback)
            .where(Callback.tenant_id == principal.tenant_id)
        )
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(Callback)
                .where(Callback.tenant_id == principal.tenant_id)
                .order_by(Callback.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[CallbackPublic](
        items=[CallbackPublic.model_validate(row) for row in rows],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


# ======================================================================================
# Collection
# ======================================================================================


@router.get("", response_model=Page[ContactPublic])
async def list_contacts(
    principal: TenantPrincipal,
    db: DbSession,
    pagination: PaginationParams,
    search: str | None = Query(default=None, max_length=120),
    language: str | None = Query(default=None, max_length=8),
    tag: str | None = Query(default=None, max_length=60),
    is_vip: bool | None = Query(default=None),
) -> Page[ContactPublic]:
    if not principal.can("contact:read"):
        raise Forbidden("missing permission contact:read")

    conditions = [Contact.tenant_id == principal.tenant_id, Contact.deleted_at.is_(None)]
    if search:
        pattern = f"%{search}%"
        conditions.append(
            or_(
                Contact.first_name.ilike(pattern),
                Contact.last_name.ilike(pattern),
                Contact.company.ilike(pattern),
                Contact.phone.ilike(pattern),
                Contact.email.ilike(pattern),
            )
        )
    if language:
        conditions.append(Contact.language == language)
    if is_vip is not None:
        conditions.append(Contact.is_vip.is_(is_vip))
    if tag:
        conditions.append(
            Contact.id.in_(
                select(ContactTag.contact_id).where(
                    ContactTag.tenant_id == principal.tenant_id, ContactTag.tag == tag
                )
            )
        )

    total = (
        await db.execute(select(func.count()).select_from(Contact).where(*conditions))
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(Contact)
                .where(*conditions)
                .order_by(Contact.created_at.desc())
                .limit(pagination.limit)
                .offset(pagination.offset)
            )
        )
        .scalars()
        .all()
    )

    items = [ContactPublic.model_validate(row) for row in rows]
    if rows:
        from app.services import wa_calling as _wa

        perms = (
            (
                await db.execute(
                    select(CallPermission).where(
                        CallPermission.tenant_id == principal.tenant_id,
                        CallPermission.contact_id.in_([row.id for row in rows]),
                    )
                )
            )
            .scalars()
            .all()
        )
        now = utcnow()
        by_contact = {
            perm.contact_id: {
                "status": perm.status.value,
                "permanent": perm.permanent,
                "expires_at": perm.expires_at.isoformat() if perm.expires_at else None,
                "valid": _wa.permission_is_valid(perm, now=now),
                "unanswered_count": perm.unanswered_count,
            }
            for perm in perms
        }
        for item, row in zip(items, rows, strict=False):
            item.wa_call_permission = by_contact.get(row.id)

    return Page[ContactPublic](
        items=items,
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("", response_model=ContactDetail, status_code=status.HTTP_201_CREATED)
async def create_contact(
    payload: ContactCreate, principal: TenantPrincipal, db: DbSession, request: Request
) -> ContactDetail:
    if not principal.can("contact:write"):
        raise Forbidden("missing permission contact:write")

    normalized = normalize(payload.phone, default_region=_region(principal))
    if not normalized.valid or not normalized.e164:
        raise Conflict(f"invalid phone number: {normalized.detail}")

    existing = (
        await db.execute(
            select(Contact).where(
                Contact.tenant_id == principal.tenant_id,
                Contact.phone == normalized.e164,
                Contact.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise Conflict(f"a contact with number {mask(normalized.e164)} already exists")

    data = payload.model_dump(exclude={"tags"})
    data["phone"] = normalized.e164
    contact = Contact(tenant_id=principal.tenant_id, **data)
    db.add(contact)
    await db.flush()

    for tag in payload.tags:
        db.add(ContactTag(contact_id=contact.id, tenant_id=principal.tenant_id, tag=tag))

    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="contact",
        resource_id=contact.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"created contact {mask(contact.phone)}",
        changes={"phone": mask(contact.phone), "language": contact.language},
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()

    # Re-read before serialising. The contact was built in Python, so its `tags` relationship was
    # never populated by a query; validating it directly raised `MissingGreenlet` and the endpoint
    # returned 500 *after* committing the row. See `_contact_detail`.
    await db.refresh(contact, ["tags"])
    return await _contact_detail(db, principal.tenant_id, contact)


# ======================================================================================
# Parameterised paths last
# ======================================================================================


@router.get("/{contact_id}", response_model=ContactDetail)
async def get_contact(
    contact_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> ContactDetail:
    if not principal.can("contact:read"):
        raise Forbidden("missing permission contact:read")

    contact = await _load_contact(db, principal.tenant_id, contact_id)
    return await _contact_detail(db, principal.tenant_id, contact)


@router.patch("/{contact_id}", response_model=ContactDetail)
async def update_contact(
    contact_id: uuid.UUID,
    payload: ContactUpdate,
    principal: TenantPrincipal,
    db: DbSession,
    request: Request,
) -> ContactDetail:
    if not principal.can("contact:write"):
        raise Forbidden("missing permission contact:write")

    contact = await _load_contact(db, principal.tenant_id, contact_id)
    updates = payload.model_dump(exclude_unset=True)

    if updates.get("phone"):
        normalized = normalize(updates["phone"], default_region=_region(principal))
        if not normalized.valid or not normalized.e164:
            raise Conflict(f"invalid phone number: {normalized.detail}")
        updates["phone"] = normalized.e164

    before = {key: getattr(contact, key) for key in updates if hasattr(contact, key)}
    for key, value in updates.items():
        setattr(contact, key, value)
    after = {key: getattr(contact, key) for key in updates if hasattr(contact, key)}

    await audit.record(
        db,
        action=AuditAction.UPDATE,
        resource_type="contact",
        resource_id=contact.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"updated contact {mask(contact.phone)}",
        changes=audit.diff(before, after),
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    # Same shape as GET. This previously returned a bare `ContactDetail.model_validate(contact)`
    # with no tags, consents or DNC flag, so PATCH and GET disagreed about the resource.
    return await _contact_detail(db, principal.tenant_id, contact)


@router.delete("/{contact_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_contact(contact_id: uuid.UUID, principal: TenantPrincipal, db: DbSession) -> None:
    if not principal.can("contact:write"):
        raise Forbidden("missing permission contact:write")
    contact = await _load_contact(db, principal.tenant_id, contact_id)
    contact.soft_delete()
    await audit.record(
        db,
        action=AuditAction.DELETE,
        resource_type="contact",
        resource_id=contact.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"deleted contact {mask(contact.phone)}",
    )


@router.post("/{contact_id}/tags", response_model=Message)
async def add_tag(
    contact_id: uuid.UUID,
    principal: TenantPrincipal,
    db: DbSession,
    tag: Annotated[str, Query(min_length=1, max_length=60)],
    color: Annotated[str | None, Query(max_length=20)] = None,
) -> Message:
    if not principal.can("contact:write"):
        raise Forbidden("missing permission contact:write")
    await _load_contact(db, principal.tenant_id, contact_id)

    existing = (
        await db.execute(
            select(ContactTag).where(ContactTag.contact_id == contact_id, ContactTag.tag == tag)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return Message(message="tag already present")

    db.add(ContactTag(contact_id=contact_id, tenant_id=principal.tenant_id, tag=tag, color=color))
    await db.commit()
    return Message(message=f"tag '{tag}' added")


@router.delete("/{contact_id}/tags/{tag}", response_model=Message)
async def remove_tag(
    contact_id: uuid.UUID, tag: str, principal: TenantPrincipal, db: DbSession
) -> Message:
    if not principal.can("contact:write"):
        raise Forbidden("missing permission contact:write")

    row = (
        await db.execute(
            select(ContactTag).where(ContactTag.contact_id == contact_id, ContactTag.tag == tag)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFound("tag not found")
    await db.delete(row)
    await db.commit()
    return Message(message=f"tag '{tag}' removed")


@router.post("/{contact_id}/consents", response_model=Message, status_code=status.HTTP_201_CREATED)
async def record_consent(
    contact_id: uuid.UUID,
    payload: ConsentCreate,
    principal: TenantPrincipal,
    db: DbSession,
    request: Request,
) -> Message:
    """Record a consent decision with its evidence — the artefact a regulator asks for."""
    if not principal.can("contact:write"):
        raise Forbidden("missing permission contact:write")
    contact = await _load_contact(db, principal.tenant_id, contact_id)

    now = utcnow()
    consent = ContactConsent(
        tenant_id=principal.tenant_id,
        contact_id=contact_id,
        consent_type=payload.consent_type,
        granted=payload.granted,
        granted_at=now if payload.granted else None,
        revoked_at=None if payload.granted else now,
        source=payload.source,
        evidence=payload.evidence,
        call_id=payload.call_id,
    )
    db.add(consent)

    # A revoked marketing consent immediately suppresses the number (spec §37).
    if payload.consent_type.value == "marketing_call" and not payload.granted:
        already = await call_service.check_dnc(db, principal.tenant_id, contact.phone)
        if already is None:
            db.add(
                DoNotCallEntry(
                    tenant_id=principal.tenant_id,
                    phone=contact.phone,
                    reason=DncReason.CALLER_REQUEST,
                    scope="tenant",
                    note=f"auto-added from consent revocation on {now.date().isoformat()}",
                    added_by_id=principal.user_id,
                )
            )

    await audit.record(
        db,
        action=AuditAction.CONSENT_RECORDED,
        resource_type="contact_consent",
        resource_id=contact_id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=(
            f"{'granted' if payload.granted else 'revoked'} {payload.consent_type.value} consent "
            f"for {mask(contact.phone)}"
        ),
        changes={
            "consent_type": payload.consent_type.value,
            "granted": payload.granted,
            "source": payload.source,
        },
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return Message(message="consent recorded")


# ======================================================================================
# WhatsApp call permission (Meta's per-user grant — required before any outbound call)
# ======================================================================================


@router.get("/{contact_id}/call-permission")
async def get_call_permission(
    contact_id: uuid.UUID, principal: TenantPrincipal, db: DbSession
) -> dict:
    """Current permission state plus what the operator may do next."""
    if not principal.can("contact:read"):
        raise Forbidden("missing permission contact:read")

    contact = await _load_contact(db, principal.tenant_id, contact_id)
    perm = await wa_calling.get_permission(
        db, tenant_id=principal.tenant_id, contact_id=contact.id
    )
    can_request, request_block = wa_calling.can_request_permission(perm)
    from app.services import wa_media

    return {
        "contact_id": str(contact.id),
        "status": perm.status.value if perm else "none",
        "permanent": bool(perm.permanent) if perm else False,
        "granted_at": perm.granted_at.isoformat() if perm and perm.granted_at else None,
        "expires_at": perm.expires_at.isoformat() if perm and perm.expires_at else None,
        "valid": wa_calling.permission_is_valid(perm),
        "unanswered_count": perm.unanswered_count if perm else 0,
        "source": perm.source if perm else None,
        "can_request": can_request and wa_calling.is_configured(),
        "request_blocked_reason": (
            request_block
            if request_block
            else (
                None
                if wa_calling.is_configured()
                else "WhatsApp messaging credentials are not configured"
            )
        ),
        "sdp_provider_available": wa_media.sdp_provider_available(),
    }


@router.post("/{contact_id}/call-permission", status_code=status.HTTP_202_ACCEPTED)
async def send_call_permission_request(
    contact_id: uuid.UUID,
    principal: TenantPrincipal,
    db: DbSession,
    request: Request,
    body: dict | None = None,
) -> dict:
    """Send Meta's interactive call-permission request to this contact.

    Throttled by Meta's rules (1/24h, 2/7d) — enforced locally *and* surfaced
    from Graph. Only sent with explicit operator intent; campaigns never send
    permission requests on their own (a cold message asking for permission is
    itself an unsolicited contact).
    """
    if not principal.can("contact:write"):
        raise Forbidden("missing permission contact:write")

    contact = await _load_contact(db, principal.tenant_id, contact_id)
    if not wa_calling.is_configured():
        raise Conflict(
            "WhatsApp messaging is not configured: set WHATSAPP_TOKEN and "
            "WHATSAPP_PHONE_NUMBER_ID first"
        )

    perm = await wa_calling.get_or_create_permission(
        db, tenant_id=principal.tenant_id, contact_id=contact.id
    )
    can_request, reason = wa_calling.can_request_permission(perm)
    if not can_request:
        raise Conflict(reason)

    text = "We would like to call you on WhatsApp about your enquiry."
    if isinstance(body, dict) and body.get("text"):
        text = str(body["text"])[:1024]

    try:
        message_id = await wa_calling.request_call_permission(
            to=contact.phone, body_text=text
        )
    except wa_calling.WaCallError as exc:
        perm.last_error = str(exc)
        await audit.record(
            db,
            action=AuditAction.UPDATE,
            resource_type="contact",
            resource_id=contact.id,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            description=f"call-permission request failed: {exc}",
            success=False,
            ip_address=request.client.host if request.client else None,
        )
        await db.commit()
        raise Conflict(str(exc)) from exc

    wa_calling.record_request_sent(perm)
    await audit.record(
        db,
        action=AuditAction.CREATE,
        resource_type="contact",
        resource_id=contact.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        description=f"call-permission request sent ({message_id or 'no message id'})",
        ip_address=request.client.host if request.client else None,
    )
    await db.commit()
    return {
        "status": perm.status.value,
        "message_id": message_id,
        "can_request": wa_calling.can_request_permission(perm)[0],
    }

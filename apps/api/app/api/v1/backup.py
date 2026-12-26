"""Owner backup / restore APIs (V2.2 Phase D).

Superadmin-only (``SuperadminPrincipal``): a backup archive contains the whole
instance database — nothing here is reachable by ordinary tenant members.

Endpoints:

* ``POST /backup``                  create a full archive (manifest JSON back)
* ``GET  /backup``                 list archives on disk (name/size/created)
* ``GET  /backup/download``        one archive as a download
* ``POST /backup/validate``        upload an archive → strict validation report
* ``POST /backup/restore/preview`` upload → what a restore would change
* ``POST /backup/restore``         upload + explicit confirmation token →
                                   transactional restore: pre-write failures leave
                                   the target untouched; a mid-apply failure rolls
                                   the open transaction back and compensates files
* ``POST /backup/agent-export``    scoped agent-intelligence JSON (no
                                   customers, recordings or secrets)
"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import DbSession, SuperadminPrincipal
from app.core.errors import BadRequest, NotFound
from app.core.logging import get_logger
from app.services import backup as backup_service

logger = get_logger(__name__)

router = APIRouter(prefix="/backup", tags=["backup"])

_UPLOAD_LIMIT = 2 * 1024 * 1024 * 1024  # 2 GiB — full instances with recordings


def _stream_sha256(path: Path) -> str:
    """Chunked digest — a multi-GiB archive must never be loaded whole just
    to mint the one-shot confirmation token (audit F14)."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(8 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


async def _store_upload(upload: UploadFile) -> Path:
    root = backup_service.backups_root() / "incoming"
    root.mkdir(parents=True, exist_ok=True)
    target = root / f"upload-{uuid.uuid4().hex}.zip"
    size = 0
    with target.open("wb") as out:
        while chunk := await upload.read(1 << 20):
            size += len(chunk)
            if size > _UPLOAD_LIMIT:
                out.close()
                target.unlink(missing_ok=True)
                raise BadRequest("upload exceeds the 2 GiB limit")
            out.write(chunk)
    return target


class CreateBackupRequest(BaseModel):
    include_recordings: bool = False
    label: str = Field(default="", max_length=40)


@router.post("")
async def create_backup(
    principal: SuperadminPrincipal,
    payload: CreateBackupRequest | None = None,
) -> dict[str, Any]:
    request = payload or CreateBackupRequest()
    path, manifest = backup_service.create_backup(
        include_recordings=request.include_recordings,
        label=request.label,
    )
    return {
        "name": path.name,
        "bytes": path.stat().st_size,
        "download_url": f"/api/v1/backup/download?name={path.name}",
        "manifest": manifest,
    }


@router.get("")
async def list_backups(principal: SuperadminPrincipal) -> dict[str, Any]:
    root = backup_service.backups_root()
    items = []
    for path in sorted(root.glob("*.zip"), reverse=True):
        stat = path.stat()
        items.append(
            {
                "name": path.name,
                "bytes": stat.st_size,
                "created_at": stat.st_mtime,
            }
        )
    return {"items": items}


@router.get("/download")
async def download_backup(name: str, principal: SuperadminPrincipal) -> FileResponse:
    root = backup_service.backups_root().resolve()
    target = (root / Path(name).name).resolve()
    if target.parent != root or not target.is_file():
        raise NotFound("backup not found")
    return FileResponse(target, media_type="application/zip", filename=target.name)


@router.post("/validate")
async def validate_upload(
    principal: SuperadminPrincipal,
    file: UploadFile = File(...),
) -> dict[str, Any]:
    stored = await _store_upload(file)
    try:
        manifest = backup_service.validate_backup(stored)
        return {"ok": True, "manifest": manifest}
    except backup_service.BackupError as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        stored.unlink(missing_ok=True)


@router.post("/restore/preview")
async def restore_preview(
    principal: SuperadminPrincipal,
    file: UploadFile = File(...),
) -> dict[str, Any]:
    stored = await _store_upload(file)
    try:
        preview = backup_service.preview_restore(stored)
        # one-shot confirmation token bound to THIS upload's bytes

        token = _stream_sha256(stored)[:32]
        preview["confirmation_token"] = token
        return preview
    except backup_service.BackupError as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        stored.unlink(missing_ok=True)


@router.post("/restore")
async def restore(
    principal: SuperadminPrincipal,
    file: UploadFile = File(...),
    confirmation: str = Form(...),
) -> dict[str, Any]:
    stored = await _store_upload(file)
    try:

        expected = _stream_sha256(stored)[:32]
        result = backup_service.restore_backup(
            stored, confirmation=confirmation, expected_token=expected
        )
        return result
    except backup_service.BackupError as exc:
        raise BadRequest(str(exc)) from exc
    finally:
        stored.unlink(missing_ok=True)


class AgentExportRequest(BaseModel):
    agent_id: uuid.UUID


@router.post("/agent-export")
async def agent_export(
    payload: AgentExportRequest,
    principal: SuperadminPrincipal,
    db: DbSession,
) -> dict[str, Any]:
    from app.models.tenant import Tenant

    row = (await db.execute(select(Tenant).limit(1))).scalars().first()
    if row is None:
        raise NotFound("no tenant")
    return await backup_service.agent_export_payload(
        db, tenant_id=row.id, agent_id=payload.agent_id
    )

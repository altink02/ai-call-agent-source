"""Storage providers: local filesystem (dev) and S3-compatible (scale).

Recording access always goes through a signed, expiring URL (spec §24) — even locally, so the
code path that ships to production is the code path that is tested.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from datetime import timedelta
from pathlib import Path

from ..errors import ProviderBadRequest, ProviderUnavailable
from ..storage import (
    MessagingProvider,
    SignedUrl,
    StorageClass,
    StorageProvider,
    StoredObject,
)
from ..types import (
    DeploymentMode,
    HealthReport,
    HealthState,
    LicenseInfo,
    LicenseRisk,
    ProviderInfo,
    ProviderKind,
)

_LOCAL_LICENSE = LicenseInfo(code_license="MIT", commercial_allowed=True, risk=LicenseRisk.LOW)


class LocalStorage(StorageProvider):
    """Filesystem storage with HMAC-signed URLs.

    Not a toy: the signing scheme is the same shape as S3's, so swapping to
    :class:`S3Storage` does not change the API surface.
    """

    name = "local-storage"

    def __init__(self, *, root: str | Path = "data", signing_key: str = "dev-signing-key") -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.signing_key = signing_key.encode("utf-8")

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            name=self.name,
            kind=ProviderKind.STORAGE,
            deployment=DeploymentMode.LOCAL,
            license=_LOCAL_LICENSE,
            description=f"Local filesystem storage rooted at {self.root}",
        )

    def _path(self, key: str) -> Path:
        # Reject traversal attempts rather than trying to sanitise them.
        candidate = (self.root / key).resolve()
        if not str(candidate).startswith(str(self.root.resolve())):
            raise ProviderBadRequest(f"key escapes the storage root: {key!r}")
        return candidate

    async def put(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str | None = None,
        storage_class: StorageClass = StorageClass.UPLOAD,
    ) -> StoredObject:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return StoredObject(
            key=key,
            size_bytes=len(data),
            content_type=content_type,
            etag=hashlib.sha256(data).hexdigest()[:32],
            storage_class=storage_class,
            created_at=time.time(),
        )

    async def get(self, key: str) -> bytes:
        path = self._path(key)
        if not path.exists():
            raise ProviderBadRequest(f"object not found: {key}", provider=self.name)
        return path.read_bytes()

    async def delete(self, key: str) -> None:
        path = self._path(key)
        if path.exists():
            path.unlink()

    async def list(self, prefix: str = "") -> list[StoredObject]:
        base = self._path(prefix) if prefix else self.root
        if not base.exists():
            return []
        objects: list[StoredObject] = []
        for path in sorted(base.rglob("*")):
            if path.is_file():
                stat = path.stat()
                objects.append(
                    StoredObject(
                        key=str(path.relative_to(self.root)).replace("\\", "/"),
                        size_bytes=stat.st_size,
                        created_at=stat.st_mtime,
                    )
                )
        return objects

    def _sign(self, key: str, expires_at: int) -> str:
        message = f"{key}:{expires_at}".encode()
        return hmac.new(self.signing_key, message, hashlib.sha256).hexdigest()

    async def signed_url(
        self, key: str, *, expires: timedelta = timedelta(minutes=15), download: bool = False
    ) -> SignedUrl:
        expires_at = int(time.time() + expires.total_seconds())
        signature = self._sign(key, expires_at)
        token = base64.urlsafe_b64encode(
            json.dumps({"k": key, "e": expires_at, "s": signature, "d": download}).encode()
        ).decode()
        return SignedUrl(
            url=f"/api/v1/files/signed?token={token}",
            expires_in_seconds=int(expires.total_seconds()),
            key=key,
        )

    def verify_signed_token(self, token: str) -> tuple[str, bool]:
        """Return ``(key, download)`` or raise. Used by the signed-download endpoint."""
        try:
            payload = json.loads(base64.urlsafe_b64decode(token.encode()))
        except Exception as exc:
            raise ProviderBadRequest("malformed signed token") from exc

        key = payload.get("k", "")
        expires_at = int(payload.get("e", 0))
        signature = payload.get("s", "")
        if time.time() > expires_at:
            raise ProviderBadRequest("signed link has expired")
        if not hmac.compare_digest(self._sign(key, expires_at), signature):
            raise ProviderBadRequest("invalid signature")
        return key, bool(payload.get("d"))

    async def health(self) -> HealthReport:
        try:
            probe = self.root / ".health"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as exc:
            return HealthReport(state=HealthState.DOWN, detail=f"{type(exc).__name__}: {exc}")
        return HealthReport(state=HealthState.HEALTHY, detail=str(self.root))


class S3Storage(StorageProvider):
    """S3-compatible object storage (AWS, MinIO, Ceph, Backblaze B2).

    ``boto3`` is imported lazily so the dev-lite profile needs no AWS dependency.
    """

    name = "s3-storage"

    def __init__(
        self,
        *,
        bucket: str,
        endpoint_url: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
        region: str = "eu-central-1",
    ) -> None:
        self.bucket = bucket
        self.endpoint_url = endpoint_url
        self.access_key = access_key
        self.secret_key = secret_key
        self.region = region
        self._client = None

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            name=self.name,
            kind=ProviderKind.STORAGE,
            deployment=DeploymentMode.SELF_HOSTED,
            license=LicenseInfo(
                code_license="Apache-2.0",
                commercial_allowed=True,
                risk=LicenseRisk.LOW,
                notes="Adapter uses boto3 (Apache-2.0). The storage service licence is separate.",
            ),
            description=f"S3-compatible storage bucket '{self.bucket}'",
        )

    def _ensure_client(self):
        if self._client is not None:
            return self._client
        try:
            import boto3
        except ImportError as exc:
            raise ProviderUnavailable(
                "boto3 is not installed. Run: uv sync --extra rag (or pip install boto3)",
                provider=self.name,
            ) from exc
        self._client = boto3.client(
            "s3",
            endpoint_url=self.endpoint_url or None,
            aws_access_key_id=self.access_key or None,
            aws_secret_access_key=self.secret_key or None,
            region_name=self.region,
        )
        return self._client

    async def put(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str | None = None,
        storage_class: StorageClass = StorageClass.UPLOAD,
    ) -> StoredObject:
        import asyncio

        client = self._ensure_client()

        def _put() -> dict:
            return client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=data,
                ContentType=content_type or "application/octet-stream",
            )

        response = await asyncio.to_thread(_put)
        return StoredObject(
            key=key,
            size_bytes=len(data),
            content_type=content_type,
            etag=(response.get("ETag") or "").strip('"'),
            storage_class=storage_class,
            created_at=time.time(),
        )

    async def get(self, key: str) -> bytes:
        import asyncio

        client = self._ensure_client()

        def _get() -> bytes:
            return client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

        return await asyncio.to_thread(_get)

    async def delete(self, key: str) -> None:
        import asyncio

        client = self._ensure_client()
        await asyncio.to_thread(lambda: client.delete_object(Bucket=self.bucket, Key=key))

    async def list(self, prefix: str = "") -> list[StoredObject]:
        import asyncio

        client = self._ensure_client()

        def _list() -> list[StoredObject]:
            response = client.list_objects_v2(Bucket=self.bucket, Prefix=prefix)
            return [
                StoredObject(
                    key=item["Key"],
                    size_bytes=item.get("Size", 0),
                    etag=(item.get("ETag") or "").strip('"'),
                    created_at=item["LastModified"].timestamp()
                    if item.get("LastModified")
                    else None,
                )
                for item in response.get("Contents", [])
            ]

        return await asyncio.to_thread(_list)

    async def signed_url(
        self, key: str, *, expires: timedelta = timedelta(minutes=15), download: bool = False
    ) -> SignedUrl:
        import asyncio

        client = self._ensure_client()
        params: dict = {"Bucket": self.bucket, "Key": key}
        if download:
            params["ResponseContentDisposition"] = f'attachment; filename="{Path(key).name}"'

        url = await asyncio.to_thread(
            lambda: client.generate_presigned_url(
                "get_object", Params=params, ExpiresIn=int(expires.total_seconds())
            )
        )
        return SignedUrl(url=url, expires_in_seconds=int(expires.total_seconds()), key=key)

    async def health(self) -> HealthReport:
        import asyncio

        try:
            client = self._ensure_client()
            await asyncio.to_thread(lambda: client.head_bucket(Bucket=self.bucket))
        except Exception as exc:
            return HealthReport(state=HealthState.DOWN, detail=f"{type(exc).__name__}: {exc}")
        return HealthReport(state=HealthState.HEALTHY, detail=self.bucket)


class ConsoleMessaging(MessagingProvider):
    """Development messaging adapter: logs instead of sending.

    Explicitly marked ``simulated`` in every result so a test can never mistake it for a real
    delivery.
    """

    name = "console-messaging"
    channel = "console"

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            name=self.name,
            kind=ProviderKind.MESSAGING,
            deployment=DeploymentMode.LOCAL,
            license=LicenseInfo(
                code_license="MIT",
                commercial_allowed=True,
                risk=LicenseRisk.LOW,
                notes="Development adapter — does not actually deliver anything.",
            ),
            description="Logs messages to stdout instead of sending them.",
        )

    async def send(self, to: str, body: str, *, template: str | None = None) -> str:
        import logging

        logging.getLogger("messaging.console").info(
            "SIMULATED message", extra={"to": to, "template": template, "body": body[:200]}
        )
        return f"simulated-{hashlib.sha256(f'{to}{body}'.encode()).hexdigest()[:12]}"

    async def health(self) -> HealthReport:
        return HealthReport(state=HealthState.DEGRADED, detail="simulated — no real delivery")


__all__ = ["ConsoleMessaging", "LocalStorage", "S3Storage"]

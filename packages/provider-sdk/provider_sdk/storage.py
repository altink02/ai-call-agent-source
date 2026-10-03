"""Object-storage contract (recordings, uploads, exports).

Local filesystem for development; S3-compatible for scale. Signed URLs are mandatory for
recording access so that a leaked path is not a permanent leak (spec §24).
"""

from __future__ import annotations

import abc
import enum
from datetime import timedelta

from pydantic import BaseModel, Field

from .types import HealthReport, ProviderInfo


class StorageClass(str, enum.Enum):
    RECORDING = "recordings"
    UPLOAD = "uploads"
    EXPORT = "exports"
    MODEL = "models"
    ATTACHMENT = "attachments"


class StoredObject(BaseModel):
    key: str
    size_bytes: int = 0
    content_type: str | None = None
    etag: str | None = None
    storage_class: StorageClass = StorageClass.UPLOAD
    created_at: float | None = None


class SignedUrl(BaseModel):
    url: str
    expires_in_seconds: int
    key: str


class StorageProvider(abc.ABC):
    name: str = "unnamed-storage"

    @abc.abstractmethod
    def info(self) -> ProviderInfo: ...

    @abc.abstractmethod
    async def put(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str | None = None,
        storage_class: StorageClass = StorageClass.UPLOAD,
    ) -> StoredObject: ...

    @abc.abstractmethod
    async def get(self, key: str) -> bytes: ...

    @abc.abstractmethod
    async def delete(self, key: str) -> None: ...

    @abc.abstractmethod
    async def list(self, prefix: str = "") -> list[StoredObject]: ...

    @abc.abstractmethod
    async def signed_url(
        self, key: str, *, expires: timedelta = timedelta(minutes=15), download: bool = False
    ) -> SignedUrl: ...

    @abc.abstractmethod
    async def health(self) -> HealthReport: ...

    async def aclose(self) -> None:
        return None


class RetentionAction(str, enum.Enum):
    KEEP = "keep"
    DELETE_AUDIO = "delete_audio"
    DELETE_ALL = "delete_all"


class RetentionPolicy(BaseModel):
    """Per-tenant retention (spec §35, §72). Defaults are conservative."""

    recording_enabled: bool = False
    recording_retention_days: int = 90
    transcript_retention_days: int = 365
    call_metadata_retention_days: int = 730
    redact_pii: bool = True
    redact_patterns: list[str] = Field(default_factory=list)


class MessagingProvider(abc.ABC):
    """SMS / WhatsApp / e-mail adapters (spec §19 'MESSAGING')."""

    name: str = "unnamed-messaging"
    channel: str = "sms"

    @abc.abstractmethod
    def info(self) -> ProviderInfo: ...

    @abc.abstractmethod
    async def send(self, to: str, body: str, *, template: str | None = None) -> str:
        """Return a provider message id."""

    @abc.abstractmethod
    async def health(self) -> HealthReport: ...

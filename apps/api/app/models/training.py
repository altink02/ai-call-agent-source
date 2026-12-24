"""Training Studio foundation (V2.2 Phase G).

Datasets and their immutable versions — the data layer behind the owner's
Training Studio. Deliberately *data only*: nothing here executes training.
Examples remain instructions (`AgentExample`), knowledge remains retrieval,
and weight fine-tuning is an unavailable method (see
``app.services.training_studio.TAXONOMY``) — these tables never pretend
otherwise.
"""

from __future__ import annotations

import uuid

from sqlalchemy import (
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    Base,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)
from app.db.types import JSONType, UUIDType


class TrainingDataset(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A named, versioned collection of approved items for one agent.

    Datasets are *split* (train/eval) deterministically from ``split_seed``
    so the same seed always yields the same held-out set — an evaluation
    that changes shape between runs measures nothing.
    """

    __tablename__ = "training_datasets"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("agents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: Language VARIANT the dataset is confined to — never mixed:
    #: de | en-US | sq-std | sq-gheg (Kosovo/Gheg kept separate by design).
    variant: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    #: text | audio | mixed — audio items always carry an explicit
    #: authorization flag; nothing audio-derived enters silently.
    modality: Mapped[str] = mapped_column(String(16), nullable=False, default="text")
    #: Deterministic split seed (owner-set or generated once at creation).
    split_seed: Mapped[str] = mapped_column(String(64), nullable=False)
    #: Fraction of items held out for eval (0 < ratio < 1).
    eval_ratio: Mapped[float] = mapped_column(Float, nullable=False, default=0.2)
    #: draft | validated | archived
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    item_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    eval_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "agent_id", "name", name="uq_training_dataset_name"),
        Index("ix_training_dataset_variant", "tenant_id", "variant"),
    )


class TrainingDatasetItem(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One row per dataset member — text or authorized-audio reference.

    Audio items store the recording's identity and checksum, never the
    audio bytes themselves (the export references the recording store;
    ``PORTABLE_BACKUP_AND_RESTORE.md`` moves recordings separately).
    """

    __tablename__ = "training_dataset_items"

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("training_datasets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    #: "text" or "audio"
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="text")
    #: Stable content identity for dedup (normalized hash).
    content_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    split: Mapped[str] = mapped_column(String(8), nullable=False, default="train")
    customer_says: Mapped[str] = mapped_column(Text, nullable=False, default="")
    assistant_should_say: Mapped[str] = mapped_column(Text, nullable=False, default="")
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="de")
    scenario: Mapped[str] = mapped_column(String(80), nullable=False, default="general")
    origin: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    #: audio only — the owner's explicit authorization for this recording to
    #: enter the dataset. False/absent means the item is rejected on import.
    audio_authorized: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: audio only — call_audio row identity + its checksum + transcript.
    recording_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    recording_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_example_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)

    __table_args__ = (
        UniqueConstraint("dataset_id", "content_key", name="uq_training_item_key"),
        Index("ix_training_item_split", "dataset_id", "split"),
    )


class TrainingDatasetVersion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable snapshot of a dataset — the unit of export and comparison."""

    __tablename__ = "training_dataset_versions"

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("training_datasets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType,
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Full item snapshot (train+eval) as plain JSON — portable by design.
    items: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    #: {train: n, eval: n} recorded at snapshot time.
    split: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)

    __table_args__ = (
        UniqueConstraint("dataset_id", "version", name="uq_training_dataset_version"),
    )

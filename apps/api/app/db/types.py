"""Dialect-portable column types (ADR-004, D-003).

One model layer must run on both SQLite (dev-lite, this laptop) and PostgreSQL + pgvector
(production). SQLAlchemy 2's generic ``Uuid``/``JSON`` already do most of the work; the only real
gap is vector storage, which is handled by :class:`Vector`.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from typing import Any

from sqlalchemy import CHAR, JSON, DateTime, Numeric, String, Text, TypeDecorator, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.types import TypeEngine

# --------------------------------------------------------------------------------------
# UUID
# --------------------------------------------------------------------------------------

#: Native ``uuid`` on PostgreSQL, ``CHAR(32)`` elsewhere. Generated in Python (D-004) so the
#: value is available before flush and no DB extension is required.
UUIDType = Uuid(as_uuid=True, native_uuid=True)


def new_uuid() -> uuid.UUID:
    return uuid.uuid4()


def uuid_str() -> str:
    return str(uuid.uuid4())


# --------------------------------------------------------------------------------------
# JSON
# --------------------------------------------------------------------------------------

#: JSONB on PostgreSQL, TEXT-backed JSON elsewhere.
JSONType: TypeEngine[Any] = JSON().with_variant(JSONB(), "postgresql")


# --------------------------------------------------------------------------------------
# Timestamps
# --------------------------------------------------------------------------------------


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class UTCDateTime(TypeDecorator[dt.datetime]):
    """Timezone-aware UTC timestamps that behave identically on SQLite and PostgreSQL (D-005).

    This exists because of a bug that only appears at runtime and only on SQLite: the backend has
    no timezone support, so a value written as an aware UTC datetime is read back **naive**.
    Comparing that with the aware :func:`utcnow` raises::

        TypeError: can't compare offset-naive and offset-aware datetimes

    Nothing that merely writes and reads a timestamp notices. It surfaces the first time code asks
    "has this expired?" or "is this due?" — invite expiry, session expiry, API-key expiry, retention
    cutoffs, business hours, campaign scheduling. Because ``dev-lite`` (SQLite) is the profile most
    installations will actually run, that would have meant a class of bugs that reproduce on the
    development machine and vanish in production.

    Normalising on both sides — UTC in, UTC out — removes the discrepancy entirely.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> dt.datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            # A naive value is assumed to be UTC. Guessing local time here would silently shift
            # stored instants by the server's offset, which is far worse than being explicit.
            value = value.replace(tzinfo=dt.UTC)
        return value.astimezone(dt.UTC)

    def process_result_value(self, value: Any, dialect: Any) -> dt.datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=dt.UTC)
        return value.astimezone(dt.UTC)


#: Always timezone-aware, always UTC on the wire (D-005).
TimestampType = UTCDateTime()


# --------------------------------------------------------------------------------------
# Money
# --------------------------------------------------------------------------------------


class MoneyCents(TypeDecorator[int]):
    """Money stored as integer minor units (D-018).

    Float money bugs are unacceptable in a billing-adjacent product. The Python side stays an
    ``int`` number of cents; the DB stores ``BIGINT``.
    """

    impl = Numeric(18, 0)
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> int | None:
        if value is None:
            return None
        if isinstance(value, float):
            raise TypeError("money must be an int number of cents, not a float")
        return int(value)

    def process_result_value(self, value: Any, dialect: Any) -> int | None:
        return int(value) if value is not None else None


# --------------------------------------------------------------------------------------
# Vector
# --------------------------------------------------------------------------------------


class Vector(TypeDecorator[list[float]]):
    """Embedding storage that works on both backends.

    * PostgreSQL + pgvector -> a real ``vector(n)`` column, so HNSW/IVFFlat indexes and the
      ``<=>`` cosine operator are available.
    * SQLite -> a JSON-encoded TEXT column. Similarity is computed in Python (exact / brute
      force). That is fine for the dev-lite profile and is documented as such in
      ``docs/KNOWN_ISSUES.md``.
    """

    impl = Text
    cache_ok = True

    def __init__(self, dimensions: int = 1024) -> None:
        self.dimensions = dimensions
        super().__init__()

    def load_dialect_impl(self, dialect: Any) -> TypeEngine[Any]:
        if dialect.name == "postgresql":
            try:
                from pgvector.sqlalchemy import Vector as PgVector

                return dialect.type_descriptor(PgVector(self.dimensions))
            except ImportError:  # pragma: no cover - pgvector extra not installed
                # Postgres without the pgvector extra installed: degrade rather than crash.
                return dialect.type_descriptor(Text())
        return dialect.type_descriptor(Text())

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        if value is None:
            return None
        if dialect.name == "postgresql":
            return list(value)
        return json.dumps([float(v) for v in value])

    def process_result_value(self, value: Any, dialect: Any) -> list[float] | None:
        if value is None:
            return None
        if isinstance(value, str):
            return [float(v) for v in json.loads(value)]
        return [float(v) for v in value]


# --------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------


class StringEnum(TypeDecorator[str]):
    """Store an Enum as its ``.value`` string, so adding members never needs a migration.

    ``enum_cls`` is optional **on purpose**. The models always pass it, but Alembic's
    ``render_item`` (see ``alembic/env.py``) emits ``app.db.types.StringEnum(length=64)`` with no
    enum reference, because a migration must not import application enums: the day an enum is
    renamed or a member is dropped, every historical migration that imported it would stop being
    importable and ``alembic upgrade head`` on a fresh database would fail. The DDL is identical
    either way — ``impl`` is ``String``, so the column is a plain ``VARCHAR(length)``.
    """

    impl = String
    cache_ok = True

    def __init__(self, enum_cls: type | None = None, length: int = 64) -> None:
        self.enum_cls = enum_cls
        self.length = length
        super().__init__(length)

    def process_bind_param(self, value: Any, dialect: Any) -> str | None:
        if value is None:
            return None
        return value.value if hasattr(value, "value") else str(value)

    def process_result_value(self, value: Any, dialect: Any) -> Any:
        if value is None:
            return None
        if self.enum_cls is None:
            # Only reachable from a migration context, where the raw string is what we want.
            return value
        try:
            return self.enum_cls(value)
        except ValueError:
            return value


#: Lowercase hex, fixed length — used for API key prefixes, hashes and idempotency keys.
HexString = CHAR

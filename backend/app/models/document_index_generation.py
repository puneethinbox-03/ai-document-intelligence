
from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class DocumentIndexGeneration(
    UUIDPrimaryKeyMixin,
    TimestampMixin,
    Base,
):
    """Tracks one independently staged and verified document index."""

    __tablename__ = "document_index_generations"

    __table_args__ = (
        CheckConstraint(
            "status IN ("
            "'staging', 'verified', 'active', "
            "'retired', 'failed', 'cleanup_pending'"
            ")",
            name="status_valid",
        ),
        CheckConstraint(
            "attempt_number > 0",
            name="attempt_number_positive",
        ),
        CheckConstraint(
            "chunk_count >= 0",
            name="chunk_count_non_negative",
        ),
        CheckConstraint(
            "token_count >= 0",
            name="token_count_non_negative",
        ),
        Index(
            "ix_document_index_generations_document_status",
            "document_id",
            "status",
        ),
        Index(
            "uq_document_index_generations_one_active_per_document",
            "document_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
    )

    processing_job_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("document_processing_jobs.id", ondelete="SET NULL"),
        nullable=True,
    )

    attempt_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="staging",
        server_default="staging",
    )

    # Versions describe the processing and index configuration.
    # They are deliberately separate from this generation's UUID.
    processing_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    embedding_model_version: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    chunking_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    index_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    sanitization_policy_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    validation_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )

    chunk_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    token_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    activated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    retired_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    failure_category: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

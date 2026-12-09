
from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Document(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "documents"

    __table_args__ = (
        UniqueConstraint(
            "storage_key",
            name="uq_documents_storage_key",
        ),
        UniqueConstraint(
            "sanitized_storage_key",
            name="uq_documents_sanitized_storage_key",
        ),
        CheckConstraint(
            "file_size_bytes > 0",
            name="file_size_positive",
        ),
        CheckConstraint(
            "status IN ('uploaded', 'validating', 'queued', "
            "'processing', 'indexed', 'failed', 'deleting', 'deleted')",
            name="status_valid",
        ),
        CheckConstraint(
            "sanitization_status IN ("
            "'pending', 'scanning', 'sanitizing', 'validating', "
            "'sanitized', 'failed', 'requires_reprocessing')",
            name="sanitization_status_valid",
        ),
        CheckConstraint(
            "index_compatibility_status IN "
            "('current', 'requires_reprocessing')",
            name="index_compatibility_status_valid",
        ),
        CheckConstraint(
            "sanitization_status != 'sanitized' OR ("
            "sanitized_storage_key IS NOT NULL AND "
            "sanitized_content_sha256 IS NOT NULL AND "
            "sanitization_policy_version IS NOT NULL AND "
            "sanitization_completed_at IS NOT NULL AND "
            "validation_version IS NOT NULL"
            ")",
            name="sanitized_artifact_complete",
        ),
        CheckConstraint(
            "sanitized_storage_key IS NULL OR "
            "sanitized_storage_key != storage_key",
            name="sanitized_storage_key_distinct",
        ),
        Index(
            "ix_documents_user_id_status",
            "user_id",
            "status",
        ),
        Index(
            "ix_documents_sanitization_status",
            "sanitization_status",
        ),
    )

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )

    original_filename: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    storage_key: Mapped[str] = mapped_column(
        String(512),
        nullable=False,
    )

    content_type: Mapped[str] = mapped_column(
        String(127),
        nullable=False,
    )

    file_size_bytes: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    sha256_hash: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    # --------------------------------------------------------
    # Sensitive-data protection metadata
    # --------------------------------------------------------

    sanitization_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="pending",
        server_default="pending",
    )

    sanitized_storage_key: Mapped[str | None] = mapped_column(
        String(512),
        nullable=True,
    )

    sanitized_content_sha256: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    sanitization_policy_version: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    sanitization_completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    validation_version: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    processing_version: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    embedding_model_version: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    chunking_version: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    index_version: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    index_compatibility_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="current",
        server_default="current",
    )
    sanitization_failure_category: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    # --------------------------------------------------------
    # Existing document lifecycle
    # --------------------------------------------------------

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="uploaded",
        server_default="uploaded",
    )

    error_code: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    error_message: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    user: Mapped["User"] = relationship(
        "User",
        back_populates="documents",
    )

    chat_associations: Mapped[list["ChatDocument"]] = relationship(
        "ChatDocument",
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    processing_jobs: Mapped[list["DocumentProcessingJob"]] = relationship(
        "DocumentProcessingJob",
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


"""add document sanitization metadata

Revision ID: aacf4fea67ef
Revises: 363fc95f6fb0
Create Date: 2026-11-27 23:11:25.058702

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "aacf4fea67ef"
down_revision: Union[str, Sequence[str], None] = "363fc95f6fb0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add document sanitization metadata and security constraints."""

    op.add_column(
        "documents",
        sa.Column(
            "sanitization_status",
            sa.String(length=32),
            server_default="pending",
            nullable=False,
        ),
    )

    op.add_column(
        "documents",
        sa.Column("sanitized_storage_key", sa.String(length=512), nullable=True),
    )

    op.add_column(
        "documents",
        sa.Column("sanitized_content_sha256", sa.String(length=64), nullable=True),
    )

    op.add_column(
        "documents",
        sa.Column("sanitization_policy_version", sa.String(length=64), nullable=True),
    )

    op.add_column(
        "documents",
        sa.Column(
            "sanitization_completed_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )

    op.add_column(
        "documents",
        sa.Column("validation_version", sa.String(length=64), nullable=True),
    )

    op.add_column(
        "documents",
        sa.Column("processing_version", sa.String(length=64), nullable=True),
    )

    op.add_column(
        "documents",
        sa.Column("embedding_model_version", sa.String(length=255), nullable=True),
    )

    op.add_column(
        "documents",
        sa.Column("chunking_version", sa.String(length=64), nullable=True),
    )

    op.add_column(
        "documents",
        sa.Column("index_version", sa.String(length=64), nullable=True),
    )

    op.add_column(
        "documents",
        sa.Column(
            "sanitization_failure_category",
            sa.String(length=100),
            nullable=True,
        ),
    )

    op.create_index(
        "ix_documents_sanitization_status",
        "documents",
        ["sanitization_status"],
        unique=False,
    )

    op.create_unique_constraint(
        "uq_documents_sanitized_storage_key",
        "documents",
        ["sanitized_storage_key"],
    )

    # --------------------------------------------------------
    # Explicit security constraints
    # --------------------------------------------------------

    op.create_check_constraint(
        "sanitization_status_valid",
        "documents",
        """
        sanitization_status IN (
            'pending',
            'scanning',
            'sanitizing',
            'validating',
            'sanitized',
            'failed',
            'requires_reprocessing'
        )
        """,
    )

    op.create_check_constraint(
        "sanitized_artifact_complete",
        "documents",
        """
        sanitization_status != 'sanitized'
        OR (
            sanitized_storage_key IS NOT NULL
            AND sanitized_content_sha256 IS NOT NULL
            AND sanitization_policy_version IS NOT NULL
            AND sanitization_completed_at IS NOT NULL
            AND validation_version IS NOT NULL
        )
        """,
    )

    op.create_check_constraint(
        "sanitized_storage_key_distinct",
        "documents",
        """
        sanitized_storage_key IS NULL
        OR sanitized_storage_key != storage_key
        """,
    )


def downgrade() -> None:
    """Remove document sanitization metadata."""

    op.drop_constraint(
        "ck_documents_sanitized_storage_key_distinct",
        "documents",
        type_="check",
    )

    op.drop_constraint(
        "ck_documents_sanitized_artifact_complete",
        "documents",
        type_="check",
    )

    op.drop_constraint(
        "ck_documents_sanitization_status_valid",
        "documents",
        type_="check",
    )

    op.drop_constraint(
        "uq_documents_sanitized_storage_key",
        "documents",
        type_="unique",
    )

    op.drop_index(
        "ix_documents_sanitization_status",
        table_name="documents",
    )

    op.drop_column("documents", "sanitization_failure_category")
    op.drop_column("documents", "index_version")
    op.drop_column("documents", "chunking_version")
    op.drop_column("documents", "embedding_model_version")
    op.drop_column("documents", "processing_version")
    op.drop_column("documents", "validation_version")
    op.drop_column("documents", "sanitization_completed_at")
    op.drop_column("documents", "sanitization_policy_version")
    op.drop_column("documents", "sanitized_content_sha256")
    op.drop_column("documents", "sanitized_storage_key")
    op.drop_column("documents", "sanitization_status")

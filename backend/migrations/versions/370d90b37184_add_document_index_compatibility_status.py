
"""add document index compatibility status

Revision ID: 370d90b37184
Revises: 188186038157
Create Date: 2026-12-02 12:02:16.416994

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "370d90b37184"
down_revision: Union[str, Sequence[str], None] = "188186038157"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column(
            "index_compatibility_status",
            sa.String(length=32),
            server_default="current",
            nullable=False,
        ),
    )

    op.create_check_constraint(
        op.f("ck_documents_index_compatibility_status_valid"),
        "documents",
        "index_compatibility_status IN "
        "('current', 'requires_reprocessing')",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_documents_index_compatibility_status_valid"),
        "documents",
        type_="check",
    )

    op.drop_column(
        "documents",
        "index_compatibility_status",
    )

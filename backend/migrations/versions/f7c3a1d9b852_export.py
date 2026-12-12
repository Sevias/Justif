"""accounting export: settings, batches

Revision ID: f7c3a1d9b852
Revises: e5b2c9f0a317
Create Date: 2026-12-12 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "f7c3a1d9b852"
down_revision: Union[str, Sequence[str], None] = "e5b2c9f0a317"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "export_settings",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("account_map", postgresql.JSONB(), nullable=False),
        sa.Column("tax_map", postgresql.JSONB(), nullable=False),
        sa.Column("journal", sa.String(length=100), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organization.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("organization_id"),
    )
    op.create_table(
        "export_batch",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("document_count", sa.Integer(), nullable=False),
        sa.Column("include_exported", sa.Boolean(), nullable=False),
        sa.Column("totals", postgresql.JSONB(), nullable=False),
        sa.Column("filename", sa.String(length=200), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organization.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["user_account.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_export_batch_organization_id", "export_batch", ["organization_id"])
    op.create_table(
        "export_batch_document",
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["batch_id"], ["export_batch.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["document.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("batch_id", "document_id"),
    )
    op.create_index("ix_export_batch_document_document_id", "export_batch_document", ["document_id"])


def downgrade() -> None:
    op.drop_table("export_batch_document")
    op.drop_table("export_batch")
    op.drop_table("export_settings")

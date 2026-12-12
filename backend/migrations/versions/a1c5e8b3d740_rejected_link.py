"""receipts a person rejected for a movement

Revision ID: a1c5e8b3d740
Revises: f7c3a1d9b852
Create Date: 2026-12-12 18:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "a1c5e8b3d740"
down_revision: Union[str, Sequence[str], None] = "f7c3a1d9b852"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "rejected_link",
        sa.Column("transaction_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["transaction_id"], ["bank_transaction.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["document.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("transaction_id", "document_id"),
    )
    op.create_index("ix_rejected_link_document_id", "rejected_link", ["document_id"])


def downgrade() -> None:
    op.drop_table("rejected_link")

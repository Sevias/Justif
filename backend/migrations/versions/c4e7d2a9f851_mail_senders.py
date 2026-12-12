"""mail senders: addresses whose forwarded documents are accepted

Revision ID: c4e7d2a9f851
Revises: b57b5521fe6d
Create Date: 2026-12-10 21:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "c4e7d2a9f851"
down_revision: Union[str, Sequence[str], None] = "b57b5521fe6d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "mail_sender",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("address", sa.String(length=320), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organization.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["user_account.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("address"),
    )
    op.create_index(
        op.f("ix_mail_sender_organization_id"), "mail_sender", ["organization_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_mail_sender_organization_id"), table_name="mail_sender")
    op.drop_table("mail_sender")

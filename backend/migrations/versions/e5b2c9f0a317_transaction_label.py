"""bank transaction label: why a movement is accepted without a receipt

Revision ID: e5b2c9f0a317
Revises: d8a1f3c6b274
Create Date: 2026-12-12 09:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "e5b2c9f0a317"
down_revision: Union[str, Sequence[str], None] = "d8a1f3c6b274"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("bank_transaction", sa.Column("label", sa.String(length=200), nullable=True))


def downgrade() -> None:
    op.drop_column("bank_transaction", "label")

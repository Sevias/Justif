"""document extra originals: other photos of the same receipt (verso)

Revision ID: d8a1f3c6b274
Revises: c4e7d2a9f851
Create Date: 2026-12-11 10:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "d8a1f3c6b274"
down_revision: Union[str, Sequence[str], None] = "c4e7d2a9f851"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "document",
        sa.Column(
            "extra_original_keys",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("document", "extra_original_keys")

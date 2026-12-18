"""index claims.policy_number

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_claims_policy_number", "claims", ["policy_number"])


def downgrade() -> None:
    op.drop_index("ix_claims_policy_number", table_name="claims")

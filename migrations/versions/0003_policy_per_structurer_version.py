"""one policy row per text and structurer version

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-17

The same policy text structured by a newer structurer is stored as a new row instead of
silently reusing the old structure. Existing rows and their validations are kept.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# 0001 created the unique constraint without a name. PostgreSQL names it itself; on SQLite
# the batch naming convention gives it one so that it can be dropped.
_SQLITE_NAMES = {"uq": "uq_%(table_name)s_%(column_0_name)s"}


def _old_constraint() -> str:
    if op.get_bind().dialect.name == "postgresql":
        return "policies_content_hash_key"
    return "uq_policies_content_hash"


def upgrade() -> None:
    with op.batch_alter_table("policies", naming_convention=_SQLITE_NAMES) as batch:
        batch.drop_constraint(_old_constraint(), type_="unique")
        batch.create_unique_constraint(
            "uq_policies_hash_version", ["content_hash", "prompt_version"]
        )


def downgrade() -> None:
    with op.batch_alter_table("policies", naming_convention=_SQLITE_NAMES) as batch:
        batch.drop_constraint("uq_policies_hash_version", type_="unique")
        batch.create_unique_constraint(_old_constraint(), ["content_hash"])

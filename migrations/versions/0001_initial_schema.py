"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def _document_columns() -> list[sa.Column[object]]:
    return [
        sa.Column("content_hash", sa.String(80), nullable=False, unique=True),
        sa.Column("normalized_text", sa.Text(), nullable=False),
        sa.Column("warnings", JSON, nullable=False),
        sa.Column("source_type", sa.String(20), nullable=False),
        sa.Column("extraction_model", sa.String(200), nullable=False),
        sa.Column("prompt_version", sa.String(50), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "policies",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("policy_number", sa.String(100), nullable=True),
        sa.Column("structured", JSON, nullable=False),
        *_document_columns(),
    )
    op.create_index("ix_policies_policy_number", "policies", ["policy_number"])

    op.create_table(
        "claims",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("claim_number", sa.String(100), nullable=True),
        sa.Column("policy_number", sa.String(100), nullable=True),
        sa.Column("facts", JSON, nullable=False),
        *_document_columns(),
    )
    op.create_index("ix_claims_claim_number", "claims", ["claim_number"])

    op.create_table(
        "validations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("claim_id", sa.Uuid(), sa.ForeignKey("claims.id"), nullable=False),
        sa.Column("policy_id", sa.Uuid(), sa.ForeignKey("policies.id"), nullable=False),
        sa.Column("decision", sa.String(20), nullable=False),
        sa.Column("confidence_score", sa.Double(), nullable=False),
        sa.Column("requires_review", sa.Boolean(), nullable=False),
        sa.Column("response", JSON, nullable=False),
        sa.Column("rule_trace", JSON, nullable=False),
        sa.Column("engine_version", sa.String(20), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("challenger_model", sa.String(200), nullable=True),
        sa.Column("prompt_version", sa.String(50), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_validations_claim_id", "validations", ["claim_id"])
    op.create_index("ix_validations_policy_id", "validations", ["policy_id"])
    op.create_index("ix_validations_decision", "validations", ["decision"])

    op.create_table(
        "llm_calls",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("subject_type", sa.String(20), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("purpose", sa.String(40), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("prompt_version", sa.String(50), nullable=False),
        sa.Column("response_raw", sa.Text(), nullable=False),
        sa.Column("tokens_in", sa.Integer(), nullable=True),
        sa.Column("tokens_out", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_llm_calls_subject_id", "llm_calls", ["subject_id"])


def downgrade() -> None:
    op.drop_table("llm_calls")
    op.drop_table("validations")
    op.drop_table("claims")
    op.drop_table("policies")

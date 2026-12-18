"""Repositories convert between ORM rows and domain models."""

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from claim_validator.persistence.orm import ClaimRow, LLMCallRow, PolicyRow, ValidationRow
from claim_validator.reasoning.llm_client import LLMResult


class PolicyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, policy_id: uuid.UUID) -> PolicyRow | None:
        return await self.session.get(PolicyRow, policy_id)

    async def by_hash(self, content_hash: str, structurer_version: str) -> PolicyRow | None:
        """The same text structured by an older structurer is not reused: it is read again."""
        return await self.session.scalar(
            select(PolicyRow).where(
                PolicyRow.content_hash == content_hash,
                PolicyRow.prompt_version == structurer_version,
            )
        )

    async def add(self, row: PolicyRow) -> PolicyRow:
        self.session.add(row)
        await self.session.flush()
        return row

    async def by_number(self, policy_number: str, limit: int = 20) -> Sequence[PolicyRow]:
        rows = await self.session.scalars(
            select(PolicyRow)
            .where(PolicyRow.policy_number == policy_number)
            .order_by(PolicyRow.created_at.desc())
            .limit(limit)
        )
        return rows.all()


class ClaimRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, claim_id: uuid.UUID) -> ClaimRow | None:
        return await self.session.get(ClaimRow, claim_id)

    async def by_hash(self, content_hash: str) -> ClaimRow | None:
        return await self.session.scalar(
            select(ClaimRow).where(ClaimRow.content_hash == content_hash)
        )

    async def add(self, row: ClaimRow) -> ClaimRow:
        self.session.add(row)
        await self.session.flush()
        return row

    async def by_policy_number(self, policy_number: str, limit: int = 50) -> Sequence[ClaimRow]:
        rows = await self.session.scalars(
            select(ClaimRow)
            .where(ClaimRow.policy_number == policy_number)
            .order_by(ClaimRow.created_at.desc())
            .limit(limit)
        )
        return rows.all()


class ValidationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, validation_id: uuid.UUID) -> ValidationRow | None:
        return await self.session.get(ValidationRow, validation_id)

    async def for_claim(self, claim_id: uuid.UUID, limit: int = 50) -> Sequence[ValidationRow]:
        rows = await self.session.scalars(
            select(ValidationRow)
            .where(ValidationRow.claim_id == claim_id)
            .order_by(ValidationRow.created_at.desc())
            .limit(limit)
        )
        return rows.all()

    async def for_policy(self, policy_id: uuid.UUID, limit: int = 50) -> Sequence[ValidationRow]:
        rows = await self.session.scalars(
            select(ValidationRow)
            .where(ValidationRow.policy_id == policy_id)
            .order_by(ValidationRow.created_at.desc())
            .limit(limit)
        )
        return rows.all()

    async def add(self, row: ValidationRow) -> ValidationRow:
        self.session.add(row)
        await self.session.flush()
        return row


class LLMCallRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def record(
        self, subject_type: str, subject_id: uuid.UUID, calls: Sequence[LLMResult[Any]]
    ) -> None:
        for call in calls:
            self.session.add(
                LLMCallRow(
                    subject_type=subject_type,
                    subject_id=subject_id,
                    purpose=call.purpose,
                    model=call.model,
                    prompt_version=call.prompt_version,
                    response_raw=call.raw,
                    tokens_in=call.tokens_in,
                    tokens_out=call.tokens_out,
                    latency_ms=call.latency_ms,
                )
            )
        await self.session.flush()

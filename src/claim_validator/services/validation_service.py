import asyncio
import time
import uuid
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from claim_validator.config import Settings
from claim_validator.domain.decision import ENGINE_VERSION, decide
from claim_validator.domain.models import (
    ChallengerVerdict,
    ClaimFacts,
    Decision,
    ElementJudgement,
    StructuredPolicy,
)
from claim_validator.domain.prechecks import check_gates
from claim_validator.ingestion.pseudonymize import pseudonymize
from claim_validator.persistence.db import Database
from claim_validator.persistence.orm import ValidationRow, utcnow
from claim_validator.persistence.repositories import (
    ClaimRepository,
    LLMCallRepository,
    PolicyRepository,
    ValidationRepository,
)
from claim_validator.reasoning.assessor import ASSESS_PROMPT, assess
from claim_validator.reasoning.challenger import CHALLENGE_PROMPT, challenge
from claim_validator.reasoning.guards import detect_instructions
from claim_validator.reasoning.llm_client import LLMClient, LLMResult
from claim_validator.services.errors import NotFoundError


@dataclass(frozen=True)
class Metadata:
    validation_id: uuid.UUID
    claim_id: uuid.UUID
    policy_id: uuid.UUID
    model: str
    challenger_model: str | None
    prompt_version: str
    engine_version: str
    rule_trace: list[str]
    latency_ms: int
    created_at: datetime


@dataclass(frozen=True)
class ValidationOutcome:
    decision: Decision
    metadata: Metadata


class ValidationService:
    def __init__(self, db: Database, llm: LLMClient, settings: Settings) -> None:
        self.db = db
        self.llm = llm
        self.settings = settings

    async def validate(self, claim_id: uuid.UUID, policy_id: uuid.UUID) -> ValidationOutcome:
        started = time.perf_counter()
        async with self.db.session() as session:
            claim_row = await ClaimRepository(session).get(claim_id)
            if claim_row is None:
                raise NotFoundError("claim", claim_id)
            policy_row = await PolicyRepository(session).get(policy_id)
            if policy_row is None:
                raise NotFoundError("policy", policy_id)
            policy = StructuredPolicy.model_validate(policy_row.structured)
            facts = ClaimFacts.model_validate(claim_row.facts)
            policy_text, claim_text = policy_row.normalized_text, claim_row.normalized_text

        gate = check_gates(policy, facts)  # raises PolicyMismatchError (409) before any LLM call
        document_notes = detect_instructions(claim_text, "claim") + detect_instructions(
            policy_text, "policy"
        )

        judgements: list[ElementJudgement] = []
        verdict: ChallengerVerdict | None = None
        calls: list[LLMResult[Any]] = []
        challenger_used = False
        if gate.stop is None:
            judgements, verdict, calls, challenger_used = await self._ask_llm(
                policy, facts, policy_text, claim_text
            )

        decision = decide(policy, facts, judgements, verdict, self.settings.engine, document_notes)
        latency_ms = int((time.perf_counter() - started) * 1000)
        prompt_version = "+".join([ASSESS_PROMPT] + ([CHALLENGE_PROMPT] if challenger_used else []))
        challenger_model = self.settings.challenger if challenger_used else None

        async with self.db.session() as session:
            row = await ValidationRepository(session).add(
                ValidationRow(
                    claim_id=claim_id,
                    policy_id=policy_id,
                    decision=decision.decision.value,
                    confidence_score=decision.confidence.score,
                    requires_review=decision.requires_human_review,
                    response=decision.model_dump(mode="json"),
                    rule_trace=decision.rule_trace,
                    engine_version=ENGINE_VERSION,
                    model=self.settings.llm_model,
                    challenger_model=challenger_model,
                    prompt_version=prompt_version,
                    latency_ms=latency_ms,
                    created_at=utcnow(),
                )
            )
            await LLMCallRepository(session).record("validation", row.id, calls)
            metadata = Metadata(
                validation_id=row.id,
                claim_id=claim_id,
                policy_id=policy_id,
                model=self.settings.llm_model,
                challenger_model=challenger_model,
                prompt_version=prompt_version,
                engine_version=ENGINE_VERSION,
                rule_trace=decision.rule_trace,
                latency_ms=latency_ms,
                created_at=row.created_at,
            )
        return ValidationOutcome(decision, metadata)

    async def _ask_llm(
        self, policy: StructuredPolicy, facts: ClaimFacts, policy_text: str, claim_text: str
    ) -> tuple[list[ElementJudgement], ChallengerVerdict | None, list[LLMResult[Any]], bool]:
        settings = self.settings
        claim_pseudo = pseudonymize(claim_text)
        policy_pseudo = pseudonymize(policy_text)

        assessment: Awaitable[tuple[list[ElementJudgement], LLMResult[Any] | None]] = assess(
            self.llm,
            settings.llm_model,
            policy,
            facts,
            claim_pseudo.text,
            claim_pseudo.hide,
            settings.llm_timeout_s,
        )
        if settings.challenger_mode == "off":
            judgements, assess_call = await assessment
            return judgements, None, [c for c in [assess_call] if c is not None], False

        challenged = challenge(
            self.llm,
            settings.challenger,
            policy_pseudo.text,
            claim_pseudo.text,
            policy.articles(),
            settings.llm_timeout_s,
        )
        (judgements, assess_call), (verdict, challenge_call) = await asyncio.gather(
            assessment, challenged
        )
        calls = [c for c in [assess_call, challenge_call] if c is not None]
        return judgements, verdict, calls, True

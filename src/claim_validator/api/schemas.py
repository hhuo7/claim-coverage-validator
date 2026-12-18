from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from claim_validator.domain.models import (
    Confidence,
    CoverageRef,
    DecisionKind,
    Deductible,
    Evidence,
    ExclusionRef,
    ItemOutcome,
    Note,
)
from claim_validator.ids import ClaimId, PolicyId, ValidationId


class DocumentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1)
    content_type: Literal["text/plain", "text/markdown"] = "text/markdown"


class MoneyOut(BaseModel):
    amount: Decimal
    currency: str


class PolicySummary(BaseModel):
    coverage_articles: list[str]
    exclusion_articles: list[str]
    deductible: MoneyOut | None
    period: dict[str, date | None]


class PolicyRef(BaseModel):
    id: PolicyId
    policy_number: str | None
    created_at: datetime


class ClaimRef(BaseModel):
    id: ClaimId
    claim_number: str | None
    created_at: datetime


class ValidationRef(BaseModel):
    id: ValidationId
    claim_id: ClaimId
    policy_id: PolicyId
    decision: DecisionKind
    requires_human_review: bool
    created_at: datetime


class PolicyOut(BaseModel):
    id: PolicyId
    policy_number: str | None
    content_hash: str
    summary: PolicySummary
    warnings: list[str]
    created_at: datetime


class ClaimSummary(BaseModel):
    fact_count: int
    damage_items: int


class ClaimOut(BaseModel):
    id: ClaimId
    claim_number: str | None
    policy_number: str | None
    matching_policies: list[PolicyRef] = Field(
        description="Stored policies whose number equals the claim's policy number, newest first."
    )
    content_hash: str
    summary: ClaimSummary
    warnings: list[str]
    created_at: datetime


class ClaimDetailOut(ClaimOut):
    validations: list[ValidationRef]
    facts: dict[str, Any]


class PolicyDetailOut(PolicyOut):
    claims: list[ClaimRef] = Field(
        description="Stored claims that name this policy number, newest first."
    )
    validations: list[ValidationRef]
    structured: dict[str, Any]


class ValidateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_id: ClaimId
    policy_id: PolicyId


class ValidationMetadataOut(BaseModel):
    validation_id: ValidationId
    claim_id: ClaimId
    policy_id: PolicyId
    model: str
    challenger_model: str | None
    prompt_version: str
    engine_version: str
    rule_trace: list[str]
    latency_ms: int
    created_at: datetime


class ValidationOut(BaseModel):
    decision: DecisionKind
    applicable_coverage: list[CoverageRef]
    applicable_exclusions: list[ExclusionRef]
    deductible: Deductible | None
    evidence: list[Evidence]
    confidence: Confidence
    notes: list[Note]
    requires_human_review: bool
    covered_items: list[ItemOutcome] | None = None
    uncovered_items: list[ItemOutcome] | None = None
    metadata: ValidationMetadataOut


class Problem(BaseModel):
    type: str
    title: str
    status: int
    detail: str
    instance: str | None = None

"""Shapes the LLM must return. Ids are restricted to the ones that exist."""

from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, create_model, field_validator, model_validator

from claim_validator.domain.facts import FACT_CATALOGUE, TESTABLE_FACTS
from claim_validator.domain.models import (
    DecisionKind,
    JudgementStatus,
    Operator,
    Provenance,
)
from claim_validator.reasoning.guards import judgement_problems


class _Out(BaseModel):
    model_config = ConfigDict(extra="ignore")


def _enum(values: list[str]) -> dict[str, Any]:
    return {"enum": values}


DocumentType = Literal["policy", "claim", "other"]
Subject = Literal["insured_vehicle", "third_party_property", "personal_belongings", "person"]
RawValue = str | float | bool | list[str] | None


# --- policy structuring -------------------------------------------------------


class LeafOut(_Out):
    kind: Literal["computable", "interpretive"]
    description: str
    fact: str | None = Field(default=None, json_schema_extra=_enum(sorted(TESTABLE_FACTS)))
    operator: Operator | None = None
    value: RawValue = None
    unit: str | None = None
    source_quote: str | None = None


class SubGroupOut(_Out):
    kind: Literal["group"]
    op: Literal["all_of", "any_of"]
    items: list[LeafOut]


class ConditionOut(_Out):
    op: Literal["all_of", "any_of"]
    items: list[LeafOut | SubGroupOut] = Field(min_length=1)


class IndicatorOut(_Out):
    fact: str = Field(json_schema_extra=_enum(sorted(TESTABLE_FACTS)))
    operator: Operator
    value: RawValue


class ClauseStructureOut(_Out):
    clause_id: str
    condition: ConditionOut | None = None
    subjects: list[Subject] = Field(default_factory=list)
    scope: Literal["claim", "item"] = "claim"
    applies_to_subjects: list[Subject] = Field(default_factory=list)
    indicators: list[IndicatorOut] = Field(default_factory=list)
    lifted_by_endorsement: str | None = None
    effect: Literal["none", "waive_deductible"] = "none"


class ScheduleOut(_Out):
    policy_number: str | None = None
    coverage_type: str | None = None
    vehicle_description: str | None = None
    vehicle_plate: str | None = None
    period_start: str | None = None
    period_end: str | None = None
    deductible_amount: str | float | None = None
    deductible_currency: str | None = "EUR"
    endorsements: list[str] = Field(default_factory=list)
    quotes: dict[str, str] = Field(
        default_factory=dict,
        description="Verbatim source lines keyed by: policy_number, period, deductible, "
        "vehicle_plate",
    )


class PolicyStructureOut(_Out):
    document_type: DocumentType
    schedule: ScheduleOut
    clauses: list[ClauseStructureOut]


class SegmentOut(_Out):
    article: str | None = None
    kind: Literal["coverage", "exclusion", "condition"]
    title: str
    quote: str


class SegmentationOut(_Out):
    document_type: DocumentType
    clauses: list[SegmentOut]


# --- claim extraction ---------------------------------------------------------


class FactOut(_Out):
    name: str = Field(json_schema_extra=_enum(sorted(FACT_CATALOGUE)))
    value: str | float | bool
    unit: str | None = None
    quote: str
    provenance: Provenance

    @field_validator("name")
    @classmethod
    def _known(cls, name: str) -> str:
        if name not in FACT_CATALOGUE:
            raise ValueError(f"unknown fact name {name!r}")
        return name


class DamageOut(_Out):
    description: str
    subject: Subject
    estimate: str | float | None = None
    quote: str
    provenance: Provenance


class ClaimExtractionOut(_Out):
    document_type: DocumentType
    facts: list[FactOut]
    damage_items: list[DamageOut] = Field(default_factory=list)


# --- assessment and challenger (built per call: ids are known only then) ------


class _JudgementBase(_Out):
    status: JudgementStatus
    rationale: str
    readings: list[str] = Field(default_factory=list)
    missing_fact: str | None = None
    self_confidence: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _rules(self) -> "_JudgementBase":
        problems = judgement_problems(
            self.status, list(getattr(self, "fact_ids", [])), self.readings, self.missing_fact
        )
        if problems:
            raise ValueError("; ".join(problems))
        return self


def _literal(values: list[str]) -> Any:
    return Literal[tuple(values)] if values else str


def assessment_schema(element_ids: list[str], fact_ids: list[str]) -> type[BaseModel]:
    element_type: Any = _literal(element_ids)
    fact_list: Any = list[_literal(fact_ids)]  # type: ignore[misc]
    judgement: Any = create_model(
        "ElementJudgement",
        __base__=_JudgementBase,
        element_id=(element_type, ...),
        fact_ids=(fact_list, Field(default_factory=list)),
    )
    expected = set(element_ids)

    def complete(model: BaseModel) -> BaseModel:
        seen = [j.element_id for j in getattr(model, "judgements", [])]
        missing = expected - set(seen)
        if missing:
            raise ValueError(f"missing judgements for: {', '.join(sorted(missing))}")
        if len(seen) != len(set(seen)):
            raise ValueError("each element must be judged exactly once")
        return model

    return cast(
        type[BaseModel],
        create_model(
            "Assessment",
            __base__=_Out,
            judgements=(list[judgement], ...),
            __validators__=cast(Any, {"complete": model_validator(mode="after")(complete)}),
        ),
    )


def challenger_schema(articles: list[str]) -> type[BaseModel]:
    article_list: Any = list[_literal(articles)]  # type: ignore[misc]
    return cast(
        type[BaseModel],
        create_model(
            "ChallengerVerdict",
            __base__=_Out,
            decision=(DecisionKind, ...),
            coverage_articles=(article_list, Field(default_factory=list)),
            exclusion_articles=(article_list, Field(default_factory=list)),
            deductible_applies=(bool | None, None),
            rationale=(str, ...),
        ),
    )

"""Domain models shared by ingestion, the decision engine and the API."""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from claim_validator.domain.facts import (
    FACT_CATALOGUE,
    TESTABLE_FACTS,
    FactValue,
    coerce,
    to_date,
)


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- provenance and citations -------------------------------------------------


class Provenance(StrEnum):
    OFFICIAL_RECORD = "official_record"
    CLAIM_FORM = "claim_form"
    NARRATIVE = "narrative"
    POLICYHOLDER_STATEMENT = "policyholder_statement"

    @property
    def weight(self) -> float:
        return _PROVENANCE_WEIGHT[self]


_PROVENANCE_WEIGHT = {
    Provenance.OFFICIAL_RECORD: 1.0,
    Provenance.CLAIM_FORM: 0.8,
    Provenance.NARRATIVE: 0.6,
    Provenance.POLICYHOLDER_STATEMENT: 0.4,
}


class Verification(StrEnum):
    VERIFIED = "verified"
    APPROXIMATE = "approximate"
    UNVERIFIED = "unverified"

    @property
    def counts(self) -> bool:
        return self is not Verification.UNVERIFIED


class SourceRef(_Model):
    """A quote located in a stored document. `quote` is cut from the document by span."""

    quote: str
    span: tuple[int, int] | None = None
    verification: Verification = Verification.UNVERIFIED


# --- claim facts --------------------------------------------------------------


class Fact(_Model):
    fact_id: str
    name: str
    value: FactValue
    unit: str | None = None
    provenance: Provenance
    source: SourceRef

    @model_validator(mode="before")
    @classmethod
    def _coerce_value(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("name") in FACT_CATALOGUE:
            data = {**data, "value": coerce(FACT_CATALOGUE[data["name"]], data.get("value"))}
        return data


class DamageItem(_Model):
    item_id: str
    description: str
    subject: Literal["insured_vehicle", "third_party_property", "personal_belongings", "person"]
    estimate: Decimal | None = None
    provenance: Provenance
    source: SourceRef


class ClaimFacts(_Model):
    facts: list[Fact] = Field(default_factory=list)
    damage_items: list[DamageItem] = Field(default_factory=list)

    def named(self, name: str) -> list[Fact]:
        return [f for f in self.facts if f.name == name]

    def first_value(self, name: str) -> FactValue | None:
        found = self.named(name)
        return found[0].value if found else None

    def by_id(self, fact_id: str) -> Fact | DamageItem | None:
        for fact in self.facts:
            if fact.fact_id == fact_id:
                return fact
        for item in self.damage_items:
            if item.item_id == fact_id:
                return item
        return None

    def ids(self) -> list[str]:
        return [f.fact_id for f in self.facts] + [i.item_id for i in self.damage_items]


# --- policy structure ---------------------------------------------------------


class Operator(StrEnum):
    EQ = "=="
    NE = "!="
    LT = "<"
    LE = "<="
    GT = ">"
    GE = ">="
    IN = "in"
    CONTAINS = "contains"


ElementValue = str | bool | Decimal | date | list[str]


def _coerce_operand(data: Any) -> Any:
    """Type an operand by the fact it is compared with, so JSON round trips keep types."""
    if not isinstance(data, dict):
        return data
    fact, operator, raw = data.get("fact"), data.get("operator"), data.get("value")
    if fact not in TESTABLE_FACTS:
        raise ValueError(f"unknown fact {fact!r}")
    spec = TESTABLE_FACTS[fact]
    if operator in (Operator.IN, Operator.IN.value):
        items = raw if isinstance(raw, list) else [raw]
        value: Any = [str(coerce(spec, item)) for item in items]
    else:
        value = coerce(spec, raw)
    return {**data, "value": value}


class ComputableElement(_Model):
    kind: Literal["computable"] = "computable"
    element_id: str
    description: str
    fact: str
    operator: Operator
    value: ElementValue
    unit: str | None = None
    source: SourceRef | None = None

    @model_validator(mode="before")
    @classmethod
    def _typed_value(cls, data: Any) -> Any:
        return _coerce_operand(data)


class InterpretiveElement(_Model):
    kind: Literal["interpretive"] = "interpretive"
    element_id: str
    description: str
    source: SourceRef | None = None


class Group(_Model):
    kind: Literal["group"] = "group"
    op: Literal["all_of", "any_of"]
    items: list["Condition"]


Element = ComputableElement | InterpretiveElement
Condition = Annotated[ComputableElement | InterpretiveElement | Group, Field(discriminator="kind")]
Group.model_rebuild()


def iter_elements(condition: ComputableElement | InterpretiveElement | Group) -> Iterator[Element]:
    if isinstance(condition, Group):
        for item in condition.items:
            yield from iter_elements(item)
    else:
        yield condition


class ClauseKind(StrEnum):
    COVERAGE = "coverage"
    EXCLUSION = "exclusion"
    CONDITION = "condition"


class ExclusionScope(StrEnum):
    CLAIM = "claim"
    ITEM = "item"


class ClauseEffect(StrEnum):
    NONE = "none"
    WAIVE_DEDUCTIBLE = "waive_deductible"


class FactTest(_Model):
    """A simple fact test, used for exclusion indicators."""

    fact: str
    operator: Operator
    value: ElementValue

    @model_validator(mode="before")
    @classmethod
    def _typed_value(cls, data: Any) -> Any:
        return _coerce_operand(data)


class Clause(_Model):
    clause_id: str
    article: str | None = None
    kind: ClauseKind
    title: str
    text: str
    span: tuple[int, int]
    condition: Condition | None = None
    # coverage: which damage subjects the clause pays for
    subjects: list[str] = Field(default_factory=list)
    # exclusions
    scope: ExclusionScope = ExclusionScope.CLAIM
    applies_to_subjects: list[str] = Field(default_factory=list)
    indicators: list[FactTest] = Field(default_factory=list)
    lifted_by_endorsement: str | None = None
    # conditions
    effect: ClauseEffect = ClauseEffect.NONE

    @property
    def reference(self) -> str:
        return f"Article {self.article}" if self.article else self.title

    def elements(self) -> list[Element]:
        return list(iter_elements(self.condition)) if self.condition is not None else []


class Money(_Model):
    amount: Decimal
    currency: str = "EUR"


class Schedule(_Model):
    policy_number: str | None = None
    coverage_type: str | None = None
    vehicle_description: str | None = None
    vehicle_plate: str | None = None
    period_start: date | None = None
    period_end: date | None = None
    deductible: Money | None = None
    endorsements: list[str] = Field(default_factory=list)
    sources: dict[str, SourceRef] = Field(default_factory=dict)

    @field_validator("period_start", "period_end", mode="before")
    @classmethod
    def _dates(cls, raw: Any) -> date | None:
        return None if raw in (None, "") else to_date(raw)


class StructuredPolicy(_Model):
    schedule: Schedule
    clauses: list[Clause]

    def of_kind(self, kind: ClauseKind) -> list[Clause]:
        return [c for c in self.clauses if c.kind is kind]

    @property
    def waiver(self) -> Clause | None:
        for clause in self.clauses:
            if clause.effect is ClauseEffect.WAIVE_DEDUCTIBLE:
                return clause
        return None

    def elements(self) -> list[Element]:
        return [e for c in self.clauses for e in c.elements()]

    def articles(self) -> list[str]:
        return [c.article for c in self.clauses if c.article]


# --- LLM assessments ----------------------------------------------------------


class JudgementStatus(StrEnum):
    SATISFIED = "SATISFIED"
    NOT_SATISFIED = "NOT_SATISFIED"
    UNKNOWN = "UNKNOWN"
    AMBIGUOUS = "AMBIGUOUS"


class ElementJudgement(_Model):
    element_id: str
    status: JudgementStatus
    fact_ids: list[str] = Field(default_factory=list)
    rationale: str
    readings: list[str] = Field(default_factory=list)
    missing_fact: str | None = None
    self_confidence: float = Field(ge=0.0, le=1.0)


class DecisionKind(StrEnum):
    COVERED = "COVERED"
    NOT_COVERED = "NOT_COVERED"
    PARTIAL = "PARTIAL"
    UNCERTAIN = "UNCERTAIN"

    @property
    def decisive(self) -> bool:
        return self in (DecisionKind.COVERED, DecisionKind.NOT_COVERED)


class ChallengerVerdict(_Model):
    decision: DecisionKind
    coverage_articles: list[str] = Field(default_factory=list)
    exclusion_articles: list[str] = Field(default_factory=list)
    deductible_applies: bool | None = None
    rationale: str


# --- decision output ----------------------------------------------------------


class CoverageRef(_Model):
    article: str | None
    title: str
    text: str


class ExclusionStatus(StrEnum):
    APPLIES = "APPLIES"
    MAY_APPLY = "MAY_APPLY"


class ExclusionRef(_Model):
    article: str | None
    text: str
    status: ExclusionStatus
    reasoning: str


class Deductible(_Model):
    amount: Decimal
    currency: str
    waived: bool
    basis: str


Supports = Literal["coverage", "exclusion", "deductible", "gate"]


class Evidence(_Model):
    source: Literal["policy", "claim"]
    reference: str
    quote: str
    span: tuple[int, int] | None
    verification: Verification
    supports: Supports


class ConfidenceLevel(StrEnum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class Confidence(_Model):
    score: float
    level: ConfidenceLevel
    factors: dict[str, float]


class Severity(StrEnum):
    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


class Note(_Model):
    severity: Severity
    code: str
    message: str


class ItemOutcome(_Model):
    description: str
    estimate: Decimal | None
    reason: str


class Decision(_Model):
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
    rule_trace: list[str]

"""Domain objects for unit tests, built by running the real ingestion over the samples."""

import asyncio
from datetime import date
from decimal import Decimal
from functools import cache
from typing import Any

from claim_validator.domain.models import (
    ChallengerVerdict,
    ClaimFacts,
    DecisionKind,
    ElementJudgement,
    Fact,
    JudgementStatus,
    Provenance,
    SourceRef,
    StructuredPolicy,
    Verification,
)
from claim_validator.ingestion.claim_extractor import extract_claim
from claim_validator.ingestion.normalize import normalize
from claim_validator.ingestion.policy_structurer import structure_policy
from claim_validator.ingestion.pseudonymize import pseudonymize
from tests.fakes import llm_fixture, sample, sample_llm


@cache
def policy_text() -> str:
    return normalize(sample("policy"))


@cache
def claim_text(key: str) -> str:
    return normalize(sample(f"claim_{key}"))


@cache
def sample_policy() -> StructuredPolicy:
    text = policy_text()
    result = asyncio.run(structure_policy(sample_llm(), "fake", text, pseudonymize(text), 5))
    return result.policy


@cache
def sample_facts(key: str) -> ClaimFacts:
    text = claim_text(key)
    result = asyncio.run(extract_claim(sample_llm(), "fake", text, pseudonymize(text), 5))
    return result.facts


def judgements(key: str) -> list[ElementJudgement]:
    return [
        ElementJudgement.model_validate(j) for j in llm_fixture(f"assess_claim_{key}")["judgements"]
    ]


def verdict(key: str) -> ChallengerVerdict:
    return ChallengerVerdict.model_validate(llm_fixture(f"challenge_claim_{key}"))


def challenger(
    decision: DecisionKind,
    *,
    coverage: tuple[str, ...] = ("3.2",),
    exclusions: tuple[str, ...] = (),
) -> ChallengerVerdict:
    return ChallengerVerdict(
        decision=decision,
        coverage_articles=list(coverage),
        exclusion_articles=list(exclusions),
        rationale="Independent reading.",
    )


def judgement(element_id: str, status: JudgementStatus, **extra: Any) -> ElementJudgement:
    defaults: dict[str, Any] = {"rationale": "test", "self_confidence": 0.9}
    if status is JudgementStatus.SATISFIED:
        defaults["fact_ids"] = ["f1"]
    if status is JudgementStatus.AMBIGUOUS:
        defaults["readings"] = ["one reading", "another reading"]
    if status is JudgementStatus.UNKNOWN:
        defaults["missing_fact"] = "something"
    return ElementJudgement(element_id=element_id, status=status, **{**defaults, **extra})


def with_judgement(
    base: list[ElementJudgement], replacement: ElementJudgement
) -> list[ElementJudgement]:
    return [replacement if j.element_id == replacement.element_id else j for j in base]


def make_fact(
    fact_id: str,
    name: str,
    value: str | bool | Decimal | date | float,
    *,
    provenance: Provenance = Provenance.CLAIM_FORM,
    unit: str | None = None,
    verification: Verification = Verification.VERIFIED,
    quote: str | None = None,
) -> Fact:
    return Fact.model_validate(
        {
            "fact_id": fact_id,
            "name": name,
            "value": value,
            "unit": unit,
            "provenance": provenance,
            "source": SourceRef(
                quote=quote or f"{name}: {value}",
                span=(0, 1) if verification.counts else None,
                verification=verification,
            ),
        }
    )


def add_fact(facts: ClaimFacts, name: str, value: Any, **options: Any) -> ClaimFacts:
    fact = make_fact(f"f{len(facts.facts) + 1}", name, value, **options)
    return facts.model_copy(update={"facts": [*facts.facts, fact]})


def drop_facts(facts: ClaimFacts, *names: str) -> ClaimFacts:
    return facts.model_copy(update={"facts": [f for f in facts.facts if f.name not in names]})


def set_fact(facts: ClaimFacts, name: str, value: Any, **options: Any) -> ClaimFacts:
    """Replace every observation of `name` with one new value, keeping the first fact id."""
    found = facts.named(name)
    fact_id = found[0].fact_id if found else f"f{len(facts.facts) + 1}"
    fact = make_fact(fact_id, name, value, **options)
    kept = [f for f in facts.facts if f.name != name]
    return facts.model_copy(update={"facts": [*kept, fact]})

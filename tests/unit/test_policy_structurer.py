import copy
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from claim_validator.domain.models import (
    ClauseEffect,
    ClauseKind,
    ComputableElement,
    Group,
    InterpretiveElement,
    Verification,
)
from claim_validator.ingestion.errors import SegmentationError, WrongDocumentTypeError
from claim_validator.ingestion.policy_structurer import StructuringResult, structure_policy
from claim_validator.ingestion.pseudonymize import pseudonymize
from tests.builders import policy_text
from tests.fakes import FakeLLMClient, llm_fixture


def structure_output(**changes: Any) -> dict[str, Any]:
    data = copy.deepcopy(llm_fixture("structure_policy"))
    data.update(changes)
    return data


def clause_out(data: dict[str, Any], clause_id: str) -> dict[str, Any]:
    found: dict[str, Any] = next(c for c in data["clauses"] if c["clause_id"] == clause_id)
    return found


async def run(llm: FakeLLMClient, text: str | None = None) -> StructuringResult:
    text = text or policy_text()
    return await structure_policy(llm, "fake", text, pseudonymize(text), 5)


async def test_the_sample_policy_is_structured_without_warnings() -> None:
    result = await run(FakeLLMClient().on("structure_policy", structure_output()))
    policy = result.policy
    assert result.warnings == []
    assert policy.schedule.policy_number == "POL-2024-CAR-00142"
    assert (policy.schedule.period_start, policy.schedule.period_end) == (
        date(2024, 1, 1),
        date(2024, 12, 31),
    )
    assert policy.schedule.deductible is not None
    assert policy.schedule.deductible.amount == Decimal("250.00")
    assert policy.schedule.sources["period"].verification is Verification.VERIFIED
    assert len(policy.of_kind(ClauseKind.COVERAGE)) == 4
    assert len(policy.of_kind(ClauseKind.EXCLUSION)) == 4
    assert policy.waiver is not None
    assert policy.waiver.effect is ClauseEffect.WAIVE_DEDUCTIBLE
    assert policy.articles() == ["3.1", "3.2", "3.3", "3.4", "5.1", "5.2", "5.3", "5.4"]


async def test_clause_text_comes_from_the_document_not_the_model() -> None:
    result = await run(FakeLLMClient().on("structure_policy", structure_output()))
    text = policy_text()
    for clause in result.policy.clauses:
        assert text[clause.span[0] : clause.span[1]] == clause.text
        for element in clause.elements():
            if element.source is not None:
                assert element.source.span is not None
                assert text[element.source.span[0] : element.source.span[1]] == element.source.quote


async def test_element_ids_are_assigned_in_code() -> None:
    result = await run(FakeLLMClient().on("structure_policy", structure_output()))
    racing = next(c for c in result.policy.clauses if c.article == "5.2")
    assert [e.element_id for e in racing.elements()] == ["pol:art-5.2/e1", "pol:art-5.2/e2"]
    assert isinstance(racing.elements()[0], InterpretiveElement)
    assert isinstance(racing.elements()[1], ComputableElement)


async def test_the_document_wins_over_the_model_on_schedule_fields() -> None:
    data = structure_output()
    data["schedule"] = {
        **data["schedule"],
        "policy_number": "POL-2024-CAR-00143",
        "deductible_amount": "500",
        "period_end": "2025-12-31",
    }
    result = await run(FakeLLMClient().on("structure_policy", data))
    schedule = result.policy.schedule
    assert schedule.policy_number == "POL-2024-CAR-00142"
    assert schedule.deductible is not None
    assert schedule.deductible.amount == Decimal("250.00")
    assert schedule.period_end == date(2024, 12, 31)
    assert len(result.warnings) == 3


async def test_the_personal_data_never_reaches_the_model() -> None:
    llm = FakeLLMClient().on("structure_policy", structure_output())
    await run(llm)
    prompt = llm.calls_for("structure_policy")[0].user
    assert "Jan de Vries" not in prompt
    assert "Keizersgracht" not in prompt
    assert "POL-2024-CAR-00142" in prompt


async def test_an_invalid_computable_test_becomes_an_interpretive_condition() -> None:
    data = structure_output()
    clause_out(data, "pol:art-5.3")["condition"]["items"][0]["value"] = "quite a lot"
    result = await run(FakeLLMClient().on("structure_policy", data))
    dui = next(c for c in result.policy.clauses if c.article == "5.3")
    assert isinstance(dui.elements()[0], InterpretiveElement)
    assert any("pol:art-5.3/e1" in w and "interpretive" in w for w in result.warnings)


async def test_an_invented_source_quote_is_dropped() -> None:
    data = structure_output()
    clause_out(data, "pol:art-5.1")["condition"]["items"][0]["source_quote"] = "wilful misconduct"
    result = await run(FakeLLMClient().on("structure_policy", data))
    intent = next(c for c in result.policy.clauses if c.article == "5.1")
    assert intent.elements()[0].source is None
    assert any("source quote not found" in w for w in result.warnings)


async def test_a_clause_the_model_skipped_stays_unresolved() -> None:
    data = structure_output()
    data["clauses"] = [c for c in data["clauses"] if c["clause_id"] != "pol:art-5.4"]
    result = await run(FakeLLMClient().on("structure_policy", data))
    hire = next(c for c in result.policy.clauses if c.article == "5.4")
    assert hire.condition is None
    assert any("pol:art-5.4" in w for w in result.warnings)


async def test_a_claim_sent_as_a_policy_is_rejected() -> None:
    llm = FakeLLMClient().on("structure_policy", structure_output(document_type="claim"))
    with pytest.raises(WrongDocumentTypeError):
        await run(llm)


UNSTRUCTURED = """Policy Number: P-77
Coverage Period: 1 January 2024 - 31 December 2024
Deductible: EUR 100.00

We pay for damage to your car caused by fire.
We do not pay for damage while racing."""


async def test_a_policy_without_article_numbers_is_segmented_by_the_model() -> None:
    llm = (
        FakeLLMClient()
        .on(
            "segment_policy",
            {
                "document_type": "policy",
                "clauses": [
                    {
                        "kind": "coverage",
                        "title": "Fire",
                        "quote": "We pay for damage to your car caused by fire.",
                    },
                    {
                        "kind": "exclusion",
                        "title": "Racing",
                        "quote": "We do not pay for damage while racing.",
                    },
                    {
                        "kind": "exclusion",
                        "title": "War",
                        "quote": "We do not pay for acts of war.",
                    },
                ],
            },
        )
        .on(
            "structure_policy",
            {
                "document_type": "policy",
                "schedule": {},
                "clauses": [
                    {
                        "clause_id": "pol:coverage-1",
                        "condition": {
                            "op": "all_of",
                            "items": [
                                {
                                    "kind": "computable",
                                    "description": "fire",
                                    "fact": "incident.cause",
                                    "operator": "==",
                                    "value": "fire",
                                }
                            ],
                        },
                    },
                    {
                        "clause_id": "pol:exclusion-1",
                        "condition": {
                            "op": "all_of",
                            "items": [{"kind": "interpretive", "description": "racing"}],
                        },
                    },
                ],
            },
        )
    )
    result = await run(llm, UNSTRUCTURED)
    ids = [c.clause_id for c in result.policy.clauses]
    assert ids == ["pol:coverage-1", "pol:exclusion-1"]  # the invented clause is not kept
    assert result.policy.schedule.policy_number == "P-77"
    assert [c.purpose for c in result.calls] == ["segment_policy", "structure_policy"]


async def test_segmentation_that_finds_nothing_is_an_error() -> None:
    llm = FakeLLMClient().on(
        "segment_policy",
        {
            "document_type": "policy",
            "clauses": [{"kind": "coverage", "title": "x", "quote": "not in the text"}],
        },
    )
    with pytest.raises(SegmentationError):
        await run(llm, "Just some words without any clauses.")


async def test_a_claim_is_rejected_already_at_segmentation() -> None:
    llm = FakeLLMClient().on("segment_policy", {"document_type": "claim", "clauses": []})
    with pytest.raises(WrongDocumentTypeError):
        await run(llm, "Claim Number: CLM-1. The car was hit.")
    assert llm.calls_for("structure_policy") == []


# Regression: the first live run (2026-12-17) structured Art. 5.2 as a pure field test, so the
# policyholder's "no competitive element" decided the exclusion and Claim C became COVERED.
LIVE_ART_5_2 = {
    "clause_id": "pol:art-5.2",
    "condition": {
        "op": "all_of",
        "items": [
            {
                "kind": "computable",
                "description": "Incident took place on a closed circuit",
                "fact": "incident.location_type",
                "operator": "==",
                "value": "closed_circuit",
                "source_quote": "on closed circuits",
            },
            {
                "kind": "group",
                "op": "any_of",
                "items": [
                    {
                        "kind": "computable",
                        "description": "Activity had a competitive element",
                        "fact": "activity.competitive",
                        "operator": "==",
                        "value": True,
                        "source_quote": "competitive driving events",
                    },
                    {
                        "kind": "computable",
                        "description": "Activity involved timed laps or runs",
                        "fact": "activity.timed",
                        "operator": "==",
                        "value": True,
                        "source_quote": "time trials",
                    },
                ],
            },
        ],
    },
    "indicators": [
        {"fact": "incident.location_type", "operator": "==", "value": "closed_circuit"},
        {"fact": "activity.competitive", "operator": "==", "value": True},
    ],
}


def with_live_art_5_2() -> dict[str, Any]:
    data = structure_output()
    data["clauses"] = [
        LIVE_ART_5_2 if c["clause_id"] == "pol:art-5.2" else c for c in data["clauses"]
    ]
    return data


async def test_a_judgement_fact_never_becomes_a_computable_test() -> None:
    result = await run(FakeLLMClient().on("structure_policy", with_live_art_5_2()))
    clause = next(c for c in result.policy.clauses if c.article == "5.2")
    assert isinstance(clause.condition, Group)
    on_circuit, alternatives = clause.condition.items
    assert isinstance(on_circuit, ComputableElement)
    assert isinstance(alternatives, Group)
    competitive, timed = alternatives.items
    assert isinstance(competitive, InterpretiveElement)
    assert '"competitive driving events"' in competitive.description
    assert isinstance(timed, ComputableElement)
    assert any("activity.competitive is a judgement fact" in w for w in result.warnings)
    # Indicators only decide whether the insurer must look further, so they may keep it.
    assert [i.fact for i in clause.indicators] == ["incident.location_type", "activity.competitive"]


# Regression: run 3 of the live evaluation (2026-12-18) added "alcohol involved" as its own
# alternative of Art. 5.3, so a BAC of 0.5, which the policy allows, denied the claim.
LIVE_ART_5_3 = {
    "clause_id": "pol:art-5.3",
    "condition": {
        "kind": "group",
        "op": "any_of",
        "items": [
            {
                "kind": "computable",
                "description": "Blood alcohol content exceeded 0.5 per mille",
                "fact": "driver.bac",
                "operator": ">",
                "value": 0.5,
                "source_quote": "BAC > 0.5",
            },
            {
                "kind": "computable",
                "description": "Alcohol was involved in the incident",
                "fact": "driver.alcohol_involved",
                "operator": "==",
                "value": True,
                "source_quote": "Driving under the influence of alcohol",
            },
            {
                "kind": "computable",
                "description": "Controlled substances were involved",
                "fact": "driver.substances_involved",
                "operator": "==",
                "value": True,
                "source_quote": "any controlled substance",
            },
        ],
    },
    "indicators": [
        {"fact": "driver.bac", "operator": ">", "value": 0.5},
        {"fact": "driver.alcohol_involved", "operator": "==", "value": True},
        {"fact": "driver.substances_involved", "operator": "==", "value": True},
    ],
}


async def test_alcohol_involved_cannot_decide_the_alcohol_exclusion() -> None:
    data = structure_output()
    data["clauses"] = [
        LIVE_ART_5_3 if c["clause_id"] == "pol:art-5.3" else c for c in data["clauses"]
    ]
    result = await run(FakeLLMClient().on("structure_policy", data))
    clause = next(c for c in result.policy.clauses if c.article == "5.3")
    assert isinstance(clause.condition, Group)
    bac, alcohol, substances = clause.condition.items
    assert isinstance(bac, ComputableElement)
    assert isinstance(alcohol, InterpretiveElement)
    assert isinstance(substances, ComputableElement)
    assert any("driver.alcohol_involved is a judgement fact" in w for w in result.warnings)


async def test_the_structurer_is_told_which_facts_are_judgements() -> None:
    llm = FakeLLMClient().on("structure_policy", structure_output())
    await run(llm)
    (call,) = llm.calls_for("structure_policy")
    line = next(x for x in call.user.splitlines() if x.startswith("- activity.competitive"))
    assert "never use it in a computable leaf" in line
    assert "judgement" not in next(
        x for x in call.user.splitlines() if x.startswith("- activity.timed")
    )

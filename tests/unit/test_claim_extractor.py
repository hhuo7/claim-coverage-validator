import copy
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from claim_validator.domain.models import Provenance, Verification
from claim_validator.ingestion.claim_extractor import ExtractionResult, extract_claim
from claim_validator.ingestion.errors import WrongDocumentTypeError
from claim_validator.ingestion.pseudonymize import pseudonymize
from tests.builders import claim_text
from tests.fakes import FakeLLMClient, llm_fixture


def extraction(key: str) -> dict[str, Any]:
    return copy.deepcopy(llm_fixture(f"extract_claim_{key}"))


def fact_out(data: dict[str, Any], name: str) -> dict[str, Any]:
    found: dict[str, Any] = next(f for f in data["facts"] if f["name"] == name)
    return found


async def run(data: dict[str, Any], key: str = "a") -> tuple[ExtractionResult, FakeLLMClient]:
    llm = FakeLLMClient().on("extract_claim", data)
    text = claim_text(key)
    return await extract_claim(llm, "fake", text, pseudonymize(text), 5), llm


async def test_sample_claim_facts_are_typed_and_verified() -> None:
    result, _ = await run(extraction("b"), "b")
    facts = result.facts
    assert result.warnings == []
    assert facts.first_value("incident.date") == date(2024, 11, 3)
    assert facts.first_value("driver.bac") == Decimal("0.9")
    assert facts.first_value("third_party.involved") is False
    assert facts.first_value("estimate.total") == Decimal(8200)
    assert [f.fact_id for f in facts.facts] == [f"f{n}" for n in range(1, len(facts.facts) + 1)]
    assert all(f.source.verification is Verification.VERIFIED for f in facts.facts)
    assert facts.damage_items[0].item_id == "d1"
    assert facts.damage_items[0].estimate == Decimal(8200)


async def test_quotes_are_cut_from_the_stored_text() -> None:
    result, _ = await run(extraction("a"))
    text = claim_text("a")
    for fact in result.facts.facts:
        assert fact.source.span is not None
        assert text[fact.source.span[0] : fact.source.span[1]] == fact.source.quote


async def test_the_form_field_wins_when_the_model_misreads_it() -> None:
    data = extraction("a")
    fact_out(data, "claim.number")["value"] = "CLM-2024-00335"
    fact_out(data, "incident.date")["value"] = "2024-10-15"
    result, _ = await run(data)
    assert result.facts.first_value("claim.number") == "CLM-2024-00334"
    assert result.facts.first_value("incident.date") == date(2024, 10, 14)
    assert len(result.warnings) == 2


async def test_a_form_field_the_model_missed_is_filled_in() -> None:
    data = extraction("a")
    data["facts"] = [f for f in data["facts"] if f["name"] != "claim.policy_number"]
    result, _ = await run(data)
    filled = result.facts.named("claim.policy_number")
    assert [f.value for f in filled] == ["POL-2024-CAR-00142"]
    assert filled[0].provenance is Provenance.CLAIM_FORM
    assert filled[0].source.verification is Verification.VERIFIED


async def test_an_invented_quote_is_kept_but_marked_unverified() -> None:
    data = extraction("a")
    fact_out(data, "policyholder.at_fault")["quote"] = "The policyholder was completely blameless."
    result, _ = await run(data)
    fact = result.facts.named("policyholder.at_fault")[0]
    assert fact.source.verification is Verification.UNVERIFIED
    assert any("policyholder.at_fault" in w for w in result.warnings)


async def test_a_value_outside_the_catalogue_is_dropped() -> None:
    data = extraction("a")
    fact_out(data, "incident.cause")["value"] = "meteor"
    result, _ = await run(data)
    assert result.facts.named("incident.cause") == []
    assert any("incident.cause" in w for w in result.warnings)


async def test_the_model_sees_pseudonymized_text() -> None:
    _, llm = await run(extraction("a"))
    prompt = llm.calls_for("extract_claim")[0].user
    assert "Jan de Vries" not in prompt
    assert "[HOLDER]" in prompt


async def test_a_policy_sent_as_a_claim_is_rejected() -> None:
    data = extraction("a")
    data["document_type"] = "policy"
    with pytest.raises(WrongDocumentTypeError):
        await run(data)

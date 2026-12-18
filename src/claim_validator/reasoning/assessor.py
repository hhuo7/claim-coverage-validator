"""The interpretive assessment: one LLM call over every interpretive element."""

from collections.abc import Callable
from typing import Any

from claim_validator.domain.models import (
    ClaimFacts,
    Clause,
    ElementJudgement,
    InterpretiveElement,
    StructuredPolicy,
)
from claim_validator.reasoning import prompts
from claim_validator.reasoning.llm_client import LLMClient, LLMResult
from claim_validator.reasoning.schemas import assessment_schema

ASSESS_PROMPT = "assess_v1"


def interpretive_elements(policy: StructuredPolicy) -> list[tuple[Clause, InterpretiveElement]]:
    return [
        (clause, element)
        for clause in policy.clauses
        for element in clause.elements()
        if isinstance(element, InterpretiveElement)
    ]


def render_facts(facts: ClaimFacts, hide: Callable[[str], str]) -> str:
    lines = [
        f"- {f.fact_id} | {f.name} = {f.value}{' ' + f.unit if f.unit else ''} "
        f"| {f.provenance.value} | quote: {hide(f.source.quote)!r}"
        for f in facts.facts
    ]
    lines += [
        f"- {i.item_id} | damage item: {i.description} ({i.subject}) "
        f"| {i.provenance.value} | quote: {hide(i.source.quote)!r}"
        for i in facts.damage_items
    ]
    return "\n".join(lines) or "(no facts)"


async def assess(
    llm: LLMClient,
    model: str,
    policy: StructuredPolicy,
    facts: ClaimFacts,
    claim_text: str,
    hide: Callable[[str], str],
    timeout_s: float,
) -> tuple[list[ElementJudgement], LLMResult[Any] | None]:
    """`claim_text` must already be pseudonymized; `hide` pseudonymizes fact quotes."""
    targets = interpretive_elements(policy)
    if not targets:
        return [], None

    conditions = "\n".join(
        f"- element_id: {element.element_id}\n"
        f"  clause: {clause.reference} ({clause.kind.value}): {clause.text}\n"
        f"  condition: {element.description}"
        for clause, element in targets
    )
    user = (
        f"Conditions to judge:\n{conditions}\n\n"
        f"Claim facts:\n{render_facts(facts, hide)}\n\n"
        f"<claim>\n{claim_text}\n</claim>"
    )
    schema = assessment_schema([e.element_id for _, e in targets], facts.ids())
    result = await llm.structured(
        purpose="assess",
        prompt_version=ASSESS_PROMPT,
        model=model,
        system=prompts.load(ASSESS_PROMPT),
        user=user,
        schema=schema,
        timeout_s=timeout_s,
    )
    raw: list[Any] = getattr(result.value, "judgements", [])
    judgements = [ElementJudgement.model_validate(j.model_dump()) for j in raw]
    return judgements, result

"""Claim ingestion: extract typed facts with provenance, then verify every quote."""

import re
from dataclasses import dataclass, field
from typing import Any

from claim_validator.domain.facts import FACT_CATALOGUE, coerce, to_date, to_number
from claim_validator.domain.models import (
    ClaimFacts,
    DamageItem,
    Fact,
    Provenance,
    SourceRef,
    Verification,
)
from claim_validator.ingestion.errors import WrongDocumentTypeError
from claim_validator.ingestion.pseudonymize import Pseudonymized
from claim_validator.reasoning import prompts
from claim_validator.reasoning.citation_verifier import locate
from claim_validator.reasoning.llm_client import LLMClient, LLMResult
from claim_validator.reasoning.schemas import ClaimExtractionOut

EXTRACT_PROMPT = "extract_v1"

# Labelled form fields that are read deterministically as a cross-check.
_FORM_FIELDS = {
    "claim.number": re.compile(r"^Claim\s+Number:\s*(?P<value>\S+)", re.I | re.M),
    "claim.policy_number": re.compile(r"^Policy\s+Number:\s*(?P<value>\S+)", re.I | re.M),
    "incident.date": re.compile(r"^Date\s+of\s+Incident:\s*(?P<value>.+?)\s*$", re.I | re.M),
}


@dataclass
class ExtractionResult:
    facts: ClaimFacts
    warnings: list[str] = field(default_factory=list)
    calls: list[LLMResult[Any]] = field(default_factory=list)


async def extract_claim(
    llm: LLMClient, model: str, text: str, pseudo: Pseudonymized, timeout_s: float
) -> ExtractionResult:
    user = (
        "Fact names you may use:\n"
        f"{prompts.fact_catalogue(include_derived=False)}\n\n"
        f"<claim>\n{pseudo.text}\n</claim>"
    )
    result = await llm.structured(
        purpose="extract_claim",
        prompt_version=EXTRACT_PROMPT,
        model=model,
        system=prompts.load(EXTRACT_PROMPT),
        user=user,
        schema=ClaimExtractionOut,
        timeout_s=timeout_s,
    )
    out = result.value
    if out.document_type != "claim":
        raise WrongDocumentTypeError("claim", out.document_type)

    warnings: list[str] = []
    facts: list[Fact] = []
    for raw in out.facts:
        spec = FACT_CATALOGUE[raw.name]
        try:
            value = coerce(spec, raw.value)
        except ValueError as exc:
            warnings.append(f"{raw.name}: value {raw.value!r} dropped ({exc}).")
            continue
        source = locate(pseudo.restore(raw.quote), text)
        if not source.verification.counts:
            warnings.append(f"{raw.name}: quote not found in the claim text.")
        facts.append(
            Fact(
                fact_id=f"f{len(facts) + 1}",
                name=raw.name,
                value=value,
                unit=raw.unit or None,
                provenance=raw.provenance,
                source=source,
            )
        )
    _cross_check(text, facts, warnings)
    facts = [f.model_copy(update={"fact_id": f"f{n}"}) for n, f in enumerate(facts, start=1)]

    items: list[DamageItem] = []
    for raw_item in out.damage_items:
        estimate = None
        if raw_item.estimate not in (None, ""):
            try:
                estimate = to_number(raw_item.estimate)
            except ValueError:
                warnings.append(f"damage item {raw_item.description!r}: estimate not readable.")
        items.append(
            DamageItem(
                item_id=f"d{len(items) + 1}",
                description=raw_item.description,
                subject=raw_item.subject,
                estimate=estimate,
                provenance=raw_item.provenance,
                source=locate(pseudo.restore(raw_item.quote), text),
            )
        )
    return ExtractionResult(ClaimFacts(facts=facts, damage_items=items), warnings, [result])


def _cross_check(text: str, facts: list[Fact], warnings: list[str]) -> None:
    """Form fields found by regex must agree with the model, and fill gaps it left."""
    for name, pattern in _FORM_FIELDS.items():
        match = pattern.search(text)
        if match is None:
            continue
        raw = match.group("value")
        try:
            value = to_date(raw) if name == "incident.date" else raw
        except ValueError:
            continue
        extracted = [f for f in facts if f.name == name]
        if any(f.value != value for f in extracted):
            warnings.append(f"{name}: the model read {extracted[0].value}, the form says {value}.")
            facts[:] = [f for f in facts if f.name != name]
            extracted = []
        if not extracted:
            line = SourceRef(
                quote=match.group(0).strip(),
                span=(match.start(), match.start() + len(match.group(0).strip())),
                verification=Verification.VERIFIED,
            )
            facts.append(
                Fact(
                    fact_id=f"f{len(facts) + 1}",
                    name=name,
                    value=value,
                    provenance=Provenance.CLAIM_FORM,
                    source=line,
                )
            )

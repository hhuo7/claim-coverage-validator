"""Policy ingestion: segment, structure with the LLM, then validate and verify in code."""

import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from claim_validator.domain.facts import TESTABLE_FACTS, to_date, to_number
from claim_validator.domain.models import (
    Clause,
    ClauseEffect,
    ClauseKind,
    ComputableElement,
    ExclusionScope,
    FactTest,
    Group,
    InterpretiveElement,
    Money,
    Schedule,
    SourceRef,
    StructuredPolicy,
    Verification,
)
from claim_validator.ingestion.errors import SegmentationError, WrongDocumentTypeError
from claim_validator.ingestion.pseudonymize import Pseudonymized
from claim_validator.ingestion.segmenter import RawClause, Segmentation, segment
from claim_validator.reasoning import prompts
from claim_validator.reasoning.citation_verifier import locate
from claim_validator.reasoning.llm_client import LLMClient, LLMResult
from claim_validator.reasoning.schemas import (
    ClauseStructureOut,
    ConditionOut,
    LeafOut,
    PolicyStructureOut,
    ScheduleOut,
    SegmentationOut,
    SubGroupOut,
)

STRUCTURE_PROMPT = "structure_v2"
SEGMENT_PROMPT = "segment_v1"
# Bump when the code that turns model output into a StructuredPolicy changes meaning.
# Stored policies are reused only when they were structured by the same version.
_RULES_REVISION = 2
STRUCTURER_VERSION = f"{STRUCTURE_PROMPT}.{_RULES_REVISION}"


@dataclass
class StructuringResult:
    policy: StructuredPolicy
    warnings: list[str] = field(default_factory=list)
    calls: list[LLMResult[Any]] = field(default_factory=list)


def locate_within(quote: str | None, text: str, span: tuple[int, int]) -> SourceRef | None:
    """Locate a quote inside one clause, reporting the span in whole-document offsets."""
    if not quote:
        return None
    found = locate(quote, text[span[0] : span[1]])
    if found.span is None:
        return found
    return found.model_copy(update={"span": (found.span[0] + span[0], found.span[1] + span[0])})


async def structure_policy(
    llm: LLMClient, model: str, text: str, pseudo: Pseudonymized, timeout_s: float
) -> StructuringResult:
    calls: list[LLMResult[Any]] = []
    segmentation = segment(text)
    if segmentation is None:
        segmentation, call = await _segment_with_llm(llm, model, text, pseudo, timeout_s)
        calls.append(call)

    schedule_text = pseudo.hide(text[: segmentation.schedule_span[1]])
    clause_list = "\n".join(
        f"- clause_id: {c.clause_id} | kind: {c.kind.value} | article: {c.article or '-'}\n"
        f"  text: {c.text}"
        for c in segmentation.clauses
    )
    user = (
        "Facts that computable leaves and indicators may test:\n"
        f"{prompts.fact_catalogue(include_derived=True)}\n\n"
        f"<policy>\n{schedule_text}\n</policy>\n\n"
        f"Clauses:\n{clause_list}"
    )
    result = await llm.structured(
        purpose="structure_policy",
        prompt_version=STRUCTURE_PROMPT,
        model=model,
        system=prompts.load(STRUCTURE_PROMPT),
        user=user,
        schema=PolicyStructureOut,
        timeout_s=timeout_s,
    )
    calls.append(result)
    out = result.value
    if out.document_type != "policy":
        raise WrongDocumentTypeError("policy", out.document_type)

    warnings: list[str] = []
    schedule = _build_schedule(out.schedule, text, pseudo, warnings)
    structures = {c.clause_id: c for c in out.clauses}
    clauses = [
        _build_clause(raw, structures.get(raw.clause_id), text, warnings)
        for raw in segmentation.clauses
    ]
    return StructuringResult(StructuredPolicy(schedule=schedule, clauses=clauses), warnings, calls)


async def _segment_with_llm(
    llm: LLMClient, model: str, text: str, pseudo: Pseudonymized, timeout_s: float
) -> tuple[Segmentation, LLMResult[Any]]:
    result = await llm.structured(
        purpose="segment_policy",
        prompt_version=SEGMENT_PROMPT,
        model=model,
        system=prompts.load(SEGMENT_PROMPT),
        user=f"<policy>\n{pseudo.text}\n</policy>",
        schema=SegmentationOut,
        timeout_s=timeout_s,
    )
    if result.value.document_type != "policy":
        raise WrongDocumentTypeError("policy", result.value.document_type)
    clauses: list[RawClause] = []
    unnumbered: dict[str, int] = {}
    for item in result.value.clauses:
        found = locate(pseudo.restore(item.quote), text)
        if found.span is None:
            continue
        if item.article:
            clause_id = f"pol:art-{item.article}"
        else:
            unnumbered[item.kind] = unnumbered.get(item.kind, 0) + 1
            clause_id = f"pol:{item.kind}-{unnumbered[item.kind]}"
        clauses.append(
            RawClause(
                clause_id=clause_id,
                article=item.article,
                kind=ClauseKind(item.kind),
                title=item.title,
                text=found.quote,
                span=found.span,
            )
        )
    if not clauses:
        raise SegmentationError("No clauses could be located in the policy text.")
    start = min(c.span[0] for c in clauses)
    return Segmentation(clauses=clauses, schedule_span=(0, start)), result


# --- schedule -----------------------------------------------------------------

_SCHEDULE_PATTERNS = {
    "policy_number": re.compile(r"^Policy\s+Number:\s*(?P<value>\S+)", re.I | re.M),
    "vehicle_plate": re.compile(r"Licen[cs]e\s+Plate:\s*(?P<value>[A-Z0-9-]+)", re.I),
    "deductible": re.compile(r"^Deductible:\s*(?P<currency>[A-Z]{3})\s*(?P<value>[\d.,]+)", re.M),
    "period": re.compile(r"^Coverage\s+Period:\s*(?P<start>.+?)\s+-\s+(?P<value>.+?)\s*$", re.M),
}


def _regex_source(match: re.Match[str]) -> SourceRef:
    line_start = match.string.rfind("\n", 0, match.start()) + 1
    line_end = match.string.find("\n", match.end())
    line_end = len(match.string) if line_end < 0 else line_end
    return SourceRef(
        quote=match.string[line_start:line_end],
        span=(line_start, line_end),
        verification=Verification.VERIFIED,
    )


def _build_schedule(
    out: ScheduleOut, text: str, pseudo: Pseudonymized, warnings: list[str]
) -> Schedule:
    data: dict[str, Any] = {
        "policy_number": out.policy_number,
        "coverage_type": out.coverage_type,
        "vehicle_description": out.vehicle_description,
        "vehicle_plate": out.vehicle_plate,
        "endorsements": out.endorsements,
    }
    try:
        data["period_start"] = to_date(out.period_start) if out.period_start else None
        data["period_end"] = to_date(out.period_end) if out.period_end else None
    except ValueError:
        warnings.append("The coverage period returned by the model could not be read.")
    if out.deductible_amount is not None:
        try:
            data["deductible"] = Money(
                amount=to_number(out.deductible_amount), currency=out.deductible_currency or "EUR"
            )
        except ValueError:
            warnings.append("The deductible returned by the model could not be read.")

    sources: dict[str, SourceRef] = {}
    for key, quote in out.quotes.items():
        found = locate(pseudo.restore(quote), text)
        if found.verification.counts:
            sources[key] = found

    # Deterministic cross-checks: where a regex finds the value, it wins.
    for key, pattern in _SCHEDULE_PATTERNS.items():
        match = pattern.search(text)
        if match is None:
            continue
        sources.setdefault(key, _regex_source(match))
        if key == "policy_number" or key == "vehicle_plate":
            _prefer(data, key, match.group("value"), warnings)
        elif key == "deductible":
            amount = to_number(match.group("value"))
            current = data.get("deductible")
            if current is None or current.amount != amount:
                if current is not None:
                    warnings.append(f"deductible: model said {current.amount}, text says {amount}.")
                data["deductible"] = Money(amount=amount, currency=match.group("currency"))
        elif key == "period":
            try:
                start, end = to_date(match.group("start")), to_date(match.group("value"))
            except ValueError:
                continue
            if (data.get("period_start"), data.get("period_end")) != (start, end):
                if data.get("period_start") is not None:
                    warnings.append("period: the model's dates differ from the text; text used.")
                data["period_start"], data["period_end"] = start, end
    data["sources"] = sources
    return Schedule.model_validate(data)


def _prefer(data: dict[str, Any], key: str, found: str, warnings: list[str]) -> None:
    current = data.get(key)
    if current and current.replace(" ", "").upper() != found.replace(" ", "").upper():
        warnings.append(f"{key}: model said {current!r}, text says {found!r}; text used.")
    data[key] = found


# --- clauses ------------------------------------------------------------------


def _build_clause(
    raw: RawClause, out: ClauseStructureOut | None, text: str, warnings: list[str]
) -> Clause:
    base: dict[str, Any] = {
        "clause_id": raw.clause_id,
        "article": raw.article,
        "kind": raw.kind,
        "title": raw.title,
        "text": raw.text,
        "span": raw.span,
    }
    if out is None:
        if raw.kind is not ClauseKind.CONDITION:
            warnings.append(f"{raw.clause_id}: no structure returned; the clause stays unresolved.")
        return Clause.model_validate(base)

    counter = iter(range(1, 1000))
    condition = _build_condition(out.condition, raw, text, counter, warnings)
    indicators = []
    for ind in out.indicators:
        try:
            indicators.append(FactTest.model_validate(ind.model_dump()))
        except (ValidationError, ValueError) as exc:
            warnings.append(f"{raw.clause_id}: indicator dropped ({_first_line(exc)}).")
    return Clause.model_validate(
        {
            **base,
            "condition": condition,
            "subjects": out.subjects if raw.kind is ClauseKind.COVERAGE else [],
            "scope": ExclusionScope(out.scope),
            "applies_to_subjects": out.applies_to_subjects,
            "indicators": indicators,
            "lifted_by_endorsement": out.lifted_by_endorsement,
            "effect": ClauseEffect(out.effect),
        }
    )


def _build_condition(
    out: ConditionOut | None,
    raw: RawClause,
    text: str,
    counter: Any,
    warnings: list[str],
) -> Group | None:
    if out is None:
        if raw.kind is not ClauseKind.CONDITION:
            warnings.append(f"{raw.clause_id}: no condition returned; the clause stays unresolved.")
        return None
    items: list[Any] = []
    for item in out.items:
        if isinstance(item, SubGroupOut):
            leaves = [_build_leaf(leaf, raw, text, counter, warnings) for leaf in item.items]
            items.append(Group(op=item.op, items=leaves))
        else:
            items.append(_build_leaf(item, raw, text, counter, warnings))
    return Group(op=out.op, items=items)


def _build_leaf(
    leaf: LeafOut, raw: RawClause, text: str, counter: Any, warnings: list[str]
) -> ComputableElement | InterpretiveElement:
    element_id = f"{raw.clause_id}/e{next(counter)}"
    source = locate_within(leaf.source_quote, text, raw.span)
    if source is not None and not source.verification.counts:
        warnings.append(f"{element_id}: source quote not found in the clause; dropped.")
        source = None
    if leaf.kind == "computable" and _is_judgement(leaf.fact):
        quoted = f' "{source.quote}"' if source else ""
        warnings.append(
            f"{element_id}: {leaf.fact} is a judgement fact and cannot decide the clause; "
            "it will be assessed as an interpretive condition instead."
        )
        return InterpretiveElement(
            element_id=element_id,
            description=f"{leaf.description}. Judge this against the policy wording{quoted}, "
            "not against how the claimant describes the activity.",
            source=source,
        )
    if leaf.kind == "computable":
        try:
            return ComputableElement.model_validate(
                {
                    "element_id": element_id,
                    "description": leaf.description,
                    "fact": leaf.fact,
                    "operator": leaf.operator,
                    "value": leaf.value,
                    "unit": leaf.unit,
                    "source": source,
                }
            )
        except (ValidationError, ValueError) as exc:
            warnings.append(
                f"{element_id}: computable test rejected ({_first_line(exc)}); "
                "it will be assessed as an interpretive condition instead."
            )
    return InterpretiveElement(element_id=element_id, description=leaf.description, source=source)


def _is_judgement(fact: str | None) -> bool:
    spec = TESTABLE_FACTS.get(fact or "")
    return spec is not None and spec.judgement


def _first_line(exc: Exception) -> str:
    lines = [line.strip() for line in str(exc).splitlines() if line.strip()]
    return lines[-1] if lines else type(exc).__name__

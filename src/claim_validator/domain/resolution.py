"""Element resolution, the burden-of-proof and claimant-account rules, clause evaluation."""

from dataclasses import dataclass, replace

from claim_validator.domain.evaluators import ElementResult, evaluate, indicator_holds
from claim_validator.domain.facts import FACT_CATALOGUE
from claim_validator.domain.logic import Tri, UnknownReason, all_of, any_of
from claim_validator.domain.models import (
    ClaimFacts,
    Clause,
    ClauseKind,
    ComputableElement,
    Condition,
    ElementJudgement,
    Fact,
    Group,
    JudgementStatus,
    Provenance,
    StructuredPolicy,
    iter_elements,
)

_CLAIMANT_ACCOUNT = {Provenance.NARRATIVE, Provenance.POLICYHOLDER_STATEMENT}

_STATUS_TO_TRI = {
    JudgementStatus.SATISFIED: Tri.TRUE,
    JudgementStatus.NOT_SATISFIED: Tri.FALSE,
    JudgementStatus.AMBIGUOUS: Tri.UNKNOWN,
    JudgementStatus.UNKNOWN: Tri.UNKNOWN,
}


def from_judgement(judgement: ElementJudgement, support_cap: float) -> ElementResult:
    reason = None
    if judgement.status is JudgementStatus.AMBIGUOUS:
        reason = UnknownReason.AMBIGUOUS_WORDING
    elif judgement.status is JudgementStatus.UNKNOWN:
        reason = UnknownReason.MISSING_FACT
    return ElementResult(
        element_id=judgement.element_id,
        value=_STATUS_TO_TRI[judgement.status],
        reason=reason,
        support=min(judgement.self_confidence, support_cap),
        fact_ids=tuple(judgement.fact_ids),
        rationale=judgement.rationale,
        readings=tuple(judgement.readings),
        missing_fact=judgement.missing_fact,
        assessed_by="llm",
    )


def resolve_elements(
    policy: StructuredPolicy,
    facts: ClaimFacts,
    judgements: dict[str, ElementJudgement],
    support_cap: float,
) -> dict[str, ElementResult]:
    results: dict[str, ElementResult] = {}
    for element in policy.elements():
        if isinstance(element, ComputableElement):
            results[element.element_id] = evaluate(element, facts)
        elif element.element_id in judgements:
            results[element.element_id] = from_judgement(
                judgements[element.element_id], support_cap
            )
        else:
            results[element.element_id] = ElementResult(
                element_id=element.element_id,
                value=Tri.UNKNOWN,
                reason=UnknownReason.MISSING_FACT,
                missing_fact="an assessment of this condition",
                rationale="This condition was not assessed.",
                assessed_by="llm",
            )
    for clause in policy.of_kind(ClauseKind.EXCLUSION):
        apply_burden_of_proof(clause, facts, results)
        apply_claimant_account_rule(clause, facts, results)
    return results


def apply_burden_of_proof(
    clause: Clause, facts: ClaimFacts, results: dict[str, ElementResult]
) -> None:
    """An exclusion needs a supporting fact: a missing fact counts as FALSE (recorded as not
    triggered) instead of UNKNOWN, unless an indicator present in the claim points to it.

    An indicator points to every element of the clause, except inside an any_of whose
    alternatives it relates to: there it points only to those alternatives. Alcohol keeps
    the BAC alternative of an alcohol-or-drugs exclusion open, not the drugs alternative."""
    if clause.kind is not ClauseKind.EXCLUSION or clause.condition is None:
        return
    present = [test.fact for test in clause.indicators if indicator_holds(test, facts)]
    for element in clause.elements():
        result = results[element.element_id]
        if result.value is not Tri.UNKNOWN or result.reason is not UnknownReason.MISSING_FACT:
            continue
        if not any(_points_to(fact, clause.condition, element.element_id) for fact in present):
            results[element.element_id] = replace(
                result,
                value=Tri.FALSE,
                reason=None,
                not_triggered=True,
                rationale="Nothing in the claim points to this exclusion.",
            )


def _points_to(indicator_fact: str, node: Condition, element_id: str) -> bool:
    if not isinstance(node, Group):
        return True
    branch = next(item for item in node.items if _contains(item, element_id))
    if node.op == "any_of":
        related = [item for item in node.items if _tests(item, indicator_fact)]
        if related and all(item is not branch for item in related):
            return False
    return _points_to(indicator_fact, branch, element_id)


def _contains(node: Condition, element_id: str) -> bool:
    return any(e.element_id == element_id for e in iter_elements(node))


def _tests(node: Condition, indicator_fact: str) -> bool:
    spec = FACT_CATALOGUE.get(indicator_fact)
    facts = {indicator_fact, *(spec.indicates if spec else ())}
    return any(isinstance(e, ComputableElement) and e.fact in facts for e in iter_elements(node))


def apply_claimant_account_rule(
    clause: Clause, facts: ClaimFacts, results: dict[str, ElementResult]
) -> None:
    """When the rest of an exclusion holds, a judgement that rules it out on the claimant's own
    description of the event is not enough: it becomes UNKNOWN, so the exclusion may apply."""
    if clause.kind is not ClauseKind.EXCLUSION or clause.condition is None:
        return
    cleared = [
        e.element_id
        for e in clause.elements()
        if _rests_on_claimant_account(results[e.element_id], facts)
    ]
    if not cleared or evaluate_condition(clause.condition, results) is not Tri.FALSE:
        return
    trial = results | {i: replace(results[i], value=Tri.TRUE) for i in cleared}
    if evaluate_condition(clause.condition, trial) is not Tri.TRUE:
        return
    for element_id in cleared:
        result = results[element_id]
        results[element_id] = replace(
            result,
            value=Tri.UNKNOWN,
            reason=UnknownReason.MISSING_FACT,
            missing_fact="an independent account of the event, for example from the organiser",
            rationale="Ruled out only on the claimant's own description of the event, while the "
            f"rest of the exclusion holds. The assessment was: {result.rationale}",
        )


def _rests_on_claimant_account(result: ElementResult, facts: ClaimFacts) -> bool:
    if result.assessed_by != "llm" or result.value is not Tri.FALSE or result.not_triggered:
        return False
    for fact_id in result.fact_ids:
        fact = facts.by_id(fact_id)
        if fact is None:
            return False
        if fact.provenance is Provenance.OFFICIAL_RECORD:
            return False
        spec = FACT_CATALOGUE.get(fact.name) if isinstance(fact, Fact) else None
        if fact.provenance not in _CLAIMANT_ACCOUNT and not (spec and spec.judgement):
            return False
    return True


def evaluate_condition(condition: Condition, results: dict[str, ElementResult]) -> Tri:
    if isinstance(condition, Group):
        values = [evaluate_condition(item, results) for item in condition.items]
        return all_of(values) if condition.op == "all_of" else any_of(values)
    return results[condition.element_id].value


@dataclass(frozen=True)
class ClauseResult:
    clause: Clause
    value: Tri
    deciding: tuple[ElementResult, ...]
    lifted: bool = False


def evaluate_clause(
    clause: Clause, results: dict[str, ElementResult], endorsements: list[str]
) -> ClauseResult:
    if clause.lifted_by_endorsement and clause.lifted_by_endorsement in endorsements:
        return ClauseResult(clause, Tri.FALSE, (), lifted=True)
    if clause.condition is None:
        return ClauseResult(clause, Tri.UNKNOWN, ())
    value = evaluate_condition(clause.condition, results)
    deciding = tuple(
        results[e.element_id]
        for e in clause.elements()
        if results[e.element_id].value is value and not results[e.element_id].not_triggered
    )
    return ClauseResult(clause, value, deciding)

from typing import Any

from claim_validator.domain.logic import Tri, UnknownReason
from claim_validator.domain.models import Clause, JudgementStatus, StructuredPolicy
from claim_validator.domain.resolution import evaluate_clause, from_judgement, resolve_elements
from tests.builders import (
    add_fact,
    drop_facts,
    judgement,
    judgements,
    sample_facts,
    sample_policy,
    set_fact,
)

CAP = 0.8


def clause(policy: StructuredPolicy, clause_id: str) -> Clause:
    return next(c for c in policy.clauses if c.clause_id == clause_id)


def test_judgement_mapping_and_support_cap() -> None:
    result = from_judgement(judgement("x/e1", JudgementStatus.AMBIGUOUS, self_confidence=0.95), CAP)
    assert result.value is Tri.UNKNOWN
    assert result.reason is UnknownReason.AMBIGUOUS_WORDING
    assert result.support == CAP
    assert result.assessed_by == "llm"
    missing = from_judgement(judgement("x/e1", JudgementStatus.UNKNOWN), CAP)
    assert missing.reason is UnknownReason.MISSING_FACT


def test_unassessed_interpretive_element_is_unknown() -> None:
    results = resolve_elements(sample_policy(), sample_facts("a"), {}, CAP)
    assert results["pol:art-3.3/e1"].value is Tri.UNKNOWN
    assert results["pol:art-3.3/e1"].missing_fact == "an assessment of this condition"


def test_burden_of_proof_clears_an_exclusion_nothing_points_to() -> None:
    # Claim A says nothing about BAC or intent: those exclusions are not triggered.
    results = resolve_elements(sample_policy(), sample_facts("a"), {}, CAP)
    bac = results["pol:art-5.3/e1"]
    assert bac.value is Tri.FALSE
    assert bac.not_triggered
    assert results["pol:art-5.1/e1"].not_triggered


def test_burden_of_proof_does_not_apply_when_an_indicator_is_present() -> None:
    # Alcohol is mentioned but no BAC is given: the exclusion stays open.
    base = drop_facts(sample_facts("a"), "driver.substances_involved")
    facts = set_fact(base, "driver.alcohol_involved", True)
    results = resolve_elements(sample_policy(), facts, {}, CAP)
    assert results["pol:art-5.3/e1"].value is Tri.UNKNOWN
    assert not results["pol:art-5.3/e1"].not_triggered
    # Alcohol says nothing about drugs: that alternative is still cleared.
    assert results["pol:art-5.3/e2"].not_triggered


def _exclusion(condition: dict[str, Any], indicators: list[dict[str, Any]]) -> StructuredPolicy:
    policy = sample_policy()
    extra = Clause.model_validate(
        {
            "clause_id": "pol:art-9.1",
            "article": "9.1",
            "kind": "exclusion",
            "title": "Track use",
            "text": "Track use",
            "span": (0, 9),
            "condition": condition,
            "indicators": indicators,
        }
    )
    return policy.model_copy(update={"clauses": [*policy.clauses, extra]})


def test_an_indicator_outside_an_any_of_keeps_all_its_alternatives_open() -> None:
    # On a circuit, with nothing said about timing, "timed laps" must stay open.
    policy = _exclusion(
        {
            "kind": "group",
            "op": "all_of",
            "items": [
                {
                    "kind": "computable",
                    "element_id": "pol:art-9.1/e1",
                    "description": "On a closed circuit",
                    "fact": "incident.location_type",
                    "operator": "==",
                    "value": "closed_circuit",
                },
                {
                    "kind": "group",
                    "op": "any_of",
                    "items": [
                        {
                            "kind": "computable",
                            "element_id": "pol:art-9.1/e2",
                            "description": "Timed laps",
                            "fact": "activity.timed",
                            "operator": "==",
                            "value": True,
                        },
                        {
                            "kind": "computable",
                            "element_id": "pol:art-9.1/e3",
                            "description": "For hire",
                            "fact": "vehicle.commercial_use",
                            "operator": "==",
                            "value": True,
                        },
                    ],
                },
            ],
        },
        [{"fact": "incident.location_type", "operator": "==", "value": "closed_circuit"}],
    )
    facts = set_fact(sample_facts("a"), "incident.location_type", "closed_circuit")
    results = resolve_elements(policy, facts, {}, CAP)
    assert results["pol:art-9.1/e2"].value is Tri.UNKNOWN
    assert results["pol:art-9.1/e3"].value is Tri.UNKNOWN


def test_burden_of_proof_leaves_ambiguity_alone() -> None:
    by_id = {j.element_id: j for j in judgements("c")}
    results = resolve_elements(sample_policy(), sample_facts("c"), by_id, CAP)
    assert results["pol:art-5.2/e1"].value is Tri.UNKNOWN
    assert results["pol:art-5.2/e1"].reason is UnknownReason.AMBIGUOUS_WORDING


def test_clause_value_and_deciding_elements() -> None:
    policy = sample_policy()
    by_id = {j.element_id: j for j in judgements("b")}
    results = resolve_elements(policy, sample_facts("b"), by_id, CAP)
    dui = evaluate_clause(clause(policy, "pol:art-5.3"), results, [])
    assert dui.value is Tri.TRUE
    assert [e.element_id for e in dui.deciding] == ["pol:art-5.3/e1"]


def test_endorsement_lifts_an_exclusion() -> None:
    policy = sample_policy()
    facts = add_fact(sample_facts("a"), "vehicle.commercial_use", True)
    results = resolve_elements(policy, facts, {}, CAP)
    hire = clause(policy, "pol:art-5.4")
    assert evaluate_clause(hire, results, []).value is Tri.TRUE
    lifted = evaluate_clause(hire, results, ["commercial use"])
    assert lifted.value is Tri.FALSE
    assert lifted.lifted

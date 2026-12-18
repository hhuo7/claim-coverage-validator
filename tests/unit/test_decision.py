from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Literal

import pytest

from claim_validator.domain.confidence import ConfidenceConfig
from claim_validator.domain.decision import EngineConfig, decide
from claim_validator.domain.models import (
    ChallengerVerdict,
    ClaimFacts,
    ConfidenceLevel,
    DamageItem,
    Decision,
    DecisionKind,
    ElementJudgement,
    ExclusionStatus,
    Group,
    JudgementStatus,
    Note,
    Provenance,
    Severity,
    SourceRef,
    StructuredPolicy,
    Verification,
)
from claim_validator.domain.prechecks import PolicyMismatchError
from tests.builders import (
    add_fact,
    challenger,
    drop_facts,
    judgement,
    judgements,
    sample_facts,
    sample_policy,
    set_fact,
    verdict,
    with_judgement,
)

CONFIG = EngineConfig()


def run(
    key: str,
    *,
    facts: ClaimFacts | None = None,
    assessed: list[ElementJudgement] | None = None,
    against: ChallengerVerdict | Literal["fixture"] | None = "fixture",
    config: EngineConfig = CONFIG,
    notes: tuple[Note, ...] = (),
) -> Decision:
    return decide(
        sample_policy(),
        facts if facts is not None else sample_facts(key),
        assessed if assessed is not None else judgements(key),
        verdict(key) if against == "fixture" else against,
        config,
        notes,
    )


def codes(decision: Decision) -> set[str]:
    return {n.code for n in decision.notes}


# --- the three sample claims ---------------------------------------------------


def test_claim_a_is_covered_with_the_deductible_waived() -> None:
    d = run("a")
    assert d.decision is DecisionKind.COVERED
    assert [c.article for c in d.applicable_coverage] == ["3.2"]
    assert d.applicable_exclusions == []
    assert d.deductible is not None
    assert d.deductible.waived
    assert d.deductible.amount == Decimal("0.00")
    assert (d.confidence.score, d.confidence.level) == (0.9, ConfidenceLevel.HIGH)
    assert not d.requires_human_review
    assert d.rule_trace == [
        "G1:pass",
        "G2:pass",
        "G3:skipped",
        "G4:pass",
        "R6",
        "WAIVER:true",
        "D1:pass",
        "D2:agree",
    ]
    assert {"WAIVER_NOT_OFFICIALLY_CONFIRMED", "RECOVERY_POSSIBLE"} <= codes(d)
    supports = {(e.reference, e.supports) for e in d.evidence}
    assert ("Article 3.2", "coverage") in supports
    assert ("Special Conditions", "deductible") in supports
    assert ("policyholder.at_fault", "deductible") in supports


def test_claim_b_is_excluded_for_drink_driving() -> None:
    d = run("b")
    assert d.decision is DecisionKind.NOT_COVERED
    assert [(e.article, e.status) for e in d.applicable_exclusions] == [
        ("5.3", ExclusionStatus.APPLIES)
    ]
    assert d.deductible is None
    assert (d.confidence.score, d.confidence.level) == (0.9, ConfidenceLevel.HIGH)
    # The BAC comes from the police report, so the denial is grounded; the amount still
    # sends it to a person.
    assert d.requires_human_review
    assert [t for t in d.rule_trace if t.startswith(("R1", "ADVERSE"))] == [
        "R1:art-5.3",
        "ADVERSE:grounded",
    ]
    assert "ABOVE_AUTO_LIMIT" in codes(d)
    assert "ADVERSE_DECISION_REVIEW" not in codes(d)
    bac = next(e for e in d.evidence if e.reference == "driver.bac")
    assert "BAC of 0.9" in bac.quote
    assert bac.verification is Verification.VERIFIED


@pytest.mark.parametrize("bac", ["0.4", "0.5"])
def test_a_police_bac_at_or_under_the_limit_is_covered(bac: str) -> None:
    # Live evaluation, 2026-12-18: the alcohol indicator kept the drugs alternative of
    # Art. 5.3 open, so these came out UNCERTAIN in 9 of 10 runs.
    facts = set_fact(
        sample_facts("b"), "driver.bac", Decimal(bac), provenance=Provenance.OFFICIAL_RECORD
    )
    d = run("b", facts=facts, against=None)
    assert d.decision is DecisionKind.COVERED
    assert d.applicable_exclusions == []
    assert d.deductible is not None
    assert d.deductible.amount == Decimal("250.00")


def test_a_grounded_denial_under_the_limit_needs_no_review() -> None:
    facts = set_fact(sample_facts("b"), "estimate.total", Decimal(900), unit="EUR")
    d = run("b", facts=facts)
    assert d.decision is DecisionKind.NOT_COVERED
    assert "ADVERSE:grounded" in d.rule_trace
    assert not d.requires_human_review


def test_a_claim_form_copy_of_the_police_bac_keeps_the_denial_grounded() -> None:
    facts = set_fact(sample_facts("b"), "estimate.total", Decimal(900), unit="EUR")
    facts = add_fact(facts, "driver.bac", Decimal("0.9"), unit="per_mille")
    d = run("b", facts=facts)
    assert d.decision is DecisionKind.NOT_COVERED
    assert "ADVERSE:grounded" in d.rule_trace
    assert "ADVERSE_DECISION_REVIEW" not in codes(d)
    assert not d.requires_human_review


def test_a_denial_on_the_claim_form_still_needs_sign_off() -> None:
    facts = set_fact(sample_facts("b"), "estimate.total", Decimal(900), unit="EUR")
    facts = set_fact(facts, "driver.bac", 0.9, unit="per_mille")
    d = run("b", facts=facts)
    assert d.decision is DecisionKind.NOT_COVERED
    assert "ADVERSE:grounded" not in d.rule_trace
    assert "ADVERSE_DECISION_REVIEW" in codes(d)
    assert d.requires_human_review


def test_review_adverse_false_turns_off_denial_review() -> None:
    facts = set_fact(sample_facts("b"), "estimate.total", Decimal(900), unit="EUR")
    d = run("b", facts=facts, config=replace(CONFIG, review_adverse=False))
    assert not d.requires_human_review


def test_claim_c_is_uncertain_because_article_5_2_is_ambiguous() -> None:
    d = run("c")
    assert d.decision is DecisionKind.UNCERTAIN
    assert [(e.article, e.status) for e in d.applicable_exclusions] == [
        ("5.2", ExclusionStatus.MAY_APPLY)
    ]
    assert (d.confidence.score, d.confidence.level) == (0.69, ConfidenceLevel.MEDIUM)
    assert d.requires_human_review
    assert "R4:art-5.2" in d.rule_trace
    assert "D2:engine_uncertain_kept" in d.rule_trace
    assert {"AMBIGUOUS_WORDING", "INTERPRETATION_PRINCIPLE", "SELF_REPORTED_FACTS"} <= codes(d)
    ambiguous = next(n for n in d.notes if n.code == "AMBIGUOUS_WORDING")
    assert "Reading 1:" in ambiguous.message and "Reading 2:" in ambiguous.message
    assert d.deductible is not None
    assert d.deductible.amount == Decimal("250.00")
    assert "Applies if the claim is found covered" in d.deductible.basis


def test_the_engine_is_deterministic() -> None:
    assert run("c") == run("c")


# --- gates ----------------------------------------------------------------------


def test_g1_a_different_policy_number_is_a_request_error() -> None:
    facts = set_fact(sample_facts("a"), "claim.policy_number", "POL-2024-CAR-99999")
    with pytest.raises(PolicyMismatchError):
        run("a", facts=facts)


def test_g1_ignores_spacing_and_case() -> None:
    facts = set_fact(sample_facts("a"), "claim.policy_number", "pol 2024 car 00142")
    assert run("a", facts=facts).decision is DecisionKind.COVERED


def test_g1_is_skipped_with_a_note_when_the_number_is_missing() -> None:
    d = run("a", facts=drop_facts(sample_facts("a"), "claim.policy_number"))
    assert "G1:skipped" in d.rule_trace
    assert "POLICY_NUMBER_NOT_CHECKED" in codes(d)


def test_g2_an_incident_outside_the_period_is_not_covered() -> None:
    facts = set_fact(sample_facts("a"), "incident.date", date(2025, 1, 5))
    d = run("a", facts=facts)
    assert d.decision is DecisionKind.NOT_COVERED
    assert d.rule_trace[-1] == "G2:outside_period"
    assert "OUTSIDE_COVERAGE_PERIOD" in codes(d)
    assert d.deductible is None
    assert d.requires_human_review
    assert any(e.reference == "Coverage Period" for e in d.evidence)


def test_g2_an_unreadable_period_is_uncertain() -> None:
    policy = sample_policy()
    schedule = policy.schedule.model_copy(update={"period_start": None, "period_end": None})
    d = decide(
        policy.model_copy(update={"schedule": schedule}),
        sample_facts("a"),
        judgements("a"),
        None,
        CONFIG,
    )
    assert d.decision is DecisionKind.UNCERTAIN
    assert "PERIOD_UNKNOWN" in codes(d)


def test_g4_two_different_incident_dates_are_uncertain() -> None:
    facts = add_fact(sample_facts("a"), "incident.date", date(2024, 10, 15))
    d = run("a", facts=facts)
    assert d.decision is DecisionKind.UNCERTAIN
    assert "G4:conflicting_dates" in d.rule_trace


def test_g3_a_different_vehicle_is_uncertain() -> None:
    facts = add_fact(sample_facts("a"), "vehicle.plate", "AB-999-ZZ")
    d = run("a", facts=facts)
    assert d.decision is DecisionKind.UNCERTAIN
    assert "G3:vehicle_mismatch" in d.rule_trace
    assert "VEHICLE_MISMATCH" in codes(d)


def test_g3_passes_for_the_insured_vehicle() -> None:
    facts = add_fact(sample_facts("a"), "vehicle.plate", "xx 123 yy")
    d = run("a", facts=facts)
    assert "G3:pass" in d.rule_trace
    assert d.decision is DecisionKind.COVERED


def test_g4_a_missing_critical_fact_is_uncertain() -> None:
    d = run("a", facts=drop_facts(sample_facts("a"), "incident.type"))
    assert d.decision is DecisionKind.UNCERTAIN
    assert "G4:missing_type" in d.rule_trace
    assert "MISSING_FACT" in codes(d)


def test_gate_decisions_make_no_use_of_the_llm() -> None:
    facts = set_fact(sample_facts("a"), "incident.date", date(2023, 6, 1))
    d = run("a", facts=facts, assessed=[], against=None)
    assert d.decision is DecisionKind.NOT_COVERED


# --- decision table -------------------------------------------------------------


def test_r2_no_coverage_clause_applies() -> None:
    facts = set_fact(sample_facts("a"), "incident.cause", "vandalism")
    d = run("a", facts=facts, against=None)
    assert d.decision is DecisionKind.NOT_COVERED
    assert "R2" in d.rule_trace
    assert d.applicable_coverage == []


def test_r3_coverage_cannot_be_established() -> None:
    facts = drop_facts(sample_facts("a"), "incident.cause")
    d = run("a", facts=facts, against=None)
    assert d.decision is DecisionKind.UNCERTAIN
    assert "R3" in d.rule_trace
    missing = [n for n in d.notes if n.code == "MISSING_EVIDENCE"]
    assert any("incident.cause" in n.message for n in missing)


def test_r4_an_exclusion_that_may_apply_is_uncertain_not_a_guess() -> None:
    # Alcohol is reported, the BAC is not: the exclusion cannot be ruled out.
    facts = set_fact(sample_facts("a"), "driver.alcohol_involved", True)
    d = run("a", facts=facts, against=None)
    assert d.decision is DecisionKind.UNCERTAIN
    assert "R4:art-5.3" in d.rule_trace
    assert [(e.article, e.status) for e in d.applicable_exclusions] == [
        ("5.3", ExclusionStatus.MAY_APPLY)
    ]
    assert any("driver.bac" in n.message for n in d.notes if n.code == "MISSING_EVIDENCE")


def test_r5_damage_outside_the_cover_makes_the_claim_partial() -> None:
    base = sample_facts("a")
    laptop = DamageItem(
        item_id="d2",
        description="laptop on the back seat",
        subject="personal_belongings",
        estimate=Decimal(900),
        provenance=Provenance.CLAIM_FORM,
        source=SourceRef(quote="laptop", span=(0, 6), verification=Verification.VERIFIED),
    )
    facts = base.model_copy(update={"damage_items": [*base.damage_items, laptop]})
    d = run("a", facts=facts)
    assert d.decision is DecisionKind.PARTIAL
    assert "R5" in d.rule_trace
    assert d.covered_items is not None and d.uncovered_items is not None
    assert [i.description for i in d.uncovered_items] == ["laptop on the back seat"]
    assert "outside the cover" in d.uncovered_items[0].reason
    assert d.requires_human_review


def test_r7_a_claim_with_no_covered_item_is_not_covered() -> None:
    laptop = DamageItem(
        item_id="d1",
        description="laptop on the back seat",
        subject="personal_belongings",
        estimate=Decimal(900),
        provenance=Provenance.CLAIM_FORM,
        source=SourceRef(quote="laptop", span=(0, 6), verification=Verification.VERIFIED),
    )
    facts = sample_facts("a").model_copy(update={"damage_items": [laptop]})
    # Art. 3.2 read as "the cause is a collision": it applies, but pays only for the vehicle.
    policy = sample_policy()
    clauses = [
        c.model_copy(update={"condition": c.condition.items[1]})
        if c.clause_id == "pol:art-3.2" and isinstance(c.condition, Group)
        else c
        for c in policy.clauses
    ]
    policy = policy.model_copy(update={"clauses": clauses})
    d = decide(policy, facts, judgements("a"), None, CONFIG)
    assert d.decision is DecisionKind.NOT_COVERED
    assert "R7" in d.rule_trace
    assert [c.article for c in d.applicable_coverage] == ["3.2"]
    assert d.covered_items is None
    assert d.uncovered_items is not None
    assert [i.description for i in d.uncovered_items] == ["laptop on the back seat"]
    assert "outside the cover" in d.uncovered_items[0].reason
    assert d.requires_human_review


def _only_roadside_assistance_applies() -> tuple[StructuredPolicy, list[ElementJudgement]]:
    policy = sample_policy()
    policy = policy.model_copy(
        update={
            "clauses": [
                c for c in policy.clauses if c.clause_id not in ("pol:art-3.1", "pol:art-3.2")
            ]
        }
    )
    towing = judgement("pol:art-3.3/e1", JudgementStatus.SATISFIED)
    rest = [j for j in judgements("a") if j.element_id != towing.element_id]
    return policy, [*rest, towing]


def test_r8_a_service_cover_does_not_pay_for_damage() -> None:
    policy, assessed = _only_roadside_assistance_applies()
    d = decide(policy, sample_facts("a"), assessed, None, CONFIG)
    assert d.decision is DecisionKind.UNCERTAIN
    assert "R8" in d.rule_trace
    assert [c.article for c in d.applicable_coverage] == ["3.3"]
    note = next(n for n in d.notes if n.code == "NO_COVER_FOR_DAMAGE")
    assert "Art. 3.3" in note.message
    assert d.requires_human_review


def test_a_service_claim_without_damage_items_is_covered() -> None:
    policy, assessed = _only_roadside_assistance_applies()
    facts = sample_facts("a").model_copy(update={"damage_items": []})
    d = decide(policy, facts, assessed, None, CONFIG)
    assert d.decision is DecisionKind.COVERED
    assert "R6" in d.rule_trace


def test_r1_wins_over_coverage() -> None:
    facts = add_fact(sample_facts("a"), "incident.intentional", True)
    d = run("a", facts=facts, against=None)
    assert d.decision is DecisionKind.NOT_COVERED
    assert "R1:art-5.1" in d.rule_trace


def test_claim_c_resolved_on_independent_evidence_is_covered() -> None:
    facts = add_fact(
        sample_facts("c"),
        "activity.description",
        "Organiser's rules: open session, no timing, no ranking",
        provenance=Provenance.OFFICIAL_RECORD,
    )
    organiser = facts.facts[-1].fact_id
    not_racing = judgement(
        "pol:art-5.2/e1", JudgementStatus.NOT_SATISFIED, fact_ids=["f8", organiser]
    )
    d = run("c", facts=facts, assessed=with_judgement(judgements("c"), not_racing), against=None)
    assert d.decision is DecisionKind.COVERED


def test_claim_c_cannot_be_cleared_on_the_claimants_own_account() -> None:
    # The live run: the circuit is closed, and the model ruled out racing and competition
    # citing only the narrative and the policyholder's statement.
    not_racing = judgement("pol:art-5.2/e1", JudgementStatus.NOT_SATISFIED, fact_ids=["f8", "f9"])
    d = run("c", assessed=with_judgement(judgements("c"), not_racing), against=None)
    assert d.decision is DecisionKind.UNCERTAIN
    assert "R4:art-5.2" in d.rule_trace
    assert [(e.article, e.status) for e in d.applicable_exclusions] == [
        ("5.2", ExclusionStatus.MAY_APPLY)
    ]
    missing = [n.message for n in d.notes if n.code == "MISSING_EVIDENCE"]
    assert any("claimant's own description" in m and "organiser" in m for m in missing)


def test_a_decision_on_the_policyholders_word_always_needs_review() -> None:
    facts = set_fact(
        sample_facts("a"),
        "incident.cause",
        "collision",
        provenance=Provenance.POLICYHOLDER_STATEMENT,
    )
    lenient = replace(CONFIG, confidence=ConfidenceConfig(high=0.0, medium=0.0))
    d = run("a", facts=facts, config=lenient)
    assert d.decision is DecisionKind.COVERED
    assert d.confidence.level is ConfidenceLevel.HIGH
    assert "SELF_REPORTED_FACTS" in codes(d)
    assert d.requires_human_review


def test_claim_a_on_claim_form_facts_needs_no_review() -> None:
    d = run("a", config=replace(CONFIG, confidence=ConfidenceConfig(high=0.0, medium=0.0)))
    assert d.decision is DecisionKind.COVERED
    assert "SELF_REPORTED_FACTS" not in codes(d)
    assert not d.requires_human_review


# --- D1 -------------------------------------------------------------------------


def test_d1_an_unverified_deciding_fact_downgrades_a_decisive_answer() -> None:
    facts = set_fact(
        sample_facts("a"), "incident.cause", "collision", verification=Verification.UNVERIFIED
    )
    d = run("a", facts=facts)
    assert d.decision is DecisionKind.UNCERTAIN
    assert "D1:downgraded" in d.rule_trace
    assert {"NOT_RELIABLE_ENOUGH", "UNVERIFIED_CITATION"} <= codes(d)
    assert all(e.verification.counts for e in d.evidence)


def test_d1_low_confidence_downgrades_a_decisive_answer() -> None:
    strict = replace(CONFIG, confidence=ConfidenceConfig(high=0.99, medium=0.95))
    d = run("b", config=strict)
    assert d.decision is DecisionKind.UNCERTAIN
    assert "D1:downgraded" in d.rule_trace


# --- D2 -------------------------------------------------------------------------


def test_d2_an_opposite_challenger_escalates_to_uncertain() -> None:
    d = run("a", against=challenger(DecisionKind.NOT_COVERED, exclusions=("5.3",)))
    assert d.decision is DecisionKind.UNCERTAIN
    assert "D2:opposite" in d.rule_trace
    assert "CHALLENGER_DISAGREES" in codes(d)
    assert d.confidence.factors["challenger_agreement"] == 0.0


def test_d2_a_weaker_challenger_caps_confidence_and_keeps_the_decision() -> None:
    d = run("a", against=challenger(DecisionKind.UNCERTAIN))
    assert d.decision is DecisionKind.COVERED
    assert "D2:weaker" in d.rule_trace
    assert d.confidence.level is ConfidenceLevel.MEDIUM
    assert d.confidence.score == 0.84
    assert d.requires_human_review


def test_d2_same_decision_on_other_articles_is_flagged() -> None:
    d = run("a", against=challenger(DecisionKind.COVERED, coverage=("3.1",)))
    assert d.decision is DecisionKind.COVERED
    assert "D2:agree_articles_differ" in d.rule_trace
    assert "CHALLENGER_ARTICLES_DIFFER" in codes(d)
    assert d.requires_human_review


def test_d2_article_mismatch_note_says_who_relies_on_what() -> None:
    d = run("a", against=challenger(DecisionKind.COVERED, coverage=("3.1", "3.2")))
    (note,) = [n for n in d.notes if n.code == "CHALLENGER_ARTICLES_DIFFER"]
    assert note.message == (
        "The independent reading reached the same decision on different articles. "
        "Only the independent reading relies on Art. 3.1. Both rely on Art. 3.2."
    )


def test_d2_only_the_deciding_articles_are_compared() -> None:
    # A challenger that also mentions an exclusion it considered is still in agreement.
    d = run("a", against=challenger(DecisionKind.COVERED, exclusions=("5.2",)))
    assert "D2:agree" in d.rule_trace
    assert not d.requires_human_review


def test_d2_the_challenger_cannot_lift_an_uncertain_decision() -> None:
    d = run("c", against=challenger(DecisionKind.COVERED))
    assert d.decision is DecisionKind.UNCERTAIN


def test_shadow_mode_reports_but_never_changes_the_decision() -> None:
    shadow = replace(CONFIG, challenger_mode="shadow")
    d = run("a", against=challenger(DecisionKind.NOT_COVERED, exclusions=("5.3",)), config=shadow)
    assert d.decision is DecisionKind.COVERED
    assert "D2:shadow" in d.rule_trace
    assert "CHALLENGER_VIEW" in codes(d)


def test_without_a_challenger_there_is_no_d2_step() -> None:
    d = run("a", against=None, config=replace(CONFIG, challenger_mode="off"))
    assert d.decision is DecisionKind.COVERED
    assert not any(step.startswith("D2") for step in d.rule_trace)


# --- deductible and review --------------------------------------------------------


def test_waiver_unknown_keeps_the_deductible_and_says_what_is_missing() -> None:
    d = run("a", facts=drop_facts(sample_facts("a"), "policyholder.at_fault"))
    assert d.decision is DecisionKind.COVERED
    assert d.deductible is not None
    assert not d.deductible.waived
    assert d.deductible.amount == Decimal("250.00")
    note = next(n for n in d.notes if n.code == "WAIVER_MAY_APPLY")
    assert "policyholder.at_fault" in note.message


def test_waiver_does_not_apply_without_a_third_party() -> None:
    facts = drop_facts(
        sample_facts("a"),
        "third_party.identified",
        "third_party.insured",
        "third_party.insurer",
        "policyholder.at_fault",
    )
    facts = set_fact(facts, "third_party.involved", False)
    d = run("a", facts=facts)
    assert d.deductible is not None
    assert not d.deductible.waived
    assert "not met" in d.deductible.basis


def test_amount_above_the_automatic_limit_needs_review() -> None:
    facts = set_fact(sample_facts("a"), "estimate.total", "12000", unit="EUR")
    d = run("a", facts=facts)
    assert d.decision is DecisionKind.COVERED
    assert d.requires_human_review
    assert "ABOVE_AUTO_LIMIT" in codes(d)


def test_instructions_in_a_document_force_review() -> None:
    injected = Note(severity=Severity.WARNING, code="INSTRUCTION_IN_DOCUMENT", message="x")
    d = run("a", notes=(injected,))
    assert d.decision is DecisionKind.COVERED
    assert d.requires_human_review


def test_notes_are_ordered_by_severity() -> None:
    d = run("c")
    order = {Severity.CRITICAL: 0, Severity.WARNING: 1, Severity.INFO: 2}
    ranks = [order[n.severity] for n in d.notes]
    assert ranks == sorted(ranks)

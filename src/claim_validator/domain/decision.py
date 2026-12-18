"""The decision engine. A pure function: same inputs, same decision."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

from claim_validator.domain import deductible as deductible_rules
from claim_validator.domain.confidence import ConfidenceConfig, cap_at_medium, score
from claim_validator.domain.evaluators import ElementResult
from claim_validator.domain.logic import Tri, UnknownReason
from claim_validator.domain.models import (
    ChallengerVerdict,
    ClaimFacts,
    Clause,
    ClauseKind,
    Confidence,
    ConfidenceLevel,
    CoverageRef,
    DamageItem,
    Decision,
    DecisionKind,
    ElementJudgement,
    Evidence,
    ExclusionRef,
    ExclusionScope,
    ExclusionStatus,
    Fact,
    ItemOutcome,
    Note,
    Provenance,
    Severity,
    StructuredPolicy,
    Supports,
    Verification,
)
from claim_validator.domain.prechecks import GateOutcome, check_gates, fact_evidence
from claim_validator.domain.resolution import ClauseResult, evaluate_clause, resolve_elements

ENGINE_VERSION = "1.0.0"

ChallengerMode = Literal["off", "shadow", "gate"]


@dataclass(frozen=True)
class EngineConfig:
    confidence: ConfidenceConfig = field(default_factory=ConfidenceConfig)
    support_cap: float = 0.8
    challenger_mode: ChallengerMode = "gate"
    review_adverse: bool = True
    auto_limit: Decimal = Decimal(5000)


@dataclass
class _Outcome:
    kind: DecisionKind
    rule: str
    deciding: list[ElementResult]
    coverage: list[ClauseResult]
    exclusions: list[ClauseResult]
    covered_items: list[DamageItem] = field(default_factory=list)
    uncovered_items: list[tuple[DamageItem, str]] = field(default_factory=list)


def decide(
    policy: StructuredPolicy,
    facts: ClaimFacts,
    judgements: Sequence[ElementJudgement],
    challenger: ChallengerVerdict | None,
    config: EngineConfig,
    document_notes: Sequence[Note] = (),
) -> Decision:
    gate = check_gates(policy, facts)
    if gate.stop is not None:
        return _gate_decision(policy, facts, gate, config, document_notes)

    results = resolve_elements(
        policy, facts, {j.element_id: j for j in judgements}, config.support_cap
    )
    endorsements = policy.schedule.endorsements
    coverage = [
        evaluate_clause(c, results, endorsements) for c in policy.of_kind(ClauseKind.COVERAGE)
    ]
    exclusions = [
        evaluate_clause(c, results, endorsements) for c in policy.of_kind(ClauseKind.EXCLUSION)
    ]
    outcome = _apply_table(coverage, exclusions, facts)
    waiver_clause = policy.waiver
    waiver = evaluate_clause(waiver_clause, results, endorsements) if waiver_clause else None

    trace = [*gate.trace, outcome.rule]
    notes = [*gate.notes, *document_notes]
    deciding = list(outcome.deciding)
    if outcome.kind in (DecisionKind.COVERED, DecisionKind.PARTIAL) and waiver is not None:
        trace.append(f"WAIVER:{waiver.value.value.lower()}")
        if waiver.value is Tri.TRUE:
            deciding.extend(waiver.deciding)

    deciding_facts = _facts_of(deciding, facts)
    unverified = [f for f in deciding_facts if not f.source.verification.counts]

    agreement, challenger_notes, d2 = _compare_challenger(outcome, challenger, config)
    if config.challenger_mode != "gate" or challenger is None:
        agreement = _self_confidence(deciding)
    confidence = _confidence(deciding, deciding_facts, agreement, config)

    kind = outcome.kind
    # D1: a decisive answer needs confidence and verified evidence.
    if kind.decisive and (confidence.level is ConfidenceLevel.LOW or unverified):
        trace.append("D1:downgraded")
        notes.append(
            Note(
                severity=Severity.WARNING,
                code="NOT_RELIABLE_ENOUGH",
                message=f"The engine reached {kind.value}, but "
                + (
                    "its evidence includes quotes that could not be found in the claim"
                    if unverified
                    else "confidence is low"
                )
                + ". A person should decide.",
            )
        )
        kind = DecisionKind.UNCERTAIN
    else:
        trace.append("D1:pass")

    # D2: the blind challenger can escalate, never decide.
    if d2 is not None:
        trace.append(f"D2:{d2}")
        notes.extend(challenger_notes)
        if d2 == "opposite" and kind.decisive:
            kind = DecisionKind.UNCERTAIN
        elif d2 == "weaker":
            confidence = cap_at_medium(confidence, config.confidence)
    elif challenger is not None:
        trace.append(f"D2:{config.challenger_mode}")
        if config.challenger_mode == "shadow":
            notes.extend(n for n in challenger_notes if n.code == "CHALLENGER_VIEW")

    deductible = deductible_rules.compute(policy, kind, waiver)
    relevant = [r for r in coverage if r.value is Tri.TRUE or outcome.rule in ("R2", "R3")] + [
        r for r in exclusions if r.value is not Tri.FALSE
    ]
    notes.extend(_element_notes(relevant))
    notes.extend(_waiver_notes(waiver, facts, kind))
    notes.extend(_self_reported_notes(deciding_facts))
    if unverified:
        notes.append(
            Note(
                severity=Severity.WARNING,
                code="UNVERIFIED_CITATION",
                message="Some facts the decision relies on could not be located in the claim "
                "text: " + ", ".join(sorted({_label(f) for f in unverified})) + ".",
            )
        )

    if outcome.rule == "R8":
        notes.append(
            Note(
                severity=Severity.WARNING,
                code="NO_COVER_FOR_DAMAGE",
                message="The only cover that applies ("
                + _article_list(
                    {
                        r.clause.article or r.clause.clause_id
                        for r in outcome.coverage
                        if r.value is Tri.TRUE
                    }
                )
                + ") pays for a service, not for the damage claimed. "
                "A person should decide whether the damage is covered.",
            )
        )

    adverse = kind is DecisionKind.NOT_COVERED and config.review_adverse
    if adverse and _grounded_denial(outcome, deciding, facts, confidence):
        adverse = False
        trace.append("ADVERSE:grounded")
    review = _needs_review(kind, confidence, bool(unverified), d2, facts, notes, config, adverse)
    if adverse:
        notes.append(
            Note(
                severity=Severity.WARNING,
                code="ADVERSE_DECISION_REVIEW",
                message="A denial needs adjuster sign-off before it is communicated.",
            )
        )
    if _over_limit(facts, config):
        notes.append(
            Note(
                severity=Severity.INFO,
                code="ABOVE_AUTO_LIMIT",
                message=f"The estimate is above the automatic limit of EUR {config.auto_limit}.",
            )
        )

    return Decision(
        decision=kind,
        applicable_coverage=_coverage_refs(outcome),
        applicable_exclusions=_exclusion_refs(outcome),
        deductible=deductible,
        evidence=_evidence(outcome, deciding, waiver, facts, kind),
        confidence=confidence,
        notes=_dedupe(notes),
        requires_human_review=review,
        covered_items=_items_covered(outcome) if outcome.kind is DecisionKind.PARTIAL else None,
        uncovered_items=_items_uncovered(outcome) if outcome.rule in ("R5", "R7") else None,
        rule_trace=trace,
    )


def _label(found: Fact | DamageItem) -> str:
    return found.name if isinstance(found, Fact) else f"damage: {found.description}"


# --- decision table -----------------------------------------------------------


def _with_value(results: Iterable[ClauseResult], value: Tri) -> list[ClauseResult]:
    return [r for r in results if r.value is value]


def _apply_table(
    coverage: list[ClauseResult], exclusions: list[ClauseResult], facts: ClaimFacts
) -> _Outcome:
    claim_excl = [r for r in exclusions if r.clause.scope is ExclusionScope.CLAIM]
    item_excl = [r for r in exclusions if r.clause.scope is ExclusionScope.ITEM]
    applying = _with_value(coverage, Tri.TRUE)

    def outcome(kind: DecisionKind, rule: str, deciding: Iterable[ClauseResult]) -> _Outcome:
        elements = [e for r in deciding for e in r.deciding]
        return _Outcome(kind, rule, elements, coverage, exclusions)

    hit = _with_value(claim_excl, Tri.TRUE)
    if hit:
        return outcome(DecisionKind.NOT_COVERED, "R1:" + _articles(hit), hit)
    if coverage and all(r.value is Tri.FALSE for r in coverage):
        return outcome(DecisionKind.NOT_COVERED, "R2", coverage)
    if not applying:
        return outcome(DecisionKind.UNCERTAIN, "R3", _with_value(coverage, Tri.UNKNOWN))
    maybe = _with_value(claim_excl + item_excl, Tri.UNKNOWN)
    if maybe:
        return outcome(DecisionKind.UNCERTAIN, "R4:" + _articles(maybe), maybe)

    covered_subjects = {s for r in applying for s in r.clause.subjects}
    if facts.damage_items and not covered_subjects:
        return outcome(DecisionKind.UNCERTAIN, "R8", applying)
    excluded = {
        s: r.clause for r in _with_value(item_excl, Tri.TRUE) for s in r.clause.applies_to_subjects
    }
    covered: list[DamageItem] = []
    uncovered: list[tuple[DamageItem, str]] = []
    for item in facts.damage_items:
        if item.subject in excluded:
            uncovered.append((item, f"Excluded by {excluded[item.subject].reference}."))
        elif item.subject not in covered_subjects:
            uncovered.append(
                (item, f"Not covered: {item.subject.replace('_', ' ')} is outside the cover.")
            )
        else:
            covered.append(item)
    if uncovered:
        if covered:
            result = outcome(DecisionKind.PARTIAL, "R5", applying)
        else:
            result = outcome(DecisionKind.NOT_COVERED, "R7", applying)
        result.covered_items, result.uncovered_items = covered, uncovered
        return result
    return outcome(DecisionKind.COVERED, "R6", applying)


def _articles(results: Iterable[ClauseResult]) -> str:
    return ",".join(
        f"art-{r.clause.article}" if r.clause.article else r.clause.clause_id for r in results
    )


# --- challenger (rule D2) -----------------------------------------------------


def _article_list(articles: set[str]) -> str:
    names = [f"Art. {a}" for a in sorted(articles)]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _articles_differ_message(ours: set[str], theirs: set[str]) -> str:
    parts = ["The independent reading reached the same decision on different articles."]
    if ours - theirs:
        parts.append(f"Only this result relies on {_article_list(ours - theirs)}.")
    if theirs - ours:
        parts.append(f"Only the independent reading relies on {_article_list(theirs - ours)}.")
    if ours & theirs:
        parts.append(f"Both rely on {_article_list(ours & theirs)}.")
    return " ".join(parts)


def _compare_challenger(
    outcome: _Outcome, verdict: ChallengerVerdict | None, config: EngineConfig
) -> tuple[float, list[Note], str | None]:
    if verdict is None:
        return 1.0, [], None
    engine = outcome.kind
    view = Note(
        severity=Severity.INFO,
        code="CHALLENGER_VIEW",
        message=f"An independent reading of the documents concluded {verdict.decision.value}: "
        f"{verdict.rationale}",
    )
    if config.challenger_mode != "gate":
        return 1.0, [view], None

    if verdict.decision is engine:
        ours, theirs = _deciding_articles(outcome, verdict)
        if ours == theirs:
            return 1.0, [], "agree"
        mismatch = Note(
            severity=Severity.WARNING,
            code="CHALLENGER_ARTICLES_DIFFER",
            message=_articles_differ_message(ours, theirs),
        )
        return 0.5, [mismatch], "agree_articles_differ"

    if engine.decisive and verdict.decision.decisive:
        disagree = Note(
            severity=Severity.WARNING,
            code="CHALLENGER_DISAGREES",
            message=f"The engine reached {engine.value} and an independent reading reached "
            f"{verdict.decision.value}. Two methods disagree, so a person should decide. "
            f"Independent reading: {verdict.rationale}",
        )
        return 0.0, [disagree], "opposite"
    if engine is DecisionKind.UNCERTAIN:
        return 0.0, [view], "engine_uncertain_kept"
    weaker = Note(
        severity=Severity.WARNING,
        code="CHALLENGER_DISAGREES",
        message=f"An independent reading concluded {verdict.decision.value}. The engine decision "
        f"is kept and sent for review. Independent reading: {verdict.rationale}",
    )
    return 0.0, [weaker], "weaker"


def _deciding_articles(outcome: _Outcome, verdict: ChallengerVerdict) -> tuple[set[str], set[str]]:
    """The articles that carry the decision: exclusions for a denial or an UNCERTAIN on a
    possible exclusion, coverage clauses otherwise. Listing extra context is not a mismatch."""
    if outcome.rule == "R7":
        ours = {
            r.clause.article
            for r in [*outcome.coverage, *outcome.exclusions]
            if r.value is Tri.TRUE
        }
        theirs = set(verdict.coverage_articles) | set(verdict.exclusion_articles)
        return {a for a in ours if a}, theirs
    if outcome.kind is DecisionKind.NOT_COVERED and outcome.rule.startswith("R1"):
        ours = {r.clause.article for r in outcome.exclusions if r.value is Tri.TRUE}
        return {a for a in ours if a}, set(verdict.exclusion_articles)
    if outcome.kind is DecisionKind.UNCERTAIN and outcome.rule.startswith("R4"):
        ours = {r.clause.article for r in outcome.exclusions if r.value is Tri.UNKNOWN}
        return {a for a in ours if a}, set(verdict.exclusion_articles)
    ours = {r.clause.article for r in outcome.coverage if r.value is Tri.TRUE}
    return {a for a in ours if a}, set(verdict.coverage_articles)


# --- confidence ---------------------------------------------------------------


def _facts_of(deciding: Iterable[ElementResult], facts: ClaimFacts) -> list[Fact | DamageItem]:
    seen: dict[str, Fact | DamageItem] = {}
    for result in deciding:
        for fact_id in result.fact_ids:
            found = facts.by_id(fact_id)
            if found is not None:
                seen[fact_id] = found
    return list(seen.values())


def _self_confidence(deciding: Sequence[ElementResult]) -> float:
    llm = [r.support for r in deciding if r.assessed_by == "llm"]
    return sum(llm) / len(llm) if llm else 1.0


def _confidence(
    deciding: Sequence[ElementResult],
    deciding_facts: Sequence[Fact | DamageItem],
    agreement: float,
    config: EngineConfig,
) -> Confidence:
    support = sum(r.support for r in deciding) / len(deciding) if deciding else 1.0
    if deciding_facts:
        verified = sum(f.source.verification.counts for f in deciding_facts) / len(deciding_facts)
        provenance = sum(f.provenance.weight for f in deciding_facts) / len(deciding_facts)
    else:
        verified, provenance = 1.0, 1.0
    return score(support, verified, provenance, agreement, config.confidence)


# --- review routing -----------------------------------------------------------


def _over_limit(facts: ClaimFacts, config: EngineConfig) -> bool:
    total = facts.first_value("estimate.total")
    return isinstance(total, Decimal) and total > config.auto_limit


def _grounded_denial(
    outcome: _Outcome,
    deciding: Sequence[ElementResult],
    facts: ClaimFacts,
    confidence: Confidence,
) -> bool:
    """A denial that needs no sign-off: an exclusion decided by code alone, each deciding
    element backed by an official record, with high confidence. A claim-form copy of the
    same value does not matter: conflicting values would have left the element UNKNOWN.
    Anything resting on a model judgement or only on the claimant's account still goes to
    a person."""
    return (
        outcome.rule.startswith("R1")
        and confidence.level is ConfidenceLevel.HIGH
        and bool(deciding)
        and all(e.assessed_by == "code" and _has_official_record(e, facts) for e in deciding)
    )


def _has_official_record(element: ElementResult, facts: ClaimFacts) -> bool:
    return any(
        (fact := facts.by_id(fact_id)) is not None and fact.provenance is Provenance.OFFICIAL_RECORD
        for fact_id in element.fact_ids
    )


def _needs_review(
    kind: DecisionKind,
    confidence: Confidence,
    unverified: bool,
    d2: str | None,
    facts: ClaimFacts,
    notes: Sequence[Note],
    config: EngineConfig,
    adverse: bool,
) -> bool:
    return (
        kind in (DecisionKind.UNCERTAIN, DecisionKind.PARTIAL)
        or confidence.level is not ConfidenceLevel.HIGH
        or unverified
        or (d2 is not None and d2 != "agree")
        or adverse
        or _over_limit(facts, config)
        or any(n.code in ("INSTRUCTION_IN_DOCUMENT", "SELF_REPORTED_FACTS") for n in notes)
    )


# --- explanation --------------------------------------------------------------


def _coverage_refs(outcome: _Outcome) -> list[CoverageRef]:
    return [
        CoverageRef(article=r.clause.article, title=r.clause.title, text=r.clause.text)
        for r in outcome.coverage
        if r.value is Tri.TRUE
    ]


def _reasoning(result: ClauseResult) -> str:
    parts = [e.rationale for e in result.deciding if e.rationale]
    return " ".join(dict.fromkeys(parts)) or result.clause.text


def _exclusion_refs(outcome: _Outcome) -> list[ExclusionRef]:
    refs = []
    for r in outcome.exclusions:
        if r.value is Tri.FALSE:
            continue
        status = ExclusionStatus.APPLIES if r.value is Tri.TRUE else ExclusionStatus.MAY_APPLY
        refs.append(
            ExclusionRef(
                article=r.clause.article, text=r.clause.text, status=status, reasoning=_reasoning(r)
            )
        )
    return refs


def _clause_evidence(clause: Clause, supports: Supports) -> Evidence:
    return Evidence(
        source="policy",
        reference=clause.reference,
        quote=clause.text,
        span=clause.span,
        verification=Verification.VERIFIED,
        supports=supports,
    )


def _item_evidence(item: DamageItem, supports: Supports) -> Evidence:
    return Evidence(
        source="claim",
        reference=f"damage: {item.description}",
        quote=item.source.quote,
        span=item.source.span,
        verification=item.source.verification,
        supports=supports,
    )


def _evidence(
    outcome: _Outcome,
    deciding: Sequence[ElementResult],
    waiver: ClauseResult | None,
    facts: ClaimFacts,
    kind: DecisionKind,
) -> list[Evidence]:
    items: list[Evidence] = []
    deciding_ids = {r.element_id for r in deciding}

    def add_facts(results: Iterable[ElementResult], supports: Supports) -> None:
        for result in results:
            if result.element_id not in deciding_ids:
                continue
            for fact_id in result.fact_ids:
                found = facts.by_id(fact_id)
                if found is None or not found.source.verification.counts:
                    continue
                if isinstance(found, Fact):
                    items.append(fact_evidence(found, supports))
                else:
                    items.append(_item_evidence(found, supports))

    for r in outcome.coverage:
        if r.value is Tri.TRUE:
            items.append(_clause_evidence(r.clause, "coverage"))
            add_facts(r.deciding, "coverage")
    for r in outcome.exclusions:
        if r.value is not Tri.FALSE:
            items.append(_clause_evidence(r.clause, "exclusion"))
            add_facts(r.deciding, "exclusion")
    if outcome.rule == "R2":
        for r in outcome.coverage:
            add_facts(r.deciding, "coverage")
    if waiver is not None and waiver.value is Tri.TRUE and kind is not DecisionKind.NOT_COVERED:
        items.append(_clause_evidence(waiver.clause, "deductible"))
        add_facts(waiver.deciding, "deductible")

    unique: dict[tuple[str, str, str], Evidence] = {}
    for ev in items:
        unique.setdefault((ev.source, ev.quote, ev.supports), ev)
    return list(unique.values())


def _element_notes(results: Iterable[ClauseResult]) -> list[Note]:
    notes: list[Note] = []
    for r in results:
        for element in r.deciding:
            notes.extend(element.notes)
            if element.value is not Tri.UNKNOWN:
                continue
            if element.reason is UnknownReason.AMBIGUOUS_WORDING:
                readings = " ".join(
                    f"Reading {i}: {text}" for i, text in enumerate(element.readings, start=1)
                )
                notes.append(
                    Note(
                        severity=Severity.WARNING,
                        code="AMBIGUOUS_WORDING",
                        message=f"{r.clause.reference} can be read more than one way. {readings}",
                    )
                )
                if r.clause.kind is ClauseKind.EXCLUSION:
                    notes.append(
                        Note(
                            severity=Severity.INFO,
                            code="INTERPRETATION_PRINCIPLE",
                            message="Ambiguous policy wording is often interpreted in favour of "
                            "the insured. Whether that applies here is for the adjuster or the "
                            "legal team to decide.",
                        )
                    )
            elif element.reason is UnknownReason.CONFLICTING_FACTS:
                notes.append(
                    Note(
                        severity=Severity.WARNING,
                        code="CONFLICTING_FACTS",
                        message=f"{r.clause.reference}: {element.rationale}",
                    )
                )
            else:
                notes.append(
                    Note(
                        severity=Severity.WARNING,
                        code="MISSING_EVIDENCE",
                        message=f"{r.clause.reference}: {element.rationale} To resolve: obtain "
                        f"{element.missing_fact or 'the missing information'}.",
                    )
                )
    return notes


def _waiver_notes(waiver: ClauseResult | None, facts: ClaimFacts, kind: DecisionKind) -> list[Note]:
    if waiver is None or kind is DecisionKind.NOT_COVERED:
        return []
    notes: list[Note] = []
    if waiver.value is Tri.TRUE:
        weak = sorted(
            {
                f.name
                for f in _facts_of(waiver.deciding, facts)
                if isinstance(f, Fact) and f.provenance is not Provenance.OFFICIAL_RECORD
            }
        )
        if weak:
            police = facts.first_value("police_report.exists")
            no_report = " No police report was made." if police is False else ""
            notes.append(
                Note(
                    severity=Severity.INFO,
                    code="WAIVER_NOT_OFFICIALLY_CONFIRMED",
                    message="The deductible waiver relies on facts that are not officially "
                    f"recorded ({', '.join(weak)}).{no_report} If the other party disputes "
                    "fault, the deductible applies.",
                )
            )
        insurer = facts.first_value("third_party.insurer")
        notes.append(
            Note(
                severity=Severity.INFO,
                code="RECOVERY_POSSIBLE",
                message="The other party is identified and insured"
                + (f" ({insurer})" if insurer else "")
                + "; the costs can be recovered from their insurer.",
            )
        )
    elif waiver.value is Tri.UNKNOWN:
        missing = sorted({e.missing_fact for e in waiver.deciding if e.missing_fact})
        notes.append(
            Note(
                severity=Severity.INFO,
                code="WAIVER_MAY_APPLY",
                message="The deductible may be waived if these are confirmed: "
                + (", ".join(missing) or "the waiver conditions")
                + ".",
            )
        )
    return notes


def _self_reported_notes(deciding_facts: Sequence[Fact | DamageItem]) -> list[Note]:
    own = sorted(
        {
            f.name
            for f in deciding_facts
            if isinstance(f, Fact) and f.provenance is Provenance.POLICYHOLDER_STATEMENT
        }
    )
    if not own:
        return []
    return [
        Note(
            severity=Severity.WARNING,
            code="SELF_REPORTED_FACTS",
            message="The decision relies on the policyholder's own statements, which are not "
            f"independently confirmed ({', '.join(own)}). A person should check them against "
            "proof before the decision is communicated.",
        )
    ]


def _items_covered(outcome: _Outcome) -> list[ItemOutcome]:
    return [
        ItemOutcome(description=i.description, estimate=i.estimate, reason="Covered.")
        for i in outcome.covered_items
    ]


def _items_uncovered(outcome: _Outcome) -> list[ItemOutcome]:
    return [
        ItemOutcome(description=i.description, estimate=i.estimate, reason=reason)
        for i, reason in outcome.uncovered_items
    ]


def _dedupe(notes: Iterable[Note]) -> list[Note]:
    unique: dict[tuple[str, str], Note] = {}
    for note in notes:
        unique.setdefault((note.code, note.message), note)
    order = {Severity.CRITICAL: 0, Severity.WARNING: 1, Severity.INFO: 2}
    return sorted(unique.values(), key=lambda n: order[n.severity])


# --- gate decisions -----------------------------------------------------------


def _gate_decision(
    policy: StructuredPolicy,
    facts: ClaimFacts,
    gate: GateOutcome,
    config: EngineConfig,
    document_notes: Sequence[Note],
) -> Decision:
    assert gate.stop is not None
    gate_facts = gate.facts
    if gate_facts:
        verified = sum(f.source.verification.counts for f in gate_facts) / len(gate_facts)
        provenance = sum(f.provenance.weight for f in gate_facts) / len(gate_facts)
    else:
        verified, provenance = 1.0, 1.0
    confidence = score(1.0, verified, provenance, 1.0, config.confidence)
    kind = gate.stop
    trace = list(gate.trace)
    notes = [*gate.notes, *document_notes]
    if kind.decisive and (confidence.level is ConfidenceLevel.LOW or verified < 1.0):
        kind = DecisionKind.UNCERTAIN
        trace.append("D1:downgraded")
    if kind is DecisionKind.NOT_COVERED and config.review_adverse:
        notes.append(
            Note(
                severity=Severity.WARNING,
                code="ADVERSE_DECISION_REVIEW",
                message="A denial needs adjuster sign-off before it is communicated.",
            )
        )
    evidence = [
        *gate.evidence,
        *(fact_evidence(f) for f in gate_facts if f.source.verification.counts),
    ]
    return Decision(
        decision=kind,
        applicable_coverage=[],
        applicable_exclusions=[],
        deductible=deductible_rules.compute(policy, kind, None),
        evidence=evidence,
        confidence=confidence,
        notes=_dedupe(notes),
        requires_human_review=_needs_review(
            kind,
            confidence,
            verified < 1.0,
            None,
            facts,
            notes,
            config,
            kind is DecisionKind.NOT_COVERED and config.review_adverse,
        ),
        rule_trace=trace,
    )

"""Gate rules G1-G4, checked before the decision table."""

import re
from dataclasses import dataclass, field
from datetime import date

from claim_validator.domain.models import (
    ClaimFacts,
    DecisionKind,
    Evidence,
    Fact,
    Note,
    Severity,
    StructuredPolicy,
    Supports,
)


class PolicyMismatchError(Exception):
    """G1: the claim refers to a different policy. A request error, not a decision."""

    def __init__(self, claim_policy_number: str, policy_number: str) -> None:
        super().__init__(
            f"The claim refers to policy {claim_policy_number}, "
            f"but the policy given is {policy_number}."
        )
        self.claim_policy_number = claim_policy_number
        self.policy_number = policy_number


@dataclass
class GateOutcome:
    stop: DecisionKind | None = None
    trace: list[str] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    facts: list[Fact] = field(default_factory=list)


def _identifier(value: str) -> str:
    return re.sub(r"[\s\-]", "", value).upper()


def fact_evidence(fact: Fact, supports: Supports = "gate") -> Evidence:
    return Evidence(
        source="claim",
        reference=fact.name,
        quote=fact.source.quote,
        span=fact.source.span,
        verification=fact.source.verification,
        supports=supports,
    )


def schedule_evidence(policy: StructuredPolicy, key: str, reference: str) -> list[Evidence]:
    ref = policy.schedule.sources.get(key)
    if ref is None:
        return []
    return [
        Evidence(
            source="policy",
            reference=reference,
            quote=ref.quote,
            span=ref.span,
            verification=ref.verification,
            supports="gate",
        )
    ]


def check_gates(policy: StructuredPolicy, facts: ClaimFacts) -> GateOutcome:
    out = GateOutcome()
    schedule = policy.schedule

    # G1: policy number
    claimed = facts.named("claim.policy_number")
    if claimed and schedule.policy_number:
        for fact in claimed:
            if _identifier(str(fact.value)) != _identifier(schedule.policy_number):
                raise PolicyMismatchError(str(fact.value), schedule.policy_number)
        out.trace.append("G1:pass")
    else:
        out.trace.append("G1:skipped")
        out.notes.append(
            Note(
                severity=Severity.INFO,
                code="POLICY_NUMBER_NOT_CHECKED",
                message="The policy number could not be compared, because the claim or "
                "the policy does not state it.",
            )
        )

    # G4 first part: the incident date is needed by G2
    dates = facts.named("incident.date")
    distinct = {f.value for f in dates}
    if len(distinct) > 1:
        out.stop = DecisionKind.UNCERTAIN
        out.trace.append("G4:conflicting_dates")
        out.facts.extend(dates)
        out.notes.append(
            Note(
                severity=Severity.WARNING,
                code="CONFLICTING_FACTS",
                message="The claim gives more than one incident date. Confirm the date.",
            )
        )
        return out

    # G2: coverage period
    incident = next(iter(distinct), None)
    if isinstance(incident, date):
        if schedule.period_start is None or schedule.period_end is None:
            out.stop = DecisionKind.UNCERTAIN
            out.trace.append("G2:no_period")
            out.notes.append(
                Note(
                    severity=Severity.WARNING,
                    code="PERIOD_UNKNOWN",
                    message="The coverage period could not be read from the policy.",
                )
            )
            return out
        if not schedule.period_start <= incident <= schedule.period_end:
            out.stop = DecisionKind.NOT_COVERED
            out.trace.append("G2:outside_period")
            out.facts.extend(dates)
            out.evidence.extend(schedule_evidence(policy, "period", "Coverage Period"))
            out.notes.append(
                Note(
                    severity=Severity.CRITICAL,
                    code="OUTSIDE_COVERAGE_PERIOD",
                    message=f"The incident date {incident.isoformat()} is outside the coverage "
                    f"period {schedule.period_start.isoformat()} to "
                    f"{schedule.period_end.isoformat()}.",
                )
            )
            return out
        out.trace.append("G2:pass")

    # G3: vehicle
    plates = facts.named("vehicle.plate")
    if plates and schedule.vehicle_plate:
        if any(_identifier(str(p.value)) != _identifier(schedule.vehicle_plate) for p in plates):
            out.stop = DecisionKind.UNCERTAIN
            out.trace.append("G3:vehicle_mismatch")
            out.facts.extend(plates)
            out.evidence.extend(schedule_evidence(policy, "vehicle_plate", "Vehicle"))
            out.notes.append(
                Note(
                    severity=Severity.WARNING,
                    code="VEHICLE_MISMATCH",
                    message=f"The claim names vehicle {plates[0].value}, but the policy insures "
                    f"{schedule.vehicle_plate}. Confirm which vehicle was damaged.",
                )
            )
            return out
        out.trace.append("G3:pass")
    else:
        out.trace.append("G3:skipped")

    # G4: critical facts
    missing = [name for name in ("incident.date", "incident.type") if not facts.named(name)]
    if missing:
        out.stop = DecisionKind.UNCERTAIN
        out.trace.append("G4:missing_" + "_".join(m.split(".")[1] for m in missing))
        out.notes.append(
            Note(
                severity=Severity.WARNING,
                code="MISSING_FACT",
                message="The claim does not state: " + ", ".join(missing) + ".",
            )
        )
        return out
    out.trace.append("G4:pass")
    return out

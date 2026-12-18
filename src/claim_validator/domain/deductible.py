"""The deductible and the Special Conditions waiver."""

from decimal import Decimal

from claim_validator.domain.logic import Tri
from claim_validator.domain.models import DecisionKind, Deductible, StructuredPolicy
from claim_validator.domain.resolution import ClauseResult


def compute(
    policy: StructuredPolicy, decision: DecisionKind, waiver: ClauseResult | None
) -> Deductible | None:
    if decision is DecisionKind.NOT_COVERED:
        return None
    base = policy.schedule.deductible
    if base is None:
        return None

    conditional = (
        " Applies if the claim is found covered." if decision is DecisionKind.UNCERTAIN else ""
    )
    once = " Applied once, to the covered part." if decision is DecisionKind.PARTIAL else ""

    if waiver is not None and waiver.value is Tri.TRUE:
        return Deductible(
            amount=Decimal("0.00"),
            currency=base.currency,
            waived=True,
            basis=f"{waiver.clause.title}: {waiver.clause.text}{conditional}",
        )
    if waiver is not None and waiver.value is Tri.UNKNOWN:
        reason = " The waiver may apply once the missing facts are confirmed."
    elif waiver is not None:
        reason = " The waiver conditions are not met."
    else:
        reason = ""
    return Deductible(
        amount=base.amount.quantize(Decimal("0.01")),
        currency=base.currency,
        waived=False,
        basis=f"Policy deductible.{reason}{conditional}{once}".strip(),
    )

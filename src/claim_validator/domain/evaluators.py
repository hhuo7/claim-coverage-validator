"""Evaluation of computable elements against typed claim facts. No LLM involved."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal

from claim_validator.domain.facts import DAMAGE_SUBJECTS_FACT, TESTABLE_FACTS, FactValue
from claim_validator.domain.logic import Tri, UnknownReason, from_bool
from claim_validator.domain.models import (
    ClaimFacts,
    ComputableElement,
    ElementValue,
    FactTest,
    Note,
    Operator,
    Severity,
)


@dataclass(frozen=True)
class ElementResult:
    element_id: str
    value: Tri
    reason: UnknownReason | None = None
    support: float = 1.0
    fact_ids: tuple[str, ...] = ()
    rationale: str = ""
    readings: tuple[str, ...] = ()
    missing_fact: str | None = None
    assessed_by: Literal["code", "llm"] = "code"
    not_triggered: bool = False
    notes: tuple[Note, ...] = field(default_factory=tuple)


# Factors to a common unit. BAC: per mille (g/L) is the Dutch convention.
_UNIT_FACTORS: dict[str, Decimal] = {
    "per_mille": Decimal(1),
    "promille": Decimal(1),
    "‰": Decimal(1),
    "g/l": Decimal(1),
    "percent": Decimal(10),
    "%": Decimal(10),
}


def _observed(
    fact_name: str, facts: ClaimFacts
) -> list[tuple[str, FactValue | set[str], str | None]]:
    """Return (id, value, unit) for every observation of a fact, including derived ones."""
    if fact_name == DAMAGE_SUBJECTS_FACT:
        if not facts.damage_items:
            return []
        subjects: set[str] = {item.subject for item in facts.damage_items}
        return [(item.item_id, subjects, None) for item in facts.damage_items]
    return [(f.fact_id, f.value, f.unit) for f in facts.named(fact_name)]


def _compare(operator: Operator, actual: FactValue | set[str], expected: ElementValue) -> bool:
    if operator is Operator.CONTAINS:
        if not isinstance(actual, set):
            raise TypeError("contains needs a set-valued fact")
        return str(expected) in actual
    if operator is Operator.IN:
        options = expected if isinstance(expected, list) else [str(expected)]
        return str(actual).lower() in {o.lower() for o in options}
    if isinstance(actual, str) and isinstance(expected, str):
        left, right = actual.casefold(), expected.casefold()
        if operator is Operator.EQ:
            return left == right
        if operator is Operator.NE:
            return left != right
        raise TypeError(f"{operator} is not defined for text")
    if operator is Operator.EQ:
        return actual == expected
    if operator is Operator.NE:
        return actual != expected
    if not (
        (isinstance(actual, Decimal) and isinstance(expected, Decimal))
        or (isinstance(actual, date) and isinstance(expected, date))
    ):
        raise TypeError(f"{operator} needs two numbers or two dates")
    match operator:
        case Operator.LT:
            return actual < expected  # type: ignore[operator]
        case Operator.LE:
            return actual <= expected  # type: ignore[operator]
        case Operator.GT:
            return actual > expected  # type: ignore[operator]
        case Operator.GE:
            return actual >= expected  # type: ignore[operator]
    raise TypeError(f"unsupported operator {operator}")


def _to_element_unit(
    value: FactValue | set[str], fact_unit: str | None, element_unit: str | None
) -> tuple[FactValue | set[str] | None, bool]:
    """Convert a numeric fact into the element's unit.

    Returns (converted value or None when units cannot be reconciled, unit_assumed).
    """
    if not isinstance(value, Decimal):
        return value, False
    if not fact_unit or not element_unit:
        return value, True
    f_key, e_key = fact_unit.strip().lower(), element_unit.strip().lower()
    if f_key == e_key:
        return value, False
    if f_key in _UNIT_FACTORS and e_key in _UNIT_FACTORS:
        return value * _UNIT_FACTORS[f_key] / _UNIT_FACTORS[e_key], False
    return None, False


def evaluate(element: ComputableElement, facts: ClaimFacts) -> ElementResult:
    observations = _observed(element.fact, facts)
    if not observations:
        described = TESTABLE_FACTS[element.fact].description.lower()
        return ElementResult(
            element_id=element.element_id,
            value=Tri.UNKNOWN,
            reason=UnknownReason.MISSING_FACT,
            missing_fact=element.fact,
            rationale=f"The claim does not state {described}.",
        )

    outcomes: set[bool] = set()
    unit_assumed = False
    for _, value, unit in observations:
        converted, assumed = _to_element_unit(value, unit, element.unit)
        if converted is None:
            return ElementResult(
                element_id=element.element_id,
                value=Tri.UNKNOWN,
                reason=UnknownReason.MISSING_FACT,
                missing_fact=f"{element.fact} in {element.unit}",
                fact_ids=tuple(i for i, _, _ in observations),
                rationale=f"The claim gives {element.fact} in '{unit}', which cannot be "
                f"converted to '{element.unit}'.",
            )
        unit_assumed = unit_assumed or assumed
        outcomes.add(_compare(element.operator, converted, element.value))

    ids = tuple(dict.fromkeys(i for i, _, _ in observations))
    if len(outcomes) > 1:
        return ElementResult(
            element_id=element.element_id,
            value=Tri.UNKNOWN,
            reason=UnknownReason.CONFLICTING_FACTS,
            fact_ids=ids,
            missing_fact=f"a consistent value for {element.fact}",
            rationale=f"The claim gives conflicting values for {element.fact}.",
        )

    shown = observations[0][1]
    shown_text = ", ".join(sorted(shown)) if isinstance(shown, set) else str(shown)
    notes: tuple[Note, ...] = ()
    if unit_assumed:
        notes = (
            Note(
                severity=Severity.INFO,
                code="UNIT_ASSUMED",
                message=f"No unit is stated for {element.fact} on one side of the comparison; "
                "the policy and the claim are read in the same unit.",
            ),
        )
    return ElementResult(
        element_id=element.element_id,
        value=from_bool(outcomes.pop()),
        fact_ids=ids,
        rationale=f"{element.fact} is {shown_text}; the condition is "
        f"{element.fact} {element.operator.value} {_show(element.value)}.",
        notes=notes,
    )


def indicator_holds(test: FactTest, facts: ClaimFacts) -> bool:
    """True when an indicator test is met by at least one observation."""
    for _, value, _ in _observed(test.fact, facts):
        try:
            if _compare(test.operator, value, test.value):
                return True
        except TypeError:
            continue
    return False


def _show(value: ElementValue) -> str:
    if isinstance(value, list):
        return "{" + ", ".join(value) + "}"
    return str(value).lower() if isinstance(value, bool) else str(value)

from decimal import Decimal

import pytest

from claim_validator.domain.evaluators import evaluate, indicator_holds
from claim_validator.domain.logic import Tri, UnknownReason
from claim_validator.domain.models import (
    ClaimFacts,
    ComputableElement,
    DamageItem,
    FactTest,
    Provenance,
    SourceRef,
)
from tests.builders import make_fact


def element(fact: str, operator: str, value: object, unit: str | None = None) -> ComputableElement:
    return ComputableElement.model_validate(
        {
            "element_id": "c/e1",
            "description": "test",
            "fact": fact,
            "operator": operator,
            "value": value,
            "unit": unit,
        }
    )


def facts(*items: tuple[str, object] | tuple[str, object, str]) -> ClaimFacts:
    built = []
    for n, item in enumerate(items, start=1):
        unit = item[2] if len(item) == 3 else None
        built.append(make_fact(f"f{n}", item[0], item[1], unit=unit))  # type: ignore[arg-type]
    return ClaimFacts(facts=built)


def damage(*subjects: str) -> ClaimFacts:
    return ClaimFacts(
        damage_items=[
            DamageItem(
                item_id=f"d{n}",
                description=s,
                subject=s,
                provenance=Provenance.CLAIM_FORM,
                source=SourceRef(quote=s),
            )
            for n, s in enumerate(subjects, start=1)
        ]
    )


@pytest.mark.parametrize(
    ("bac", "expected"), [("0.9", Tri.TRUE), ("0.5", Tri.FALSE), ("0.2", Tri.FALSE)]
)
def test_numeric_threshold(bac: str, expected: Tri) -> None:
    result = evaluate(element("driver.bac", ">", 0.5), facts(("driver.bac", bac)))
    assert result.value is expected
    assert result.fact_ids == ("f1",)


def test_missing_fact_is_unknown_with_the_fact_named() -> None:
    result = evaluate(element("driver.bac", ">", 0.5), ClaimFacts())
    assert result.value is Tri.UNKNOWN
    assert result.reason is UnknownReason.MISSING_FACT
    assert result.missing_fact == "driver.bac"


def test_conflicting_observations_are_unknown() -> None:
    result = evaluate(
        element("driver.bac", ">", 0.5), facts(("driver.bac", "0.9"), ("driver.bac", "0.3"))
    )
    assert result.value is Tri.UNKNOWN
    assert result.reason is UnknownReason.CONFLICTING_FACTS
    assert result.fact_ids == ("f1", "f2")


def test_agreeing_observations_are_not_a_conflict() -> None:
    result = evaluate(
        element("driver.bac", ">", 0.5), facts(("driver.bac", "0.9"), ("driver.bac", "0.8"))
    )
    assert result.value is Tri.TRUE


def test_percent_is_converted_to_per_mille() -> None:
    # 0.09 % is 0.9 per mille, above the 0.5 limit.
    result = evaluate(
        element("driver.bac", ">", 0.5, unit="per_mille"),
        facts(("driver.bac", "0.09", "percent")),
    )
    assert result.value is Tri.TRUE
    assert not result.notes


def test_unconvertible_units_are_unknown() -> None:
    result = evaluate(
        element("driver.bac", ">", 0.5, unit="per_mille"), facts(("driver.bac", "40", "mg/100ml"))
    )
    assert result.value is Tri.UNKNOWN
    assert result.missing_fact == "driver.bac in per_mille"


def test_a_missing_unit_is_assumed_and_noted() -> None:
    result = evaluate(element("driver.bac", ">", 0.5), facts(("driver.bac", "0.9")))
    assert result.value is Tri.TRUE
    assert [n.code for n in result.notes] == ["UNIT_ASSUMED"]


def test_choice_membership() -> None:
    test = element("incident.cause", "in", ["collision", "fire", "theft"])
    assert evaluate(test, facts(("incident.cause", "collision"))).value is Tri.TRUE
    assert evaluate(test, facts(("incident.cause", "vandalism"))).value is Tri.FALSE


def test_text_equality_ignores_case() -> None:
    test = element("vehicle.plate", "==", "XX-123-YY")
    assert evaluate(test, facts(("vehicle.plate", "xx-123-yy"))).value is Tri.TRUE


def test_damage_subjects_are_derived_from_damage_items() -> None:
    test = element("damage.subjects", "contains", "insured_vehicle")
    result = evaluate(test, damage("insured_vehicle", "personal_belongings"))
    assert result.value is Tri.TRUE
    assert result.fact_ids == ("d1", "d2")
    assert evaluate(test, damage("person")).value is Tri.FALSE
    assert evaluate(test, ClaimFacts()).value is Tri.UNKNOWN


def test_boolean_fact() -> None:
    test = element("policyholder.at_fault", "==", False)
    assert evaluate(test, facts(("policyholder.at_fault", "no"))).value is Tri.TRUE
    assert evaluate(test, facts(("policyholder.at_fault", True))).value is Tri.FALSE


def test_indicators() -> None:
    test = FactTest.model_validate(
        {"fact": "driver.alcohol_involved", "operator": "==", "value": True}
    )
    assert indicator_holds(test, facts(("driver.alcohol_involved", True)))
    assert not indicator_holds(test, facts(("driver.alcohol_involved", False)))
    assert not indicator_holds(test, ClaimFacts())


def test_decimal_values_compare_exactly() -> None:
    test = element("estimate.total", ">=", "5000")
    assert test.value == Decimal(5000)
    assert evaluate(test, facts(("estimate.total", "5,000.00"))).value is Tri.TRUE

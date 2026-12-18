from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from claim_validator.domain.facts import FACT_CATALOGUE, coerce, to_bool, to_date, to_number
from claim_validator.domain.models import ComputableElement, Fact


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("3,400", Decimal("3400")),
        ("EUR 1,250.00", Decimal("1250.00")),
        ("0,9", Decimal("0.9")),
        ("1.250,50", Decimal("1250.50")),
        (0.5, Decimal("0.5")),
        (8200, Decimal("8200")),
    ],
)
def test_to_number(raw: object, expected: Decimal) -> None:
    assert to_number(raw) == expected


@pytest.mark.parametrize("raw", [True, "abc", ""])
def test_to_number_rejects(raw: object) -> None:
    with pytest.raises(ValueError):
        to_number(raw)


@pytest.mark.parametrize(
    "raw", ["2024-10-14", "14 October 2024", "14 Oct 2024", "October 14, 2024", "14/10/2024"]
)
def test_to_date(raw: str) -> None:
    assert to_date(raw) == date(2024, 10, 14)


def test_to_date_rejects_text() -> None:
    with pytest.raises(ValueError):
        to_date("last Tuesday")


@pytest.mark.parametrize(("raw", "expected"), [("Yes", True), ("no", False), ("none", False)])
def test_to_bool(raw: str, expected: bool) -> None:
    assert to_bool(raw) is expected


def test_to_bool_rejects_maybe() -> None:
    with pytest.raises(ValueError):
        to_bool("maybe")


def test_choice_values_must_be_in_the_catalogue() -> None:
    spec = FACT_CATALOGUE["incident.cause"]
    assert coerce(spec, "Collision") == "collision"
    with pytest.raises(ValueError):
        coerce(spec, "meteor")


@given(st.decimals(min_value=0, max_value=10_000_000, places=2, allow_nan=False))
def test_numbers_survive_a_json_round_trip(amount: Decimal) -> None:
    fact = Fact.model_validate(
        {
            "fact_id": "f1",
            "name": "estimate.total",
            "value": str(amount),
            "provenance": "claim_form",
            "source": {"quote": "x"},
        }
    )
    again = Fact.model_validate_json(fact.model_dump_json())
    assert again.value == amount
    assert isinstance(again.value, Decimal)


def test_element_operands_are_typed_by_their_fact() -> None:
    element = ComputableElement.model_validate(
        {
            "element_id": "e",
            "description": "BAC above 0.5",
            "fact": "driver.bac",
            "operator": ">",
            "value": 0.5,
        }
    )
    assert element.value == Decimal("0.5")
    again = ComputableElement.model_validate_json(element.model_dump_json())
    assert again.value == Decimal("0.5")


def test_unknown_fact_in_an_element_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown fact"):
        ComputableElement.model_validate(
            {
                "element_id": "e",
                "description": "x",
                "fact": "moon.phase",
                "operator": "==",
                "value": "full",
            }
        )

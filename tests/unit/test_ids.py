import uuid

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import BaseModel, ValidationError

from claim_validator.ids import ClaimId, PolicyId, format_id, parse_id


@given(st.uuids())
def test_round_trip(value: uuid.UUID) -> None:
    text = format_id("claim", value)
    assert text.startswith("clm_")
    assert len(text) == 30
    assert parse_id("claim", text) == value


def test_ids_sort_in_creation_order() -> None:
    earlier = uuid.UUID(int=1 << 100)
    later = uuid.UUID(int=2 << 100)
    assert format_id("policy", earlier) < format_id("policy", later)


def test_parsing_is_forgiving_about_case_and_lookalike_letters() -> None:
    value = uuid.UUID(int=1)
    text = format_id("policy", value)
    assert parse_id("policy", text.upper()) == value
    assert parse_id("policy", text.replace("0", "o")) == value


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("clm_00000000000000000000000001", "that is a claim id"),
        ("00000000000000000000000001", "starting with 'pol_'"),
        ("pol_0000", "not a valid policy id"),
        ("pol_0000000000000000000000000u", "not a valid policy id"),
        ("pol_80000000000000000000000000", "not a valid policy id"),
    ],
)
def test_rejects_wrong_or_malformed_ids(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_id("policy", text)


class _Pair(BaseModel):
    claim_id: ClaimId
    policy_id: PolicyId


def test_pydantic_types_parse_and_serialize_prefixed_ids() -> None:
    claim, policy = uuid.uuid4(), uuid.uuid4()
    pair = _Pair.model_validate(
        {"claim_id": format_id("claim", claim), "policy_id": format_id("policy", policy)}
    )
    assert (pair.claim_id, pair.policy_id) == (claim, policy)
    assert pair.model_dump(mode="json") == {
        "claim_id": format_id("claim", claim),
        "policy_id": format_id("policy", policy),
    }
    with pytest.raises(ValidationError):
        _Pair.model_validate({"claim_id": format_id("policy", claim), "policy_id": "x"})

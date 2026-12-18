import pytest
from hypothesis import given
from hypothesis import strategies as st

from claim_validator.domain.logic import Tri, all_of, any_of, from_bool

T, F, U = Tri.TRUE, Tri.FALSE, Tri.UNKNOWN
tri_lists = st.lists(st.sampled_from(list(Tri)), max_size=6)


@pytest.mark.parametrize(
    ("left", "right", "both", "either"),
    [
        (T, T, T, T),
        (T, F, F, T),
        (T, U, U, T),
        (F, F, F, F),
        (F, U, F, U),
        (U, U, U, U),
    ],
)
def test_kleene_truth_table(left: Tri, right: Tri, both: Tri, either: Tri) -> None:
    assert all_of([left, right]) is both
    assert all_of([right, left]) is both
    assert any_of([left, right]) is either
    assert any_of([right, left]) is either


def test_empty_groups_follow_the_identity_elements() -> None:
    assert all_of([]) is T
    assert any_of([]) is F


def test_from_bool() -> None:
    assert from_bool(True) is T
    assert from_bool(False) is F


def _resolutions(values: list[Tri]) -> list[list[Tri]]:
    """Every way of replacing the UNKNOWN entries with TRUE or FALSE."""
    out: list[list[Tri]] = [[]]
    for value in values:
        options = [T, F] if value is U else [value]
        out = [[*prefix, o] for prefix in out for o in options]
    return out


@given(tri_lists)
def test_a_decided_value_survives_every_resolution_of_unknowns(values: list[Tri]) -> None:
    for combine in (all_of, any_of):
        result = combine(values)
        outcomes = {combine(r) for r in _resolutions(values)}
        if result is U:
            assert outcomes == {T, F}
        else:
            assert outcomes == {result}


@given(tri_lists)
def test_de_morgan(values: list[Tri]) -> None:
    def negate(v: Tri) -> Tri:
        return {T: F, F: T, U: U}[v]

    assert negate(all_of(values)) is any_of([negate(v) for v in values])

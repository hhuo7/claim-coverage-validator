import pytest
from hypothesis import given
from hypothesis import strategies as st

from claim_validator.domain.confidence import ConfidenceConfig, cap_at_medium, level_for, score
from claim_validator.domain.models import ConfidenceLevel

CFG = ConfidenceConfig()
unit = st.floats(min_value=0.0, max_value=1.0)


def test_weighted_sum() -> None:
    # Claim C: ambiguous element (0.7), verified quotes, mixed provenance, challenger disagrees.
    result = score(0.7, 1.0, 0.533, 0.0, CFG)
    assert result.score == 0.69
    assert result.level is ConfidenceLevel.MEDIUM
    assert result.factors == {
        "element_support": 0.7,
        "citations_verified": 1.0,
        "fact_provenance": 0.53,
        "challenger_agreement": 0.0,
    }


def test_score_is_capped() -> None:
    assert score(1, 1, 1, 1, CFG).score == 0.9


@pytest.mark.parametrize(
    ("value", "level"),
    [
        (0.85, ConfidenceLevel.HIGH),
        (0.84, ConfidenceLevel.MEDIUM),
        (0.6, ConfidenceLevel.MEDIUM),
        (0.59, ConfidenceLevel.LOW),
    ],
)
def test_bands(value: float, level: ConfidenceLevel) -> None:
    assert level_for(value, CFG) is level


def test_cap_at_medium() -> None:
    capped = cap_at_medium(score(1, 1, 1, 1, CFG), CFG)
    assert (capped.score, capped.level) == (0.84, ConfidenceLevel.MEDIUM)
    low = score(0.1, 0.1, 0.1, 0.1, CFG)
    assert cap_at_medium(low, CFG) == low


@given(unit, unit, unit, unit)
def test_score_stays_in_range_and_matches_its_level(a: float, b: float, c: float, d: float) -> None:
    result = score(a, b, c, d, CFG)
    assert 0.0 <= result.score <= CFG.cap
    assert result.level is level_for(result.score, CFG)


@given(unit, unit, unit, unit, st.floats(min_value=0.0, max_value=0.5))
def test_score_never_drops_when_a_factor_improves(
    a: float, b: float, c: float, d: float, gain: float
) -> None:
    base = score(a, b, c, d, CFG).score
    assert score(min(1.0, a + gain), b, c, d, CFG).score >= base
    assert score(a, b, c, min(1.0, d + gain), CFG).score >= base

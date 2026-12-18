from hypothesis import given
from hypothesis import strategies as st

from claim_validator.domain.models import Verification
from claim_validator.ingestion.normalize import normalize
from claim_validator.reasoning.citation_verifier import locate
from tests.builders import claim_text

TEXT = claim_text("b")


def test_exact_quote_is_verified_and_cut_from_the_text() -> None:
    ref = locate("recorded a BAC of 0.9 for the policyholder", TEXT)
    assert ref.verification is Verification.VERIFIED
    assert ref.span is not None
    assert TEXT[ref.span[0] : ref.span[1]] == ref.quote


def test_case_and_surrounding_punctuation_are_ignored() -> None:
    ref = locate('"RECORDED A BAC OF 0.9."', TEXT)
    assert ref.verification is Verification.VERIFIED
    assert ref.quote == "recorded a BAC of 0.9"


def test_line_breaks_inside_a_quote_are_tolerated() -> None:
    ref = locate("Police Report: Yes -\nReport No.   PL-2024-AMV-8821", TEXT)
    assert ref.verification is Verification.VERIFIED


def test_a_slightly_misquoted_passage_is_approximate_and_returns_the_real_text() -> None:
    ref = locate(
        "A breathalyser test administered by the responding officers recorded a BAC of 0.9", TEXT
    )
    assert ref.verification is Verification.APPROXIMATE
    assert ref.span is not None
    assert ref.quote == TEXT[ref.span[0] : ref.span[1]]
    assert "the responding" not in ref.quote


def test_an_invented_quote_is_unverified() -> None:
    ref = locate("The driver had not consumed any alcohol that evening.", TEXT)
    assert ref.verification is Verification.UNVERIFIED
    assert ref.span is None


def test_an_empty_quote_is_unverified() -> None:
    assert locate("  ", TEXT).verification is Verification.UNVERIFIED


@given(st.integers(min_value=0, max_value=len(TEXT) - 25), st.integers(min_value=15, max_value=60))
def test_any_real_substring_is_found(start: int, length: int) -> None:
    piece = TEXT[start : start + length]
    wanted = normalize(piece).strip(" .\"'")
    if not wanted:
        return
    ref = locate(piece, TEXT)
    assert ref.verification is Verification.VERIFIED
    assert ref.quote.lower() == wanted.lower()

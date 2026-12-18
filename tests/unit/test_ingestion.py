import pytest
from hypothesis import given
from hypothesis import strategies as st

from claim_validator.domain.models import ClauseKind
from claim_validator.ingestion.normalize import content_hash, normalize
from claim_validator.ingestion.parsers import (
    UnreadableDocumentError,
    UnsupportedDocumentError,
    detect_type,
    extract_text,
)
from claim_validator.ingestion.pseudonymize import pseudonymize
from claim_validator.ingestion.segmenter import segment
from tests.builders import claim_text, policy_text
from tests.fakes import sample
from tests.pdf import empty_pdf, text_pdf

# --- normalize -----------------------------------------------------------------


def test_normalize_unifies_quotes_dashes_spacing_and_emphasis() -> None:
    raw = (
        "**Description:**  \r\nIt\N{RIGHT SINGLE QUOTATION MARK}s a "
        "\N{LEFT DOUBLE QUOTATION MARK}day\N{RIGHT DOUBLE QUOTATION MARK} "
        "\N{EN DASH} ok\n\n\n\nend"
    )
    assert normalize(raw) == 'Description:\nIt\'s a "day" - ok\n\nend'


@given(st.text())
def test_normalize_is_idempotent(raw: str) -> None:
    once = normalize(raw)
    assert normalize(once) == once


def test_content_hash_ignores_formatting_differences() -> None:
    assert content_hash(normalize("a  b\r\n")) == content_hash(normalize("a b"))
    assert content_hash("a").startswith("sha256:")


# --- segmenter -------------------------------------------------------------------


def test_segmenter_finds_every_clause_of_the_sample_policy() -> None:
    text = policy_text()
    result = segment(text)
    assert result is not None
    ids = [c.clause_id for c in result.clauses]
    assert ids == [
        "pol:art-3.1", "pol:art-3.2", "pol:art-3.3", "pol:art-3.4",
        "pol:art-5.1", "pol:art-5.2", "pol:art-5.3", "pol:art-5.4",
        "pol:condition-1",
    ]  # fmt: skip
    kinds = {c.clause_id: c.kind for c in result.clauses}
    assert kinds["pol:art-3.2"] is ClauseKind.COVERAGE
    assert kinds["pol:art-5.2"] is ClauseKind.EXCLUSION
    assert kinds["pol:condition-1"] is ClauseKind.CONDITION
    for clause in result.clauses:
        assert text[clause.span[0] : clause.span[1]] == clause.text
    assert "Deductible: EUR 250.00" in text[: result.schedule_span[1]]


def test_segmenter_returns_none_without_articles() -> None:
    assert segment("This is a letter about something else entirely.") is None


# --- pseudonymize ------------------------------------------------------------------


def test_personal_data_is_replaced_and_can_be_restored() -> None:
    text = policy_text()
    hidden = pseudonymize(text)
    for secret in ("Jan de Vries", "15 March 1982", "Keizersgracht 45"):
        assert secret not in hidden.text
    assert "[HOLDER]" in hidden.text and "[DOB]" in hidden.text and "[ADDRESS]" in hidden.text
    assert hidden.restore(hidden.text) == text
    assert hidden.hide("Policy Holder: Jan de Vries") == "Policy Holder: [HOLDER]"


def test_claims_keep_their_coverage_relevant_content() -> None:
    hidden = pseudonymize(claim_text("b"))
    assert "BAC of 0.9" in hidden.text
    assert "Jan de Vries" not in hidden.text


def test_policyholders_note_heading_is_not_mistaken_for_a_name() -> None:
    hidden = pseudonymize(claim_text("c"))
    assert "This was not a race." in hidden.text


# --- parsers ---------------------------------------------------------------------


def test_markdown_and_text_uploads() -> None:
    data = sample("claim_a").encode("utf-8")
    text, kind = extract_text(data, "claim_a.md", "text/markdown")
    assert kind == "markdown"
    assert "CLM-2024-00334" in text
    assert extract_text(b"hello", "note.txt", None) == ("hello", "text")


def test_pdf_text_layer_is_extracted() -> None:
    pdf = text_pdf("Claim Number: CLM-2024-00334\nPolicy Number: POL-2024-CAR-00142")
    text, kind = extract_text(pdf, "claim.pdf", "application/pdf")
    assert kind == "pdf"
    assert "CLM-2024-00334" in text
    assert "POL-2024-CAR-00142" in text


def test_the_sample_policy_survives_a_pdf_round_trip() -> None:
    text, _ = extract_text(text_pdf(policy_text()), "policy.pdf", None)
    result = segment(normalize(text))
    assert result is not None
    assert len(result.clauses) == 9


def test_pdf_detection_uses_content_not_the_name() -> None:
    assert detect_type(text_pdf("x"), "renamed.txt", "text/plain") == "pdf"
    with pytest.raises(UnsupportedDocumentError, match="not one"):
        detect_type(b"plain text", "fake.pdf", None)


def test_scanned_pdf_without_text_is_unreadable() -> None:
    with pytest.raises(UnreadableDocumentError, match="OCR"):
        extract_text(empty_pdf(), "scan.pdf", None)


def test_corrupt_pdf_is_unreadable() -> None:
    with pytest.raises(UnreadableDocumentError):
        extract_text(b"%PDF-1.4 garbage", "broken.pdf", None)


@pytest.mark.parametrize(
    ("data", "name"),
    [(b"\x89PNG\r\n\x1a\n", "photo.png"), (b"MZ\x00\x00", None), (b"\xff\xfe\x00bad", "x.txt")],
)
def test_unsupported_uploads(data: bytes, name: str | None) -> None:
    with pytest.raises(UnsupportedDocumentError):
        extract_text(data, name, None)

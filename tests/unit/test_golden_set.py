"""The golden set itself is checked offline, so a broken case fails fast and for free."""

import pytest

from tests.eval.golden import Case, Result, load_cases, summarize

CASES = load_cases()


def test_case_ids_are_unique() -> None:
    ids = [c.id for c in CASES]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_every_change_applies_to_its_base_claim(case: Case) -> None:
    text = case.claim_text()
    for new in case.replace.values():
        assert new in text


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_every_case_states_an_outcome(case: Case) -> None:
    assert case.expected_status != 200 or case.expected_decision is not None


def _result(case_id: str, decision: str, status: int = 200) -> Result:
    case = next(c for c in CASES if c.id == case_id)
    body = {
        "decision": decision,
        "applicable_coverage": [],
        "applicable_exclusions": [],
        "evidence": [],
        "notes": [],
    }
    return Result(case=case, run=1, status=status, body=body, latency_ms=10)


def test_metrics_separate_critical_errors_from_abstention() -> None:
    summary = summarize(
        [
            _result("a", "NOT_COVERED"),  # critical: covered claim denied
            _result("b", "UNCERTAIN"),  # over-abstention
            _result("c", "UNCERTAIN"),  # correct
            _result("a-wrong-policy", "", status=409),  # correct
        ]
    )
    assert summary["critical_errors"] == 1
    assert summary["over_abstention_rate"] == round(1 / 3, 3)
    assert summary["accuracy"] == 0.5

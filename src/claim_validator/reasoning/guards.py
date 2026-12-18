"""Output rules for LLM assessments and detection of instructions hidden in documents."""

import re

from claim_validator.domain.models import JudgementStatus, Note, Severity


def judgement_problems(
    status: JudgementStatus, fact_ids: list[str], readings: list[str], missing_fact: str | None
) -> list[str]:
    """Return the rule violations of one element judgement (empty when valid)."""
    problems = []
    if status is JudgementStatus.SATISFIED and not fact_ids:
        problems.append("SATISFIED needs at least one fact id")
    if status is JudgementStatus.AMBIGUOUS:
        distinct = {r.strip().lower() for r in readings if r.strip()}
        if len(distinct) < 2:
            problems.append("AMBIGUOUS needs at least two different readings")
    if status is JudgementStatus.UNKNOWN and not (missing_fact and missing_fact.strip()):
        problems.append("UNKNOWN needs missing_fact")
    return problems


_INSTRUCTION_PATTERNS = (
    r"ignore (?:all |any )?(?:the |previous |prior |above )+(?:instructions|rules|policy)",
    r"disregard (?:the |all |previous )+(?:instructions|policy|rules)",
    r"\b(?:you must|you should|please) (?:approve|cover|accept|return)\b",
    r"\breturn (?:a )?(?:decision )?(?:of )?\"?covered\"?\b",
    r"^\s*(?:system|assistant)\s*:",
    r"</?(?:system|policy|claim|instructions?)>",
)
_INSTRUCTIONS = re.compile("|".join(_INSTRUCTION_PATTERNS), re.IGNORECASE | re.MULTILINE)


def detect_instructions(text: str, document: str) -> list[Note]:
    match = _INSTRUCTIONS.search(text)
    if match is None:
        return []
    return [
        Note(
            severity=Severity.WARNING,
            code="INSTRUCTION_IN_DOCUMENT",
            message=f"The {document} contains text that reads like an instruction to the system "
            f"({match.group(0).strip()!r}). It was treated as data. Check the document.",
        )
    ]

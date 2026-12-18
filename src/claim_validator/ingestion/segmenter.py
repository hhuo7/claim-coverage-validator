"""Split a policy into clauses with a heading regex. Deterministic; stable clause ids."""

import re
from dataclasses import dataclass

from claim_validator.domain.models import ClauseKind

_ARTICLE = re.compile(
    r"^(?:[-*•]\s*)?Article\s+(?P<num>\d+(?:\.\d+)*)\s*[-:]\s*(?P<body>.+)$", re.IGNORECASE
)
_HEADING = r"^(?:#+\s*)?{}\s*:?$"
_BLOCKS: tuple[tuple[re.Pattern[str], ClauseKind], ...] = (
    (
        re.compile(_HEADING.format(r"(?:exclusions?|what is not covered)"), re.I),
        ClauseKind.EXCLUSION,
    ),
    (re.compile(_HEADING.format(r"(?:special\s+)?conditions"), re.I), ClauseKind.CONDITION),
    (
        re.compile(_HEADING.format(r"(?:coverage(?:\s+includes)?|what is covered)"), re.I),
        ClauseKind.COVERAGE,
    ),
)


@dataclass(frozen=True)
class RawClause:
    clause_id: str
    article: str | None
    kind: ClauseKind
    title: str
    text: str
    span: tuple[int, int]


@dataclass(frozen=True)
class Segmentation:
    clauses: list[RawClause]
    schedule_span: tuple[int, int]


@dataclass
class _Open:
    clause_id: str
    article: str | None
    kind: ClauseKind
    title: str
    start: int
    end: int


def _title(body: str) -> str:
    head = body.split("(")[0].strip().rstrip(".,;:")
    return head if len(head) <= 80 else head[:77].rstrip() + "..."


def _block_kind(line: str) -> ClauseKind | None:
    for pattern, kind in _BLOCKS:
        if pattern.match(line):
            return kind
    return None


def segment(text: str, prefix: str = "pol") -> Segmentation | None:
    """Return the clauses of a policy, or None when the layout is not recognized."""
    clauses: list[RawClause] = []
    kind: ClauseKind | None = None
    first_block: int | None = None
    current: _Open | None = None
    conditions = 0

    def close() -> None:
        nonlocal current
        if current is not None:
            clauses.append(
                RawClause(
                    clause_id=current.clause_id,
                    article=current.article,
                    kind=current.kind,
                    title=current.title,
                    text=text[current.start : current.end],
                    span=(current.start, current.end),
                )
            )
        current = None

    offset = 0
    for line in text.split("\n"):
        line_start, line_end = offset, offset + len(line)
        offset = line_end + 1
        stripped = line.strip()

        block = _block_kind(stripped)
        if block is not None:
            close()
            kind = block
            if first_block is None:
                first_block = line_start
            continue
        if kind is None:
            continue
        if not stripped:
            close()
            continue

        article = _ARTICLE.match(stripped)
        if article:
            close()
            body = article.group("body")
            current = _Open(
                clause_id=f"{prefix}:art-{article.group('num')}",
                article=article.group("num"),
                kind=kind,
                title=_title(body),
                start=line_start + line.index(body),
                end=line_end,
            )
        elif current is not None:
            current.end = line_end
        elif kind is ClauseKind.CONDITION:
            conditions += 1
            current = _Open(
                clause_id=f"{prefix}:condition-{conditions}",
                article=None,
                kind=kind,
                title="Special Conditions",
                start=line_start + len(line) - len(line.lstrip()),
                end=line_end,
            )
    close()

    if first_block is None or not any(c.article for c in clauses):
        return None
    return Segmentation(clauses=clauses, schedule_span=(0, first_block))

"""Kleene's strong three-valued logic.

A combined value is decided as soon as it would be the same whichever way the
UNKNOWN inputs turn out; otherwise it stays UNKNOWN.
"""

from collections.abc import Iterable
from enum import StrEnum


class Tri(StrEnum):
    TRUE = "TRUE"
    FALSE = "FALSE"
    UNKNOWN = "UNKNOWN"


class UnknownReason(StrEnum):
    MISSING_FACT = "missing_fact"
    AMBIGUOUS_WORDING = "ambiguous_wording"
    CONFLICTING_FACTS = "conflicting_facts"


def all_of(values: Iterable[Tri]) -> Tri:
    seen = list(values)
    if Tri.FALSE in seen:
        return Tri.FALSE
    if all(v is Tri.TRUE for v in seen):
        return Tri.TRUE
    return Tri.UNKNOWN


def any_of(values: Iterable[Tri]) -> Tri:
    seen = list(values)
    if Tri.TRUE in seen:
        return Tri.TRUE
    if all(v is Tri.FALSE for v in seen):
        return Tri.FALSE
    return Tri.UNKNOWN


def from_bool(value: bool) -> Tri:
    return Tri.TRUE if value else Tri.FALSE

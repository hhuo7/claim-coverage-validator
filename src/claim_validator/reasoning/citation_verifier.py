"""Locate quotes in stored text. The quote returned is always cut from the stored text."""

import re

from rapidfuzz import fuzz

from claim_validator.domain.models import SourceRef, Verification
from claim_validator.ingestion.normalize import normalize

FUZZY_THRESHOLD = 90.0


def locate(quote: str, text: str, threshold: float = FUZZY_THRESHOLD) -> SourceRef:
    wanted = normalize(quote).strip(" .\"'")
    if not wanted:
        return SourceRef(quote=quote, verification=Verification.UNVERIFIED)

    exact = text.lower().find(wanted.lower())
    if exact >= 0:
        span = (exact, exact + len(wanted))
        return SourceRef(
            quote=text[span[0] : span[1]], span=span, verification=Verification.VERIFIED
        )

    # Same words, different line breaks or spacing.
    pattern = r"\s+".join(re.escape(word) for word in wanted.split())
    loose = re.search(pattern, text, flags=re.IGNORECASE)
    if loose:
        span = (loose.start(), loose.end())
        return SourceRef(
            quote=text[span[0] : span[1]], span=span, verification=Verification.VERIFIED
        )

    if len(wanted) <= len(text):
        aligned = fuzz.partial_ratio_alignment(wanted.lower(), text.lower(), score_cutoff=threshold)
        if aligned is not None:
            start, end = aligned.dest_start, aligned.dest_end
            while start < end and text[start].isspace():
                start += 1
            while end > start and text[end - 1].isspace():
                end -= 1
            span = (start, end)
            return SourceRef(
                quote=text[span[0] : span[1]], span=span, verification=Verification.APPROXIMATE
            )
    return SourceRef(quote=quote, verification=Verification.UNVERIFIED)

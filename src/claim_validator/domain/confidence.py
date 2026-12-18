"""Confidence score for the returned decision, UNCERTAIN included."""

from dataclasses import dataclass

from claim_validator.domain.models import Confidence, ConfidenceLevel


@dataclass(frozen=True)
class ConfidenceConfig:
    weights: tuple[float, float, float, float] = (0.4, 0.3, 0.2, 0.1)
    high: float = 0.85
    medium: float = 0.60
    cap: float = 0.90


def level_for(score: float, cfg: ConfidenceConfig) -> ConfidenceLevel:
    if score >= cfg.high:
        return ConfidenceLevel.HIGH
    if score >= cfg.medium:
        return ConfidenceLevel.MEDIUM
    return ConfidenceLevel.LOW


def score(
    element_support: float,
    citations_verified: float,
    fact_provenance: float,
    challenger_agreement: float,
    cfg: ConfidenceConfig,
) -> Confidence:
    factors = {
        "element_support": round(element_support, 2),
        "citations_verified": round(citations_verified, 2),
        "fact_provenance": round(fact_provenance, 2),
        "challenger_agreement": round(challenger_agreement, 2),
    }
    w = cfg.weights
    raw = (
        w[0] * element_support
        + w[1] * citations_verified
        + w[2] * fact_provenance
        + w[3] * challenger_agreement
    )
    value = round(min(cfg.cap, raw), 2)
    return Confidence(score=value, level=level_for(value, cfg), factors=factors)


def cap_at_medium(confidence: Confidence, cfg: ConfidenceConfig) -> Confidence:
    if confidence.level is not ConfidenceLevel.HIGH:
        return confidence
    value = round(min(confidence.score, cfg.high - 0.01), 2)
    return confidence.model_copy(update={"score": value, "level": level_for(value, cfg)})

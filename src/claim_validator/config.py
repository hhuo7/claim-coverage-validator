from decimal import Decimal
from functools import cached_property
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

from claim_validator.domain.confidence import ConfidenceConfig
from claim_validator.domain.decision import EngineConfig


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "sqlite+aiosqlite:///./claim_validator.db"

    llm_model: str = "anthropic/claude-sonnet-5"
    llm_fallback_models: str = ""
    challenger_model: str = ""
    challenger_mode: Literal["off", "shadow", "gate"] = "gate"
    llm_timeout_s: float = 120.0

    review_adverse: bool = True
    auto_limit_eur: Decimal = Decimal(5000)
    confidence_weights: str = "0.4,0.3,0.2,0.1"
    support_cap: float = 0.8

    max_upload_mb: float = 10.0
    max_document_chars: int = 60_000

    @property
    def fallback_models(self) -> list[str]:
        return [m.strip() for m in self.llm_fallback_models.split(",") if m.strip()]

    @property
    def challenger(self) -> str:
        return self.challenger_model or self.llm_model

    @cached_property
    def engine(self) -> EngineConfig:
        parts = [float(w) for w in self.confidence_weights.split(",")]
        if len(parts) != 4:
            raise ValueError("CONFIDENCE_WEIGHTS needs four comma-separated numbers")
        weights = (parts[0], parts[1], parts[2], parts[3])
        return EngineConfig(
            confidence=ConfidenceConfig(weights=weights),
            support_cap=self.support_cap,
            challenger_mode=self.challenger_mode,
            review_adverse=self.review_adverse,
            auto_limit=self.auto_limit_eur,
        )

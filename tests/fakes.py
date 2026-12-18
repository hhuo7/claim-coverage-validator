"""A scripted LLM client. Responses go through the real output schemas, so a fixture that
the production schema would reject fails here too."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from claim_validator.reasoning.llm_client import LLMError, LLMResult, parse_json

FIXTURES = Path(__file__).parent / "fixtures"
SAMPLES = Path(__file__).parent.parent / "samples"

CLAIM_NUMBERS = {"a": "CLM-2024-00334", "b": "CLM-2024-00412", "c": "CLM-2024-00501"}


def llm_fixture(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / "llm" / f"{name}.json").read_text("utf-8"))
    return data


def sample(name: str) -> str:
    return (SAMPLES / f"{name}.md").read_text("utf-8")


@dataclass(frozen=True)
class Call:
    purpose: str
    model: str
    system: str
    user: str
    temperature: float | None


@dataclass
class _Script:
    purpose: str
    marker: str
    response: dict[str, Any] | str | Exception


class FakeLLMClient:
    """Answers by purpose and by a marker that must occur in the user prompt.

    The most recently added matching script wins, so a test can override a default.
    """

    def __init__(self) -> None:
        self._scripts: list[_Script] = []
        self.calls: list[Call] = []

    def on(
        self, purpose: str, response: dict[str, Any] | str | Exception, marker: str = ""
    ) -> "FakeLLMClient":
        self._scripts.append(_Script(purpose, marker, response))
        return self

    def calls_for(self, purpose: str) -> list[Call]:
        return [c for c in self.calls if c.purpose == purpose]

    async def structured[T: BaseModel](
        self,
        *,
        purpose: str,
        prompt_version: str,
        model: str,
        system: str,
        user: str,
        schema: type[T],
        temperature: float | None = 0.0,
        timeout_s: float = 60.0,
    ) -> LLMResult[T]:
        self.calls.append(Call(purpose, model, system, user, temperature))
        script = next(
            (s for s in reversed(self._scripts) if s.purpose == purpose and s.marker in user),
            None,
        )
        if script is None:
            raise AssertionError(f"no scripted response for {purpose!r}")
        if isinstance(script.response, Exception):
            raise script.response
        raw = script.response if isinstance(script.response, str) else json.dumps(script.response)
        try:
            value = parse_json(schema, raw)
        except ValidationError as exc:
            raise LLMError(f"{purpose}: invalid output: {exc}") from exc
        return LLMResult(
            value=value,
            raw=raw,
            model=model,
            purpose=purpose,
            prompt_version=prompt_version,
            tokens_in=len(user) // 4,
            tokens_out=len(raw) // 4,
            latency_ms=1,
        )


def sample_llm() -> FakeLLMClient:
    """Responses for the sample policy and claims A, B and C."""
    llm = FakeLLMClient().on("structure_policy", llm_fixture("structure_policy"))
    for key, number in CLAIM_NUMBERS.items():
        llm.on("extract_claim", llm_fixture(f"extract_claim_{key}"), marker=number)
        llm.on("assess", llm_fixture(f"assess_claim_{key}"), marker=number)
        llm.on("challenge", llm_fixture(f"challenge_claim_{key}"), marker=number)
    return llm

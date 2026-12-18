"""The blind challenger: an independent reading of the raw documents.

It never sees the extracted elements, the assessment or the engine's decision.
"""

from typing import Any

from claim_validator.domain.models import ChallengerVerdict
from claim_validator.reasoning import prompts
from claim_validator.reasoning.llm_client import LLMClient, LLMResult
from claim_validator.reasoning.schemas import challenger_schema

CHALLENGE_PROMPT = "challenge_v1"


async def challenge(
    llm: LLMClient,
    model: str,
    policy_text: str,
    claim_text: str,
    articles: list[str],
    timeout_s: float,
) -> tuple[ChallengerVerdict, LLMResult[Any]]:
    """Both texts must already be pseudonymized."""
    result = await llm.structured(
        purpose="challenge",
        prompt_version=CHALLENGE_PROMPT,
        model=model,
        system=prompts.load(CHALLENGE_PROMPT),
        user=f"<policy>\n{policy_text}\n</policy>\n\n<claim>\n{claim_text}\n</claim>",
        schema=challenger_schema(articles),
        timeout_s=timeout_s,
    )
    return ChallengerVerdict.model_validate(result.value.model_dump()), result

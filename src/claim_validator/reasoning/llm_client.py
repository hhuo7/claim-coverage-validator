"""LLM access behind a small protocol. This is the only module that imports LiteLLM."""

import json
import re
import time
from dataclasses import dataclass
from typing import Protocol

import litellm
from pydantic import BaseModel, ValidationError

litellm.telemetry = False
litellm.drop_params = True  # models that reject `temperature` still work


class LLMError(Exception):
    """The provider failed, or returned invalid output twice. Maps to HTTP 503."""


@dataclass(frozen=True)
class LLMResult[T: BaseModel]:
    value: T
    raw: str
    model: str
    purpose: str
    prompt_version: str
    tokens_in: int | None
    tokens_out: int | None
    latency_ms: int


class LLMClient(Protocol):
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
    ) -> LLMResult[T]: ...


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$")


def parse_json[T: BaseModel](schema: type[T], content: str) -> T:
    return schema.model_validate_json(_FENCE.sub("", content.strip()))


def _schema_instruction(schema: type[BaseModel]) -> str:
    return (
        "\n\nRespond with a single JSON object and nothing else. It must match this JSON "
        "schema:\n" + json.dumps(schema.model_json_schema())
    )


class LiteLLMClient:
    def __init__(self, fallbacks: list[str] | None = None, num_retries: int = 2) -> None:
        self._fallbacks = fallbacks or []
        self._num_retries = num_retries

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
        messages = [
            {"role": "system", "content": system + _schema_instruction(schema)},
            {"role": "user", "content": user},
        ]
        options: dict[str, object] = {
            "timeout": timeout_s,
            "num_retries": self._num_retries,
        }
        if temperature is not None:
            options["temperature"] = temperature
        if self._fallbacks:
            options["fallbacks"] = self._fallbacks
        if self._supports_schema(model):
            options["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": schema.__name__,
                    "schema": schema.model_json_schema(),
                    "strict": False,
                },
            }

        started = time.perf_counter()
        last_error = ""
        for _attempt in range(2):
            try:
                response = await litellm.acompletion(model=model, messages=messages, **options)
            except Exception as exc:  # provider SDKs raise many error types
                raise LLMError(f"{purpose}: the LLM provider failed: {exc}") from exc
            content = response.choices[0].message.content or ""
            try:
                value = parse_json(schema, content)
            except ValidationError as exc:
                last_error = str(exc)
                messages.append({"role": "assistant", "content": content})
                messages.append(
                    {
                        "role": "user",
                        "content": "That JSON is not valid for the schema:\n"
                        f"{last_error}\nReturn the corrected JSON object only.",
                    }
                )
                continue
            usage = getattr(response, "usage", None)
            return LLMResult(
                value=value,
                raw=content,
                model=str(getattr(response, "model", model)),
                purpose=purpose,
                prompt_version=prompt_version,
                tokens_in=getattr(usage, "prompt_tokens", None),
                tokens_out=getattr(usage, "completion_tokens", None),
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
        raise LLMError(f"{purpose}: invalid output after one repair attempt: {last_error[:500]}")

    @staticmethod
    def _supports_schema(model: str) -> bool:
        try:
            return bool(litellm.supports_response_schema(model=model))
        except Exception:  # unknown models raise
            return False

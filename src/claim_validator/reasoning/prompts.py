from functools import cache
from importlib.resources import files

from claim_validator.domain.facts import TESTABLE_FACTS, FactSpec


@cache
def load(version: str) -> str:
    return (files("claim_validator.reasoning") / "prompt_files" / f"{version}.md").read_text(
        encoding="utf-8"
    )


def describe_fact(spec: FactSpec) -> str:
    detail = spec.type.value
    if spec.choices:
        detail += ": " + " | ".join(spec.choices)
    if spec.unit:
        detail += f", unit {spec.unit}"
    return f"- {spec.name} ({detail}): {spec.description}"


def fact_catalogue(include_derived: bool) -> str:
    """include_derived is set for the structurer, which also needs the judgement markers."""
    lines = []
    for spec in TESTABLE_FACTS.values():
        if not include_derived and spec.name == "damage.subjects":
            continue
        line = describe_fact(spec)
        if include_derived and spec.judgement:
            line += " [judgement fact: never use it in a computable leaf]"
        lines.append(line)
    return "\n".join(lines)
